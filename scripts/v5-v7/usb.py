#!/usr/bin/env python3
"""Optional D-100 check. No output unless an explicit USB playback endpoint AND --silence are given."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime
import urllib.request
import urllib.error

sys.dont_write_bytecode = True
from support import RESULTS, ensure, save, preflight, hostpath, stamp, port_free
from start import lock

API = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SECONDS = 6
ENCODING = {16:"S16_LE", 24:"S24_3LE", 32:"S32_LE"}


def inventory(root=Path("/proc/asound")):
    endpoints = {}
    for card in sorted(root.glob("card[0-9]*")):
        if not (card/"usbid").is_file() or not (card/"id").is_file():
            continue
        card_id = (card/"id").read_text().strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", card_id):
            continue
        for pcm in sorted(card.glob("pcm*p")):
            found = re.fullmatch(r"pcm([0-9]+)p",pcm.name)
            if found and (pcm/"info").is_file():
                endpoints[(card_id, found[1])] = pcm
    return endpoints


def silence(f, bits):
    with wave.open(str(f),"wb") as w:
        w.setparams((2,bits//8,48000,0,"NONE",""))
        w.writeframes(bytes(48000*SECONDS*2*(bits//8)))


def api(queue=False):
    body = json.dumps({"index":0, "tracks":[{"id":1,"durationMs":1000*SECONDS}]}).encode() if queue else None
    req = urllib.request.Request("http://127.0.0.1:8787/api/"+("queue" if queue else "status"),
                                 data=body, headers={"Content-Type":"application/json"},
                                 method="PUT" if queue else "GET")
    with API.open(req,timeout=3) as resp:
        r = json.load(resp)
    ensure(r["mode"] == "standalone" and r["sourceMode"] == "track" and not r["failed"],
           "Hostの再生エラー。ホストログと対応形式を確認してください。")
    return r


def params(sub):
    def parse(name, keys):
        lines=(sub/name).read_text().splitlines()
        return {a.strip():b.strip() for line in lines if ":" in line
                for a,b in [line.split(":",1)] if a.strip() in keys}
    return dict(hw=parse("hw_params",("access","format","channels","rate","period_size","buffer_size")),
                sw=parse("sw_params",("start_threshold","stop_threshold","avail_min")),
                state=parse("status",("state",)).get("state",""))


def play(tmp, key, path, bits, dest, record):
    # The only input created or accepted here is newly generated digital silence.
    f = tmp/"silence.wav"
    silence(f,bits)
    env = {k:v for k,v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_")) and k!="LD_PRELOAD"}
    env.update(AUDIOOS_MODE="standalone",AUDIOOS_SOURCE_MODE="track",AUDIOOS_ALSA_BUFFER_MS="80",
               AUDIOOS_DEVICE="hw:CARD="+key[0]+",DEV="+key[1])
    ensure(inventory().get(key)==path, "USB機器が変化しました。再確認してください。")
    port_free()
    with (dest/"host.log").open("xb") as log, subprocess.Popen(
            [hostpath(tmp/"v7",7),f],env=env,stdout=log,stderr=subprocess.STDOUT) as proc:
        try:
            for _ in range(80):
                ensure(proc.poll() is None,"Hostの起動に失敗しました。")
                try:
                    state=api()
                    break
                except urllib.error.URLError:
                    time.sleep(.05)
            else:
                raise RuntimeError("Hostの起動がタイムアウトしました。")
            ensure(not state["playing"] and proc.poll() is None,"Hostが待機中ではありません。")
            t0 = time.monotonic()
            s = api(True)
            running = 0
            while s["playing"] or s["loading"]:
                ensure(time.monotonic()-t0 < SECONDS+15 and proc.poll() is None, "タイムアウトまたはHost終了")
                if s["playing"]:
                    for sub in path.glob("sub[0-9]*"):
                        a = params(sub)
                        ensure(a["state"] != "XRUN", "XRUN検出")
                        if a["state"]=="RUNNING":
                            running+=1
                            record["actual"]=a
                time.sleep(.12)
                s = api()
            record.update(elapsed_s=round(time.monotonic()-t0,3), running_samples=running,
                          final_position_ms=s["elapsedMs"])
            ensure(running and s["elapsedMs"]==SECONDS*1000 and s["memoryBytes"]==0 and
                   record["elapsed_s"]>=SECONDS-0.25, "実行時間・残量・デバイスの動作状態を確認できません。")
            hw=record["actual"]["hw"]
            ensure(hw.get("format")==ENCODING[bits] and hw.get("rate","").split(" ")[0]=="48000"
                   and hw.get("channels")=="2","ALSAの適用形式が一致しません。")
            record["status"]="SILENCE_COMPLETED"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    parser=argparse.ArgumentParser(description="USB出力候補を表示。明示指定した場合だけ6秒間の無音PCMを送出。")
    parser.add_argument("--silence",nargs=2,metavar=("CARD_ID","DEVICE"))
    parser.add_argument("--bits",type=int,choices=list(ENCODING),default=16)
    args=parser.parse_args()
    devices=inventory()
    if not args.silence:
        if not devices:
            print("USB再生先を検出できません。Linuxの /proc/asound と接続状態を確認してください。")
        for (i,n),path in devices.items():
            print(f"CARD_ID={i}   DEVICE={n}   {path}")
            for f in sorted(path.parent.glob("stream[0-9]*")):
                print("\n".join(f.read_text(errors="replace").split("Capture:")[0].splitlines()[:26]))
        print("一覧表示のみ。音声デバイスは開いていません。")
        return
    key = tuple(args.silence)
    ensure(key in devices,"指定されたUSB再生先がありません。python3 usb.py で確認してください。")
    RESULTS.mkdir(exist_ok=True)
    with lock(), tempfile.TemporaryDirectory(dir=RESULTS) as tmp:
        tmp=Path(tmp).resolve()
        info=preflight(tmp)
        dest=RESULTS/("usb-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
        dest.mkdir()
        r=dict(start_utc=stamp(),bits=args.bits,rate=48000,seconds=SECONDS,endpoint=key,
               host=info["builds"]["7"]["host"],status="INCOMPLETE")
        try:
            play(tmp,key,devices[key],args.bits,dest,r)
            print("無音PCM送出を確認。V5〜V7の合否とは別記録です。")
        except Exception as e:
            r.update(error=str(e))
            raise
        finally:
            save(dest/"usb.json",r)
            print("USB記録",dest)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        print("USB確認未完了　"+str(exc),file=sys.stderr)
        sys.exit(2)
