"""Run from Windows with python -I -S -B setup/serve_series.py. No credential arguments."""
from pathlib import Path
import argparse
import json
import os
import runpy
import subprocess
import sys
import time

BROKER = Path(__file__).resolve().parents[1] / "src/fal_broker.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab")
    parser.add_argument("--wait", type=int, default=28800)
    args = parser.parse_args()
    journal = Path(os.environ["LOCALAPPDATA"]) / "GigaEvo-Imagination-K"
    for tag in runpy.run_path(str(BROKER))["SERIES"]:
        cmd = [sys.executable, "-I", "-S", "-B", "-u", str(BROKER), "--tag", tag,
               "--wait", str(args.wait)]
        if args.lab:
            cmd.extend(["--lab", args.lab])
        path = journal / (tag + ".json")
        for attempt in range(5):
            result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
            if result.returncode == 0:
                print(tag, "receipt checked", flush=True)
                break
            known = (path.is_file() and json.loads(path.read_bytes()).get("request_id"))
            transient = any(code in result.stderr for code in (
                "TimeoutError", "ConnectionResetError", "RemoteDisconnected",
                "IncompleteRead", "HTTP 502", "HTTP 503", "HTTP 504"))
            if not (known and transient and attempt < 4):
                sys.exit(tag + " stopped. Inspect the original job and broker journal.")
            print(tag, "network interruption, resuming a previously accepted job", flush=True)
            time.sleep(10 + attempt * 5)


if __name__ == "__main__":
    main()
