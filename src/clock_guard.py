"""Use Linux process identity as a second PID stamp in these WSL workspaces.
Keep the stock PID and timestamp for other consumers. No clock settings changed."""
from pathlib import Path
p=Path('src/gigaevo_robotics/runs/workspace.py')
s=p.read_text()
anchor='def write_pid(path: Path, pid: int | None = None) -> None:'
helper='''
def _wsl_start(pid: int) -> str | None:
    # boot ID + kernel start tick (proc_pid_stat field 22) survive wall clock corrections.
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")",1)[1].split()
        if fields[0] in (b"Z", b"X", b"x"):
            return "exited"
        return f"{boot}:{int(fields[19])}"
    except (OSError, IndexError, ValueError):
        return None


def _wsl_stamp(path: Path) -> Path:
    return path.with_name("." + path.name + ".kernel")


'''
for a,b in (
    (anchor,helper+anchor),
    ('    tmp.write_text(f"{pid} {started!r}\\n")', '''    token = _wsl_start(pid)
    if token and token != "exited":
        tmp.write_text(f"{pid} {started!r} {token}\\\\n")
        tmp.replace(_wsl_stamp(path))
    tmp.write_text(f"{pid} {started!r}\\\\n")'''.replace('\\\\n','\\n')),
    ('''    try:
        proc = psutil.Process(pid)
        # a zombie''','''    try:
        spid, stamp, token = _wsl_stamp(path).read_text().split()
    except (OSError, ValueError):
        pass
    else:
        if (spid, stamp) == (pid_s, started_s):
            now_kernel = _wsl_start(pid)
            if now_kernel is not None:
                return token == now_kernel and now_kernel != "exited"
    try:
        proc = psutil.Process(pid)
        # a zombie''')):
    assert s.count(a)==1,(a,s.count(a))
    s=s.replace(a,b)
compile(s,str(p),'exec')
p.write_text(s)

