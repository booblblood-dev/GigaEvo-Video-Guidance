"""Process-independent counters for the wall clock, CPU, memory, disk and local GPU."""
import csv, json, os, shutil, subprocess, sys, time, threading, contextlib
from datetime import datetime,timezone
from pathlib import Path
import psutil

GIB=1024**3
DEVICES=("utilization.gpu","memory.used","memory.total","temperature.gpu","power.draw")
WIN_CODE="""import ctypes,time
# MEMORYSTATUSEX with eight uint64-sized fields including the header.
buf=(ctypes.c_uint64*8)()
buf[0]=ctypes.sizeof(buf)
assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(buf))
print(time.time(),buf[2],buf[1])"""

def clocks():
    return dict(ts=time.time(),utc=datetime.now(timezone.utc).isoformat(),mono=time.monotonic(),
                raw=time.clock_gettime(time.CLOCK_MONOTONIC_RAW))

def sample(windows=True):
    r=clocks()
    mem=psutil.virtual_memory()
    r.update(cpu_pct=psutil.cpu_percent(),wsl_available_gib=round(mem.available/GIB,3),
             wsl_total_gib=round(mem.total/GIB,3),wsl_swap_used_gib=round(psutil.swap_memory().used/GIB,3),
             wsl_free_gib=round(shutil.disk_usage("/").free/GIB,3),
             win_free_gib=round(shutil.disk_usage("/mnt/c").free/GIB,3))
    def read(*cmd):
        return subprocess.check_output(cmd,text=True,timeout=8,stderr=subprocess.DEVNULL).strip()
    try:
        row=next(csv.reader(read("nvidia-smi","--query-gpu="+",".join(DEVICES),
                "--format=csv,noheader,nounits","--id=0").splitlines()))
        for k,v in zip(("gpu_pct","vram_mib","vram_total_mib","temp_c","power_w"),row):
            try: r[k]=float(v)
            except ValueError: r[k]=None
    except Exception as exc:
        r["gpu_read_error"]=type(exc).__name__
    if windows:
        try:
            clock,free,total=map(float,read("python.exe","-I","-S","-c",WIN_CODE).split())
            r.update(host_ts=clock,win_available_gib=round(free/GIB,3),win_total_gib=round(total/GIB,3))
        except Exception as exc:
            r["win_read_error"]=type(exc).__name__
    return r

@contextlib.contextmanager
def watch(path,period=12):
    path=Path(path)
    done=threading.Event()
    def run():
        n=0
        while True:
            then=time.monotonic()
            try:
                r=sample(n%3==0)
            except Exception as exc:
                r=dict(**clocks(),read_error=type(exc).__name__)
            with path.open("a") as f:
                f.write(json.dumps(r)+"\n")
            n+=1
            if done.wait(max(1,period-(time.monotonic()-then))):
                return
    t=threading.Thread(target=run,daemon=True)
    t.start()
    try: yield
    finally:
        done.set()
        t.join(timeout=18)

if __name__=="__main__":
    if len(sys.argv)==1:
        print(json.dumps(sample()))
    else:
        with watch(sys.argv[1]):
            sys.exit(subprocess.call(sys.argv[2:]))
