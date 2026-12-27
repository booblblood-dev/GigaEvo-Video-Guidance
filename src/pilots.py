"""Run an unscored technical search, or admit a frozen series after technical review."""
import argparse
import os
import re
import subprocess as sp
import sys

from campaign import execute, records
from freeze import (ADMISSION, PRIVATE_ADMISSION, LAB, LOCK, PILOTS, PLAN, STUDY, blob,
                    controller, digest, doc, guard_markers, hashbytes, inputs, locked, now,
                    once, pilot_entry, pilot_proof, planned, prepare_one, require_admission)

sys.path.insert(0, str(STUDY / "checks"))
from audit import audit


def no_scored_search(rows):
    assert not any((LAB / r["id"] / "progress.jsonl").exists() for r in rows)


def check_ticket(tag, sources):
    """Keep the original pilot receipt across the calibration-only audit fix."""
    session = LAB / tag
    ticket_path = session / "pilot-authorization.json"
    ticket = doc(ticket_path)
    if ticket["sources"] != sources:
        assert tag == "pilotA"
        assert digest(ticket_path) == "0991e31e1a798aba3bc0dd89731c41d621ac53c4f2c22d5ae8ef765e05de6bc7"
        assert digest(session / "final-sealed.json") == "f3f9b26b5578e1c4f98f5e86ecd801587de93a12544de56b0ab3eda000960937"
        old = ticket["sources"]
        assert old.keys() == sources.keys()
        assert {k for k in old if old[k] != sources[k]} == {"checks/render_media.py", "src/pilots.py"}
    return ticket


def validate(tag, sources):
    """Recompute a proof from the complete portable export. Do not inspect fitness."""
    _, item = pilot_entry(tag)
    cfg = item["settings"]
    root = STUDY / "pilot" / tag
    ticket = check_ticket(tag, sources)
    assert doc(root / "settings.json") == cfg
    expected = cfg["arm"] == "K"
    result = audit(root, verify=True)
    assert result["passed"] and result["id"] == tag and result["pilot"]
    assert result["mutations"] == 1 and result["generated"] == int(expected)
    media = STUDY / f"checks/media-{tag}.json"
    video = doc(media)
    assert not video["errors"] and video["clips"] > 0 and video["frames"] > 0
    sealed = doc(root / "search-sealed.json")
    delivery = sealed["delivery"]
    assert delivery["delivery_checked"] and delivery["real_files_available"] > 0
    assert delivery["paired_steps"] == ([1] if expected else [])
    assert delivery["strategy_saved"] is expected
    assert delivery["writer_calls"] >= int(expected)
    mounts = records(root / "mounts.jsonl")
    assert any(x["task_id"].startswith("mutation-") for x in mounts)
    assert any(x["task_id"] == "initial-picture" for x in mounts) == expected
    for row in mounts:
        assert row["markers_checked"] == 3 and not row["study_mounted"] and not row["other_searches_mounted"]
        assert sum(row["counts"].values()) == row["mounts"] and row["counts"]["run_scratch"] >= 2
    terminal, = [r for r in records(root / "run/mutation_attempts.jsonl")
                 if r["event"] in ("evaluated", "no_child")]
    evidence = root / "run/mutations" / terminal["mutation_id"] / "imagination"
    frame = digest(evidence / "frame.png")
    assert frame == doc(evidence / "evidence.json")["picture_sha256"]
    return dict(id=tag, checked_sources=hashbytes(blob(sources)), media=digest(media),
                executed_sources=hashbytes(blob(ticket["sources"])),
                archive=digest(root / "SHA256SUMS"), initial_frame=frame, mount_checks=len(mounts),
                normalized=ticket["checkout"]["normalized"], delivery=delivery, audit=result)


def pilot(tag, recovery=False):
    assert not ADMISSION.exists() and not PRIVATE_ADMISSION.exists()
    rows = planned(doc(PLAN))
    no_scored_search(rows)
    guard_markers()
    sources = inputs(rows)
    if LOCK.exists():
        assert locked()[0]["sources"] == sources
    path, item = pilot_entry(tag)
    checkout = prepare_one(item, path)
    session = LAB / tag
    if (session / "final-sealed.json").is_file():
        assert check_ticket(tag, sources)["checkout"] == checkout
    else:
        once(session / "pilot-authorization.json", dict(sources=sources, checkout=checkout))
    if recovery:
        assert len(os.environ.get("RECOVERY_REASON", "").strip()) > 8
        assert (session / "progress.jsonl").is_file()
    execute(tag, recovery=recovery)
    for action, output in (("export", STUDY / "pilot" / tag / "SHA256SUMS"),
                           ("check-media", STUDY / f"checks/media-{tag}.json")):
        if not output.is_file():
            sp.run(["bash", str(STUDY / "src/study.sh"), action, tag], cwd=STUDY, check=True)
    assert sources == inputs(rows)
    once(pilot_proof(tag), validate(tag, sources))
    print(tag, "verified", pilot_proof(tag), flush=True)


def admit(review):
    # Review K clips and strategy text outside the model sandbox. Do not use success
    # rates for admission. The notes become public, so refuse secrets and remote URLs.
    assert review.strip() and len(review) <= 4000
    if re.search(r"(?i)https?://|bearer\s+|\bfal_key|\bsk-\w+|[\w.-]{8,}:[\w.-]{8,}", review):
        raise ValueError("review cannot include remote URLs or credential-like strings")
    state, rows = locked()
    no_scored_search(rows)
    reports = {tag: validate(tag, state["sources"]) for tag in PILOTS}
    for tag, proof in reports.items():
        assert doc(pilot_proof(tag)) == proof
    assert reports["pilotA"]["normalized"] == reports["pilotK"]["normalized"]
    assert reports["pilotA"]["initial_frame"] == reports["pilotK"]["initial_frame"]
    assert all(r["normalized"]["seed"] == reports["pilotA"]["normalized"]["seed"]
               for r in state["prepared"].values())
    paid = [r["delivery"] for r in reports.values() if r["delivery"]["request_id"]]
    assert len(paid) == len({r["request_id"] for r in paid}) == 2
    assert sum(r["cost_usd"] for r in paid) <= 0.66 + 1e-8
    completed = dict(schema=1, preregistration=digest(LOCK), review=review.strip(),
                     checks={tag: digest(pilot_proof(tag)) for tag in PILOTS})
    completed["created_utc"] = doc(ADMISSION)["created_utc"] if ADMISSION.exists() else now()
    once(ADMISSION, completed)
    once(PRIVATE_ADMISSION, completed)
    require_admission()
    print("ADMITTED", digest(ADMISSION), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    run = sub.add_parser("pilot")
    run.add_argument("id", choices=PILOTS)
    run.add_argument("--resume", action="store_true")
    sub.add_parser("admit").add_argument("--review", required=True, help="public visual review notes")
    args = cli.parse_args()
    with controller():
        sp.run([sys.executable, "-B", str(STUDY / "src/environment.py")], check=True)
        if args.action == "pilot":
            pilot(args.id, args.resume)
        else:
            admit(args.review)


if __name__ == "__main__":
    main()
