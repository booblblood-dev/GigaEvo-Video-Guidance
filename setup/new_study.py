"""Make an empty study on the same pinned software. Never starts jobs or contacts a service.

The upstream checkout, installed interpreters and Docker prerequisites are
separate. Run setup/install-env.sh from the complete distribution first.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
LOCK = "971309666b778e80d4d7a8785e43b53d32ddd5f9af36df5508d0790b87f05a23"


def inputs():
    raw = (SOURCE / "data/preregistration.json").read_bytes()
    if sha256(raw).hexdigest() != LOCK:
        raise ValueError("Unknown experiment registration")
    originals = json.loads(raw)["sources"]
    variants = json.loads((SOURCE / "data/verification/distribution.json").read_bytes())
    if set(variants) != {"src/env.sh", "src/fal_broker.py"}:
        raise ValueError("Unexpected path substitutions")
    files = {}
    for name, digest in originals.items():
        src = SOURCE / name
        data = src.read_bytes()
        if sha256(data).hexdigest() != digest:
            alt = variants[name]
            if alt["registered"] != digest or alt["portable"] != sha256(data).hexdigest():
                raise ValueError(name)
        if name not in ("configs/environment.json", "configs/image.lock"):
            files[name] = data
    for name in (".gitignore", ".gitattributes", "setup/serve_series.py", "checks/test_broker.py",
                 "checks/check_submission.py", "setup/GigaEvo-Robotics-LICENSE.txt"):
        files[name] = (SOURCE / name).read_bytes()
    return files


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("destination", type=Path)
    dest = cli.parse_args().destination.resolve()
    if dest.exists() or dest.is_relative_to(SOURCE):
        raise ValueError("Use a new directory outside the original study")
    files = inputs()
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in files.items():
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
    for name in ("data", "local"):
        (dest / name).mkdir(mode=0o700)
    print("Fresh study files:", len(files))
    print("No results, authorizations, local image or hardware inventory copied.")
    print("Next: create a new L in Linux and follow the setup procedure from the original README.")


if __name__ == "__main__":
    main()
