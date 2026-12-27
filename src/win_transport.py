"""Use the host OS TCP stack for the isolated Linux CLI in WSL.
Local ephemeral listener. No TLS termination or data logging. CONNECT targets are
restricted to the public addresses of GigaEvo's fixed provider allowlist and port 443.
The normal per-call GigaEvo SNI and sandbox checks remain in place."""
import os,sys,asyncio,ipaddress,socket,contextlib,shutil
from gigaevo_robotics.coding_agents.egress import CODEX_HOSTS,client_hello_sni
from pathlib import Path
from contextlib import asynccontextmanager
CLIENT=r"""
import os, socket, sys, threading, msvcrt, ipaddress
msvcrt.setmode(0,os.O_BINARY)
msvcrt.setmode(1,os.O_BINARY)
ip=ipaddress.ip_address(sys.argv[1])
assert ip.is_global
s=socket.create_connection((str(ip),443),timeout=10)
s.settimeout(340)
def send():
    try:
        while True:
            chunk=os.read(0,65536)
            if not chunk: break
            s.sendall(chunk)
    finally:
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
os.write(1,b'+')
threading.Thread(target=send,daemon=True).start()
while True:
    data=s.recv(65536)
    if not data:break
    while data:
        data=data[os.write(1,data):]
s.close()
"""
class HostRoute:
    def __init__(self):
        self.py=shutil.which('python.exe')
        assert self.py and self.py.startswith('/mnt/c/')
        self.active=set()
    async def handle(self,reader,writer):
        self.active.add(asyncio.current_task())
        proc=None
        tasks=[]
        try:
            head=await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'),10)
            method,addr,http=head.split(b'\r\n',1)[0].decode('ascii').split()
            host,port=addr.rsplit(':',1)
            if method!='CONNECT' or port!='443':return
            ip=ipaddress.ip_address(host.strip('[]'))
            if not ip.is_global:return
            writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            await writer.drain()
            hdr=await asyncio.wait_for(reader.readexactly(5),10)
            if hdr[0]!=22 or int.from_bytes(hdr[3:5],'big')>16384:return
            hello=hdr+await asyncio.wait_for(reader.readexactly(int.from_bytes(hdr[3:5],'big')),10)
            sni=client_hello_sni(hello)
            if sni not in CODEX_HOSTS:return
            vetted=await asyncio.get_running_loop().getaddrinfo(sni,443,type=socket.SOCK_STREAM)
            if str(ip) not in {v[4][0] for v in vetted}:return
            proc=await asyncio.create_subprocess_exec(self.py,'-I','-S','-c',CLIENT,str(ip),stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
            if await asyncio.wait_for(proc.stdout.readexactly(1),12)!=b'+':return
            proc.stdin.write(hello);await proc.stdin.drain()
            async def copy(src,dst):
                while b:=await asyncio.wait_for(src.read(65536),350):
                    dst.write(b);await dst.drain()
            tasks=[asyncio.create_task(copy(reader,proc.stdin)),asyncio.create_task(copy(proc.stdout,writer))]
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        except (ValueError,asyncio.IncompleteReadError,asyncio.TimeoutError,TimeoutError,OSError):pass
        finally:
            for t in tasks:t.cancel()
            if tasks:await asyncio.gather(*tasks,return_exceptions=True)
            writer.close()
            if proc:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
                    await asyncio.wait_for(proc.wait(),3)
                if proc.returncode is None:
                    with contextlib.suppress(Exception):proc.kill()
            self.active.discard(asyncio.current_task())
@asynccontextmanager
async def connect_host():
    route=HostRoute()
    server=await asyncio.start_server(route.handle,'127.0.0.1',0,limit=16384)
    env=dict(os.environ)
    env['HTTPS_PROXY']='http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
    try:
        yield env
    finally:
        server.close()
        await server.wait_closed()
        for t in list(route.active):t.cancel()
        await asyncio.gather(*route.active,return_exceptions=True)
async def serve():
    async with connect_host() as env:
        proc=await asyncio.create_subprocess_exec(*sys.argv[1:],env=env)
        return await proc.wait()
if __name__=='__main__':sys.exit(asyncio.run(serve()))
