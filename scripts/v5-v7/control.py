"""Optional control. Only the packaged virtual output is shared with the Host."""
import array
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from support import BASE, ensure, sha, save


def run(v7, out):
    sys.path.insert(0,str(v7/"scripts/v7"))
    import run_v7 as v
    v.kit()
    ensure(shutil.which("cc"), "この追加対照試験のみCコンパイラ（cc）が必要です。")
    d=out/"1-direct"
    d.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root=Path(tmp)
        exe=root/"direct"
        source=BASE/"direct.c"
        subprocess.run(["cc","-std=c11","-O2","-Wall","-Wextra","-Werror",source,
                        "-l:libasound.so.2","-o",exe],check=True)
        (root/"alsa.conf").write_text(
            "pcm.hw { @args [ CARD DEV ] @args.CARD { type string } "
            "@args.DEV { type integer } type audioosv5 }\n")
        (root/"plan").write_bytes(v.v5.ROW.pack(1,2,48000,16,120))
        s,c=socket.socketpair(type=socket.SOCK_SEQPACKET)
        with s,c,(root/"plan").open("rb") as plan,(d/"events.txt").open("xb") as e, \
                (d/"times.bin").open("xb") as t,(d/"host.log").open("xb") as err, \
                (d/"writes.csv").open("xb") as csv:
            env={k:b for k,b in os.environ.items() if not k.startswith(("ALSA_","AUDIOOS_"))}
            fds=dict(V5_PLAN=plan.fileno(),V5_EVENTS=e.fileno(),V5_TIMES=t.fileno(),V7_METER=c.fileno())
            env.update({k:str(n) for k,n in fds.items()},ALSA_PLUGIN_DIR=str(v.PLUGIN.parent),
                       ALSA_CONFIG_PATH=str(root/"alsa.conf"))
            with subprocess.Popen([exe,"120","80"],env=env,pass_fds=tuple(fds.values()),
                                  stdout=csv,stderr=err) as proc:
                c.close()
                start,wall=time.monotonic_ns(),time.time_ns()
                try:
                    for opening in (1,0):
                        s.settimeout(12 if opening else 140)
                        b=s.recv(v.MARK.size+1)
                        ensure(len(b)==v.MARK.size and v.MARK.unpack(b)[:2]==(1,opening),"missing boundary")
                        s.sendall(b"+")
                    ensure(proc.wait(timeout=4)==0,"writer failure")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                end,elapsed=time.monotonic_ns(),time.time_ns()-wall
                ensure(os.lseek(plan.fileno(),0,os.SEEK_CUR)==v.v5.ROW.size,"missing plan")
        measurements=array.array("Q")
        measurements.frombytes((d/"times.bin").read_bytes())
        r=v.v5.evaluate((d/"events.txt").read_text(),measurements,[2],120,start,end,elapsed,80)
        r.update(mode="direct",buffer_ms=80,expected_s=120,source_sha256=sha(source),writer_sha256=sha(exe),
                 plugin_sha256=v.digest(v.PLUGIN),result="FAIL" if r["shortages"] else "PASS")
        save(d/"result.json",r)
        save(out/"summary.json",dict(case="control",result=r["result"],trials=[r]))
        ensure(r["result"]=="PASS","buffer exhausted")


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
