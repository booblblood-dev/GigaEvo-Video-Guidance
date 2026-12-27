"""Read the eight registered fal invoice events. Never submit, retry or fetch unrelated requests.

Run on the Windows research host with Python -I -S -B. The output excludes
the token, account, job URLs, IDs and all invoices outside this study.
"""
from decimal import Decimal
import hashlib
import http.client
import json
import os
from pathlib import Path
import runpy
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
BROKER = runpy.run_path(str(ROOT / "src/fal_broker.py"))


def reconcile():
    journal = Path(os.environ["LOCALAPPDATA"]) / "GigaEvo-Imagination-K"
    ids = {}
    for name in BROKER["TAGS"]:
        job = json.loads((journal / (name + ".json")).read_text(encoding="utf-8"))
        rid = BROKER["request_id"](job["request_id"])
        if rid in ids or job["channel"] != "api":
            raise ValueError("Check journal")
        ids[rid] = name
    endpoint = BROKER["ENDPOINT"]
    query = urllib.parse.urlencode(dict(endpoint_id=endpoint, request_id=",".join(ids), limit=50))
    con = http.client.HTTPSConnection("api.fal.ai", timeout=20)
    try:
        con.request("GET", "/v1/models/billing-events?" + query,
                    headers={"Authorization": "Key " + BROKER["vault"](), "Accept": "application/json"})
        answer = con.getresponse()
        if answer.status != 200:
            raise RuntimeError(f"Billing returned {answer.status}. No invoice exported.")
        rows = json.loads(answer.read(), parse_float=Decimal)["billing_events"]
    finally:
        con.close()
    checked = {}
    for entry in rows:
        rid = entry["request_id"]
        if rid not in ids or entry["endpoint_id"] != endpoint or ids[rid] in checked:
            raise ValueError("Unexpected event")
        checked[ids[rid]] = dict(request_id_sha256=hashlib.sha256(rid.encode()).hexdigest(),
                                 cost_total_usd=str(entry["cost_total"]),
                                 output_units=str(entry["output_units"]),
                                 catalog_unit_price_usd=str(entry["unit_price"]))
    if set(checked) != set(ids.values()):
        raise ValueError("Incomplete billing record")
    total = sum(Decimal(e["cost_total_usd"]) for e in checked.values())
    report = dict(source="https://api.fal.ai/v1/models/billing-events", endpoint_id=endpoint,
                  events=checked, total_usd=str(total))
    target = ROOT / "data/verification/billing.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((json.dumps(report, indent=2, sort_keys=True) + "\n").encode())
    print(f"Matched {len(rows)} events, {total} USD")


if __name__ == "__main__":
    reconcile()
