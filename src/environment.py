"""Record only version strings and integrity information. Run from an ordinary WSL shell."""
import argparse, hashlib, json, os, platform, re, shutil, subprocess as sp
from pathlib import Path

STUDY=Path(__file__).resolve().parents[1]
G=Path(os.environ["GIGAEVO_HOME"])
C=STUDY/"configs"
PROBE="""import importlib.metadata as m, json, sys, platform
print(json.dumps(dict(python=platform.python_version(),packages=sorted(set(
  d.metadata['Name']+'=='+d.version for d in m.distributions() if d.metadata['Name']),key=str.lower))))
"""
def run(*a,where=None):
    return sp.check_output(a,cwd=where,text=True).strip()

def digest(p):
    with open(p,"rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def check_lists():
    for row in (STUDY/"checks/render_sources.sha256").read_text().splitlines():
        h,key=row.split(maxsplit=1)
        path=(STUDY if key.startswith(("src/","checks/")) else G)/key
        assert h==digest(path),f"source mismatch {key}"

def gather():
    check_lists()
    envs={"engine":Path(os.environ["ENGINE_PYTHON"]),"worker":Path(os.environ["MS_PYTHON"]),
          "launcher":G/"repo/.venv/bin/python"}
    cpu=next(x.split(":",1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
             if x.startswith("model name"))
    image=(C/"image.lock").read_text().strip()
    assert run("docker","image","inspect","--format","{{.Id}}",image)==image
    version=run("codex","--version")
    assert version=="codex-cli 0.178.0"
    report=dict(gpu=run("nvidia-smi","--query-gpu=name,memory.total,driver_version",
                        "--format=csv,noheader","--id=0"),
                kernel=platform.release(),system=platform.freedesktop_os_release()["PRETTY_NAME"],
                architecture=platform.machine(),cpu=cpu,logical_cpus=os.cpu_count(),
                windows_python=run("python.exe","-I","-S","--version"),
                codex=version,docker=run("docker","version","--format","{{.Client.Version}} / {{.Server.Version}}"),
                image=image,robotics_tree=run("git","rev-parse","HEAD^{tree}",where=G/"repo"),
                os_packages=run("dpkg-query","-W","-f="+chr(36)+"{binary:Package}="+chr(36)+"{Version}\\n",
                    "mesa-vulkan-drivers","libvulkan1","libseccomp2","libegl-mesa0","git").splitlines(),
                executables={},python={})
    files={k:Path(shutil.which(k)) for k in ("codex","docker","uv","bash","git")}
    files.update({k+"-python":p for k,p in envs.items()})
    files["ffmpeg"]=Path(run(envs["worker"],"-I","-B","-c","import imageio_ffmpeg as f;print(f.get_ffmpeg_exe())"))
    files["environment.sh"]=G/"tools/environment.sh"
    for k,path in files.items():
        report["executables"][k]=dict(sha256=digest(path),bytes=path.stat().st_size)
    assert report["robotics_tree"]=="a4892570d89c844f0f46d1aff04f50b15b3f08a0"
    report["font_sha256"]=digest("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
    snapshots={}
    for k,py in envs.items():
        doc=json.loads(run(py,"-I","-B","-c",PROBE))
        assert all(re.fullmatch(r"[a-zA-Z0-9._+-]+==[A-Za-z0-9+.!_-]+",s) for s in doc["packages"])
        name="packages-"+k+".lock"
        snapshots[name]="".join(x+"\n" for x in doc["packages"])
        report["python"][k]=dict(version=doc["python"],packages=len(doc["packages"]),file=name,
            sha256=hashlib.sha256(snapshots[name].encode()).hexdigest())
    snapshots["environment.json"]=json.dumps(report,indent=2,sort_keys=True)+"\n"
    return snapshots

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--save",action="store_true",help="initial write, refuses to overwrite a different inventory")
    opt=cli.parse_args()
    for name,value in gather().items():
        path=C/name
        if not path.exists() and opt.save:
            with path.open("x") as f:f.write(value)
        assert path.read_text()==value,f"environment drift in {name}"
        print(name,digest(path))
