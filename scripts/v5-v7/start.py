#!/usr/bin/env python3
"""AudioOS V5–V7 local verification. Run from the extracted folder with Python 3.10+."""
import argparse
from datetime import datetime
import os
import platform
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from support import BASE, RESULTS, stamp, save, read, port_free, preflight, ensure
from program import PLANS, CASES, V5, specs, invocation, check_evidence, rows
from observe import watch, incidents
from reports import progress, archive, report, try_read


def duration(seconds):
    h, rem = divmod(int(seconds), 3600)
    return f"{h:02d}:{rem//60:02d}:{rem%60:02d}"


def lock():
    import fcntl
    f = (RESULTS/".lock").open("a")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        raise RuntimeError("ほかの試験が実行中です。python3 start.py status で確認できます。")
    return f


def show(root):
    state = read(root/"session.json")
    print(f"{root.name}　{state['status']}")
    for s in state["stages"]:
        print(f"  {s['case']}　{s['status']}　{progress(root/s['folder'], s['case'])}")
    if state["status"] == "RUNNING":
        try:
            with lock():
                print("試験プロセスが終了しています。python3 start.py collect で途中記録を回収してください。")
        except RuntimeError:
            pass
    else:
        print("記録", root.with_suffix(".zip"))


def session(which):
    candidate = which or (RESULTS/"latest").read_text().strip()
    ensure(re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[a-z0-9-]+",candidate), "結果フォルダー名が不正です。")
    root = RESULTS/candidate
    ensure(root.is_dir() and not root.is_symlink() and (root/"session.json").is_file(), "実行結果が見つかりません。")
    return root


def closeout(root, state):
    save(root/"session.json",state)
    report(root,state)
    print("結果ZIP", archive(root))
    print("判定表", root/"report.md")


def recover(root):
    state = read(root/"session.json")
    if state["status"] == "RUNNING":
        state["status"] = "INCOMPLETE"
        state["error"] = "実行途中で中断。別の実行と合算せず、当該試験を最初からやり直してください。"
        for stage in state["stages"]:
            if stage["status"] == "RUNNING":
                stage["status"] = "INCOMPLETE"
    closeout(root, state)


def terminate(p):
    # The subprocess is started in its own session. Only signal that process group.
    try:
        os.killpg(p.pid, signal.SIGTERM)
        try:
            p.wait(timeout=4)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(timeout=3)
    except ProcessLookupError:
        pass


def trial(key, dest, temp, state):
    port_free()
    ensure(shutil.disk_usage(dest).free > 640*1048576, "ディスク空きが不足しています。")
    out = dest/"data"
    env = {k:v for k,v in os.environ.items() if not k.startswith(("AUDIOOS_", "ALSA_")) and
           k not in ("LD_PRELOAD","PYTHONPATH","PYTHONHOME")}
    def info(elapsed):
        print(f"  {key}　経過 {duration(elapsed)}　{progress(dest,key)}", flush=True)
    cmd = invocation(key,temp,out)
    with (dest/"runner.log").open("xb") as log:
        p = subprocess.Popen(cmd, cwd=dest, env=env, stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            detail = watch(p, dest, state["monitor"], CASES[key][0], info)
        except BaseException:
            terminate(p)
            raise
    # Remove only numbered WAV fixtures produced in this unique V5 case.
    if key in V5:
        for i in range(1,9):
            (out/f"{i}.wav").unlink(missing_ok=True)
    if detail["suspend_estimate_ns"] > 1_000_000_000:
        return "INCOMPLETE", "実行中にサスペンド相当の時計差を検出。スリープ設定を確認してください。"
    if p.returncode != 0:
        if incidents(dest) or any(e[8] for n,*_ in specs(key) for e in rows(out/n)):
            return "FAIL", "バッファ枯渇を記録。該当曲のHostログを確認してください。"
        return "FAIL", f"試験プログラムが異常終了しました（終了値 {p.returncode}）。{dest.name}/runner.log を確認してください。"
    check_evidence(key, out, state["environment"]["builds"])
    return "PASS", ""


def run(args, temp, env):
    course = args.command
    plan = list(PLANS[course])
    root = RESULTS/(datetime.now().strftime("%Y%m%d-%H%M%S-%f-")+course)
    root.mkdir()
    for source in ("v5/build.json","v7/build-v7.json"):
        shutil.copyfile(temp/source, root/Path(source).name)
    state = dict(course=course, plan=plan, start_utc=stamp(), environment=env,
                 monitor=not args.no_timer, status="RUNNING", stages=[])
    save(root/"session.json",state)
    (RESULTS/"latest").write_text(root.name+"\n")
    total = duration(sum(CASES[n][0] for n in plan))
    print(f"{course}　PCM合計 {total} ＋準備・集計　{root.name}", flush=True)
    print("停止は Ctrl+C。進捗は別の端末で python3 start.py status", flush=True)
    try:
        index = 0
        while index < len(plan):
            key = plan[index]
            index += 1
            dest = root/f"{index:02d}-{key}"
            dest.mkdir()
            current = dict(case=key, folder=dest.name, status="RUNNING", start_utc=stamp())
            state["stages"].append(current)
            save(root/"session.json",state)
            print(f"[{index}/{len(plan)}] {CASES[key][1]}　目安 {duration(CASES[key][0])}", flush=True)
            try:
                status, why = trial(key, dest, temp, state)
            except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
                status, why = "FAIL", "実行または記録の照合に失敗　" + str(exc)
            current.update(status=status, why=why, end_utc=stamp())
            print(f"  {key}　{status}　{progress(dest,key)}　{why}",flush=True)
            shortage = status == "FAIL" and bool(incidents(dest))
            if shortage and course in ("day","ram","after") and key in ("track-80","album-80"):
                extra = key.replace("-80","-500")
                plan.insert(index, extra)
                print(f"  同じ4曲の {extra} を別の試験として追加します。",flush=True)
            save(root/"session.json",state)
            report(root,state)
            # Independent 8 h trials. Preserve a failed result, but still measure
            # the other sources. An interruption or suspend stops the session.
            if status == "INCOMPLETE" or (status == "FAIL" and not shortage and course != "v7-all"):
                break
        states = [stage["status"] for stage in state["stages"]]
        if "INCOMPLETE" in states:
            state["status"] = "INCOMPLETE"
        elif len(states) == len(plan) and all(s == "PASS" for s in states):
            state["status"] = "PASS"
        else:
            state["status"] = "FAIL"
    except KeyboardInterrupt:
        state.update(status="INCOMPLETE",error="中断されました。途中までの記録を保存しました。")
    except Exception as exc:
        state.update(status="INCOMPLETE",error=f"集計中断　{exc}")
    finally:
        for s in state["stages"]:
            if s["status"] == "RUNNING":
                s["status"] = "INCOMPLETE"
        state["end_utc"] = stamp()
        print("全体", state["status"], state.get("error",""),flush=True)
        closeout(root,state)
    return {"PASS":0, "FAIL":1, "INCOMPLETE":2}[state["status"]]


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="AudioOS　Linux 手元試験。操作対象は試験用の仮想ALSAのみ。")
    parser.add_argument("command",nargs="?",default="check", choices=["check","status","collect","list",*PLANS])
    parser.add_argument("--no-timer",action="store_true",help="外部の20 msタイマーとstealの追加観測を止める")
    parser.add_argument("--session",help="status / collect 対象のフォルダー名（省略時は直近）")
    args = parser.parse_args()
    if args.command == "list":
        for k, stages in PLANS.items():
            print(f"{k:16s} {duration(sum(CASES[v][0] for v in stages))}   "+
                  (CASES[k][1] if k in CASES else " → ".join(stages)))
        return 0
    ensure(platform.system()=="Linux", "UbuntuなどのLinuxで実行してください。")
    RESULTS.mkdir(exist_ok=True)
    if args.command in ("status","collect"):
        ensure(args.session or (RESULTS/"latest").exists(),"結果がまだありません。")
        root = session(args.session)
        if args.command == "status":
            show(root)
        else:
            with lock():
                recover(root)
        return 0
    if args.session:
        parser.error("--session は status / collect だけに指定できます。")
    with lock(), tempfile.TemporaryDirectory(dir=RESULTS,prefix=".runtime-") as job:
        temp = Path(job).resolve()
        env = preflight(temp)
        if args.command == "check":
            print("事前確認 OK　実行確認は python3 start.py boot")
            return 0
        signal.signal(signal.SIGTERM, interrupt)
        signal.signal(signal.SIGHUP, interrupt)
        return run(args,temp,env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print("実行できません　"+str(exc), file=sys.stderr)
        sys.exit(2)
