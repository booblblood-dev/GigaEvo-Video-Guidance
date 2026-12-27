"""Pin project-local Docker and the official Codex 0.178.0 token expiry policy in a private clone."""
import subprocess
from pathlib import Path
import os,sys

def replace(p,search,value):
    t=p.read_text()
    assert t.count(search)==1,(p,search)
    t=t.replace(search,value)
    compile(t,str(p),"exec")
    p.write_text(t)

def apply(repo):
    repo=Path(repo).resolve()
    assert repo.name=="repo" and repo.is_relative_to(Path(os.environ['L']).resolve())
    assert subprocess.check_output(['codex','--version'],text=True).strip()=='codex-cli 0.178.0'
    a=repo/"src/gigaevo_robotics/coding_agents"
    p=a/"linux_container.py"
    replace(p,'os.access("/var/run/docker.sock",','os.access("/run/imagab-docker/docker.sock",')
    replace(p,'"DOCKER_HOST": "unix:///var/run/docker.sock"','"DOCKER_HOST": "unix:///run/imagab-docker/docker.sock"')
    replace(p,"assert not pathlib.Path('/var/run/docker.sock').exists()","assert not pathlib.Path('/var/run/docker.sock').exists()\nassert not pathlib.Path('/run/imagab-docker/docker.sock').exists()\nassert not pathlib.Path('/mnt/c/Users').exists()")
    (a/"mount_guard.py").write_bytes(Path(__file__).with_name("mount_guard.py").read_bytes())
    start='            self.argv = [self.docker, "start", "--attach"]'
    replace(p,start,"            from .mount_guard import check_mounts\n"
            "            check_mounts(self.docker, self.name, client_env(), task, reads, writes)\n"+start)
    p=a/"seatbelt_home.py"
    replace(p,"# codex refreshes a login whose last_refresh is older than 8 days (codex-rs TOKEN_REFRESH_INTERVAL)\n_REFRESH_AFTER_S = 8 * 86400",
            "# Codex 0.178.0, codex-rs/login/src/auth/manager.rs:3676-3693.\n# A known exp has priority. The CLI window is 5 min. Require 10 min and a valid exp.")
    replace(p,'if exp < end or refreshed.timestamp() + _REFRESH_AFTER_S < end:',
            'if not (exp >= end and exp < float("inf") and refreshed.timestamp() <= now + 60):')
    # Guarantee private settings throughout the long WSL runs, including clock adjustments.
    subprocess.run([sys.executable, str(Path(__file__).with_name("clock_guard.py"))],cwd=repo,check=True)
if __name__=="__main__": apply(sys.argv[1])
