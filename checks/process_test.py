from pathlib import Path
from gigaevo_robotics.runs import workspace as w
import os,subprocess,tempfile,sys,signal,time
from unittest.mock import patch
from contextlib import contextmanager
with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/'test.pid'
    with subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']) as child:
        try:
            assert not w.is_alive(p)
            w.claim_pid(p,child.pid)
            assert w.is_alive(p)
            with patch.object(w.psutil.Process,'create_time',return_value=0.):
                assert w.is_alive(p),'clock change'
                try:
                    w.claim_pid(p)
                except SystemExit:
                    pass
                else:
                    raise AssertionError('double claim')
                assert p.read_text().split()[0]==str(child.pid)
                stamp=w._wsl_stamp(p)
                real=stamp.read_text()
                stamp.write_text(real.rstrip()+'1\n')
                assert not w.is_alive(p),'recycled start identity'
                stamp.write_text(real)
            child.terminate()
            child.wait(timeout=8)
            assert not w.is_alive(p)
            w.claim_pid(p)
            assert w.is_alive(p)
            # Separate process reading PID, like independent pool manager.
            subprocess.run([sys.executable,'-c','from pathlib import Path;from gigaevo_robotics.runs.workspace import is_alive;import sys;assert is_alive(Path(sys.argv[1]))',str(p)],check=True)
        finally:
            if child.poll() is None: child.terminate()
    print('pass: clock correction, duplicate claim, recycled PID, actual exit, separate reader')

