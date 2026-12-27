"""Check exactly the bytes staged for a Git submission, without emitting matches."""
import re
from pathlib import Path
import subprocess as sp
import sys
import zipfile
import io

ROOT = Path(__file__).resolve().parents[1]
SECRET = re.compile(rb"(?i)(?:fal_sk_[a-z0-9]{12,}|sk-(?:proj-)?[a-z0-9_=-]{24,}"
                    rb"|[a-f0-9]{24,}:[a-f0-9]{24,}|Bearer [a-z0-9_./+-]{18,}"
                    rb"|-----BEGIN [\w ]*PRIVATE KEY-----|x-(?:amz|goog)-signature="
                    rb"|eyJ[a-z0-9_-]{16,}\.[a-z0-9_-]{10,}\.[a-z0-9_-]+"
                    rb"|(?:FAL_KEY|FAL_API_KEY|access_token|refresh_token|OPENAI_API_KEY)"
                    rb"""["'\s:=]{1,6}[a-z0-9._+/-]{16,})""")
PRIVATE = {"local", ".codex", ".ssh", "credentials.json", "auth.json", ".fal", ".netrc",
           "pilot", "runs-private", "host", "tmp", "sandbox", "secrets.json"}


def git(*args):
    return sp.check_output(["git", *args], cwd=ROOT)


def main():
    files = git("ls-files", "-s", "-z").split(b"\0")
    count = 0
    for entry in files:
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, digest, stage = meta.decode().split()
        path = Path(name.decode())
        if (mode not in ("100644", "100755") or stage != "0"
            or PRIVATE.intersection(part.lower() for part in path.parts)
            or path.name.lower().startswith(".env") or path.suffix.lower() in
                {".key", ".pem", ".pfx", ".gz", ".tar", ".7z", ".whl", ".zip", ".bundle", ".vhdx"}):
            sys.exit("Private path, archive or unsupported entry in index. Submission stopped.")
        if path.parts[0] == "runs":
            sys.exit("Use the selected public examples instead of a raw run.")
        data = git("cat-file", "blob", digest)
        if SECRET.search(data) or zipfile.is_zipfile(io.BytesIO(data)):
            sys.exit("Potential credential or archive at index entry %d. Submission stopped." % (count+1))
        count += 1
    if not count:
        sys.exit("Nothing in the Git index")
    print("Inspected", count, "staged files. No matching credentials.")


if __name__ == "__main__":
    main()
