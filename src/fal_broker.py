"""Windows-only fal payment boundary. Use python -I -B src/fal_broker.py --help."""
import argparse
import base64
import ctypes as ct
from ctypes import wintypes as wt
from getpass import getpass
import hashlib
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import struct
import sys
import time
from urllib.parse import urlsplit

TARGET = "robotics-kling"
ENDPOINT = "kling/v4.5-preview/image-to-video"
STUDY = Path(__file__).resolve().parents[1]
PILOTS = {"pilotK": "pilot_K", "pilotToolK": "pilot_tool_K"}
SERIES = ("peg01K", "tool01K", "tool02K", "peg02K", "peg03K", "tool03K")
TAGS = (*PILOTS, *SERIES)
QUEUE = "https://queue.fal.run/"
PRICE = "https://api.fal.ai/v1/models/pricing?endpoint_id=" + ENDPOINT
CAP = 33  # US cents. 2 technical clips + 6 scored clips.


class Stop(Exception):
    pass


def check(ok, reason):
    if not ok:
        raise Stop(reason)


class Credential(ct.Structure):
    _fields_ = [
        ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ct.c_void_p),
        ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD),
        ("Attributes", ct.c_void_p), ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)
    ]


def vault(value=None):
    """Generic credential accessible to the current Windows user, local machine only."""
    lib = ct.WinDLL("Advapi32.dll", use_last_error=True)
    pointer = ct.POINTER(Credential)
    if value is not None:
        check(re.fullmatch(r"[A-Za-z0-9._:+/=-]{16,1024}", value), "Invalid credential format")
        raw = value.encode("utf-16le")
        buf = ct.create_string_buffer(raw)
        cred = Credential(Type=1, TargetName=TARGET, Persist=2, UserName="fal",
                          CredentialBlobSize=len(raw), CredentialBlob=ct.addressof(buf))
        lib.CredWriteW.argtypes = [pointer, wt.DWORD]
        check(lib.CredWriteW(ct.byref(cred), 0), "Cannot save credential")
        return
    lib.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(pointer)]
    lib.CredFree.argtypes = [ct.c_void_p]
    p = pointer()
    check(lib.CredReadW(TARGET, 1, 0, ct.byref(p)), "Credential missing. Use --configure")
    try:
        return ct.string_at(p.contents.CredentialBlob,
                            p.contents.CredentialBlobSize).decode("utf-16le")
    finally:
        lib.CredFree(p)


def network(url, secret=None, payload=None):
    """No redirects, cookies, proxies, or outbound credentials on the video download."""
    u = urlsplit(url)
    check(u.scheme == "https" and u.hostname and u.hostname == u.netloc and not u.fragment,
          "Unexpected URL")
    headers = {"Accept": "application/json" if secret else "video/mp4"}
    if secret:
        check(url == PRICE or u.hostname == "queue.fal.run", "Authorization host rejected")
        headers["Authorization"] = "Key " + secret
    else:
        check(u.hostname.endswith(".fal.media") or u.hostname == "fal.media", "Unknown CDN")
    if payload is not None:
        check(url == QUEUE + ENDPOINT and secret, "Submission host rejected")
        headers.update({"Content-Type": "application/json", "X-Fal-Store-IO": "0"})
    limit = (2 if secret else 100) << 20
    client = HTTPSConnection(u.hostname, timeout=100)
    try:
        path = u.path + ("?" + u.query if u.query else "")
        client.request("POST" if payload else "GET", path,
                       json.dumps(payload).encode() if payload else None, headers)
        res = client.getresponse()
        check(200 <= res.status < 300, "fal HTTP %d" % res.status)
        data = res.read(limit + 1)
        check(0 < len(data) <= limit, "Unexpected response size")
        return json.loads(data) if secret else data
    finally:
        client.close()


def pricing(secret):
    rows = network(PRICE, secret)["prices"]
    row, = [x for x in rows if x["endpoint_id"] == ENDPOINT]
    check(row["currency"].upper() == "USD" and float(row["unit_price"]) > 0, "Pricing unavailable")
    return float(row["unit_price"]), row["unit"]

def sha(b):
    return hashlib.sha256(b).hexdigest()


def read(path):
    check(not path.is_symlink() and path.stat().st_size <= 2 << 20, "Unsafe input")
    return json.loads(path.read_bytes())


def write(path, data):
    tmp = path.with_suffix("." + str(os.getpid()) + ".partial")
    with tmp.open("xb") as f:
        f.write(data if isinstance(data, bytes) else json.dumps(data, sort_keys=True).encode())
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def inspect(lab, tag):
    check(tag in TAGS, "Unknown search")
    session = lab / tag
    if not (session / "runtime-admission.json").is_file():
        return None
    run = (session / "run.id").read_text().strip()
    check(re.fullmatch(r"ab\.local-[\w.-]+", run), "Unexpected run folder")
    live = read(session / "runtime-admission.json")
    check(live["ok"] and live["run"] == run, "Runtime admission failed")
    seed = session / "repo/runs" / run / "seed_video"
    folder = seed / "fal"
    if not (folder / "request.json").is_file():
        return None
    check(not any(p.is_symlink() for p in (session, seed, folder, seed/"frame.png",
                                           seed/"prompt.txt")), "Symlink rejected")
    cfg = read(session / "settings.json")
    name = PILOTS.get(tag, "runs/" + tag)
    check(cfg == read(STUDY / "configs" / (name + ".json")) and cfg["arm"] == "K",
          "Search settings changed")
    if tag in PILOTS:
        ticket = read(session / "pilot-authorization.json")
    else:
        lock = lab / "preregistered.json"
        ticket = read(lock)
        digest = sha(lock.read_bytes())
        check(read(lab / "admission.json")["preregistration"] == digest
              == read(session / "authorized.json")["sha256"]
              == sha((STUDY / "data/preregistration.json").read_bytes()),
              "Study not admitted")
    check(ticket["sources"]["src/fal_broker.py"] == sha(Path(__file__).read_bytes()),
          "Broker version changed")
    png = (seed / "frame.png").read_bytes()
    check(0 < len(png) < 4 << 20 and png[:8] == b"\x89PNG\r\n\x1a\n"
          and struct.unpack(">II", png[16:24]) == (960, 544), "Frame mismatch")
    prompt = (seed / "prompt.txt").read_bytes()
    receipt = read(seed / "receipt.json")
    check(receipt["normalized_sha256"] == sha(prompt) and
          receipt["binding"]["picture_sha256"] == sha(png), "Unbound writer output")
    text = prompt.decode()
    check(0 < len(text) <= 4000 and "@image_1" in text, "Invalid writer output")
    spec = dict(schema=1, endpoint_id=ENDPOINT, resolution="480p", duration=5,
                picture_sha256=sha(png), prompt_sha256=sha(prompt), prompt=text)
    runtime = {k:cfg[k] for k in ("arm","width","height","seed","task")}
    key = sha(json.dumps([runtime, spec], sort_keys=True, ensure_ascii=False).encode())
    check(read(folder / "request.json") == dict(spec, key=key), "Unexpected paid request")
    return folder, key, png, text


def reserve(journal, tag, key, channel):
    check(tag in TAGS and len(TAGS)*CAP <= 264, "Request outside budget")
    journal.mkdir(parents=True, exist_ok=True)
    path = journal / (tag + ".json")
    if path.exists():
        rec = read(path)
        check(rec["key"] == key and rec["channel"] == channel, "Already reserved")
        check(rec.get("request_id"), "Uncertain submission. Check fal history. Never resubmit")
        return path, rec
    rec = dict(key=key, channel=channel, cents=CAP)
    with path.open("x") as f:
        json.dump(rec, f)
        f.flush()
        os.fsync(f.fileno())
    return path, rec


def request_id(rid):
    check(re.fullmatch("[a-zA-Z0-9_-]{8,100}", rid), "Invalid request ID")
    return rid


def deliver(folder, record, data):
    check(12 < len(data) <= 100 << 20 and data[4:8] == b"ftyp", "Invalid MP4")
    clip = folder / "clip.mp4"
    if clip.exists():
        check(sha(clip.read_bytes()) == sha(data), "Clip conflict")
    else:
        write(clip, data)
    ack = dict(key=record["key"], request_id=request_id(record["request_id"]), status="ok",
               output_sha256=sha(data), cost_usd=CAP/100, estimated=True, channel=record["channel"])
    receipt = folder / "receipt.json"
    if receipt.exists():
        check(read(receipt) == ack, "Conflicting receipt")
    else:
        write(receipt, ack)


def fetch_api(path, record, secret, png, prompt):
    if not record.get("request_id"):
        payload = dict(start_image_url="data:image/png;base64," + base64.b64encode(png).decode(),
                       prompt=prompt, resolution="480p", duration=5)
        job = network(QUEUE + ENDPOINT, secret, payload)
        record["request_id"] = request_id(job["request_id"])
        for attr in ("status_url", "response_url"):
            url = job[attr]
            check(url.startswith(QUEUE) and not urlsplit(url).query
                  and "/requests/" + record["request_id"] in url, "Unexpected job path")
            record[attr] = url
        write(path, record)
    until = time.monotonic() + 3200
    while time.monotonic() < until:
        status = network(record["status_url"], secret)
        if status["status"] == "COMPLETED":
            result = network(record["response_url"], secret)
            return network(result["video"]["url"])
        check(status["status"] in ("IN_QUEUE", "IN_PROGRESS"), "Unexpected job state")
        time.sleep(6)
    raise Stop("Queue timeout. Resume with the saved request")


def serve(args, tag):
    journal = Path(os.environ["LOCALAPPDATA"]) / "GigaEvo-Imagination-K"
    until = time.monotonic() + args.wait
    while True:
        work = inspect(args.lab, tag)
        if work:
            break
        check(time.monotonic() < until, "No approved request yet")
        time.sleep(3)
    folder, key, png, prompt = work
    if (folder / "receipt.json").exists():
        ack = read(folder / "receipt.json")
        check(ack["key"] == key and ack["output_sha256"] == sha((folder/"clip.mp4").read_bytes()),
              "Receipt mismatch")
        print(tag, "already delivered")
        return
    if args.mcp_export:
        path, rec = reserve(journal, tag, key, "mcp")
        check(not rec.get("request_id"), "Already submitted")
        print(json.dumps(dict(frame=str(folder.parent / "frame.png"), size=len(png),
                              sha256=sha(png), prompt=prompt, endpoint_id=ENDPOINT,
                              duration=5, resolution="480p")))
        return
    if args.mcp_receive:
        job = json.load(sys.stdin)
        path = journal / (tag + ".json")
        rec = read(path)
        rid = request_id(job["request_id"])
        check(rec["channel"] == "mcp" and rec["key"] == key
              and rec.get("request_id", rid) == rid, "MCP job mismatch")
        rec["request_id"] = rid
        write(path, rec)
        if not job.get("url"):
            print(tag, "job recorded")
            return
        data = network(job["url"])
    else:
        secret = vault()
        price, unit = pricing(secret)
        # The catalogue quotes the default 1080p rate. Draft is explicitly fixed below.
        check(unit in ("second", "seconds") and price in (0.246, 0.066), "Tariff changed")
        path, rec = reserve(journal, tag, key, "api")
        data = fetch_api(path, rec, secret, png, prompt)
    deliver(folder, rec, data)
    print(tag, "delivered", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--configure", action="store_true", help="Save a Windows credential locally")
    mode.add_argument("--check", action="store_true", help="Check authentication without generating")
    mode.add_argument("--tag", choices=TAGS)
    mode.add_argument("--series", action="store_true")
    cli.add_argument("--wait", type=int, default=0, help="Seconds to wait for each approved request")
    cli.add_argument("--lab", type=Path, required="--configure" not in sys.argv and "--check" not in sys.argv)
    other = cli.add_mutually_exclusive_group()
    other.add_argument("--mcp-export", action="store_true", help="Reserve one slot for an MCP client")
    other.add_argument("--mcp-receive", action="store_true", help="Read original job ID and optional video URL on stdin")
    args = cli.parse_args()
    if args.configure or args.check:
        if args.configure:
            check(sys.stdin.isatty(), "Run --configure in a terminal")
            value = getpass("fal API key (hidden): ").strip()
        else:
            value = vault()
        pricing(value)
        if args.configure:
            vault(value)
        print("fal authenticated. No generation submitted.")
        return
    check(args.tag or not (args.mcp_export or args.mcp_receive), "MCP requires one exact tag")
    for tag in (SERIES if args.series else [args.tag]):
        serve(args, tag)


if __name__ == "__main__":
    try:
        main()
    except Stop as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Broker stopped (" + type(exc).__name__ + "). Check journal before recovery.")
