"""Post-search export only. Access to cross-search material begins after all final seals."""
import argparse, os, re, subprocess as sp, json, shutil
from pathlib import Path
from freeze import STUDY, LAB, LOCK, digest, doc, now, once, locked, branchrows, hashbytes, require_admission
from campaign import records

def run(verify_media=False,only=None):
    state,all_rows=locked()
    require_admission()
    rows=branchrows(all_rows)
    assert len(rows)==12 and {r["settings"]["arm"] for r in rows}==set("AK")
    names=[r["id"] for r in rows]
    assert all((LAB/tag/"final-sealed.json").is_file() for tag in names)
    assert not any((LAB/r["id"]/"progress.jsonl").exists() for r in all_rows if r not in rows)
    events=records(LAB/"campaign.jsonl")
    assert events[-1]["event"]=="all_sessions_sealed" and events[-1]["count"]==len(rows)
    assert all(set(r)<=set("ts utc mono raw event session seconds count lock recovery rc phase extend".split()) for r in events)
    once(STUDY/"data/campaign.jsonl",(LAB/"campaign.jsonl").read_bytes())
    # No account data or host identifiers in these records.
    log=LAB/"admission/scored/heldout_ledger.jsonl"
    selected=[]
    for record in records(log):
        row={k:v for k,v in record.items() if k not in ("host","pid")}
        if "run" in row:
            path=Path(row["run"])
            assert path.parents[2].name in names and path.parents[3]==LAB
            row["id"]=path.parents[2].name
            row["run"]=path.name
        selected.append(json.dumps(row,sort_keys=True)+"\n")
    once(STUDY/"data/heldout_ledger.jsonl","".join(selected).encode())
    if only:assert only in names
    index=[]
    for tag in names:
        if only and tag!=only:continue
        def call(action):
            sp.run(["bash","src/study.sh",action,tag],check=True,cwd=STUDY)
        seal=STUDY/f"runs/{tag}/SHA256SUMS"
        if not seal.is_file():
            reserve=shutil.disk_usage("/mnt/c").free
            if reserve<8*2**30:raise RuntimeError("inspect remaining drive space")
            call("export")
        if verify_media and not (STUDY/f"checks/media-{tag}.json").is_file():
            call("check-media")
        if verify_media:
            proof=doc(STUDY/f"checks/media-{tag}.json")
            assert proof["clips"]>0 and proof["frames"]>0 and not proof["errors"],tag
        index.append(dict(id=tag,sha256=digest(seal),run=doc(seal.parent/"EXPORT.json")["run_id"]))
        print(now(),tag,"ready",flush=True)
    if not only:once(STUDY/"data/run-index.json",index)

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--check-media",action="store_true")
    cli.add_argument("--only")
    args=cli.parse_args()
    run(args.check_media,args.only)
