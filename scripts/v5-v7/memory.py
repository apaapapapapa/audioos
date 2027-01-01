"""Supplemental V6 regressions and V7 single-cycle measurements. Synthetic inputs only."""
from pathlib import Path
import array
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error

V6_IDS = [1, 5, 2, 6, 3, 7, 4, 8, 1]


def reject_large(v, v5dir, work, out):
    """Check 413 without disturbing an active two-second album. V7 Host, V5 test sink."""
    c = v.v5
    inputs = work / "limit"
    files = c.prepare(inputs, [1], 2)
    big = inputs / "large.wav"
    c.fixture(big, 4, 2)
    out.mkdir()
    env = {k: s for k, s in os.environ.items() if not k.startswith(("ALSA_", "AUDIOOS_"))}
    env.update(AUDIOOS_MODE="standalone", AUDIOOS_SOURCE_MODE="album", AUDIOOS_MEMORY_MIB="1",
               AUDIOOS_DEVICE="hw:V5,0", ALSA_CONFIG_PATH=str(inputs / "alsa.conf"),
               ALSA_PLUGIN_DIR=str(v5dir / "target/v5/alsa"))
    def submit(n):
        return c.request({"index": 0, "tracks": [{"id": n, "durationMs": 2000}]})
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 8787))
    with (inputs / "plan").open("rb") as plan, (out / "events.txt").open("xb") as evt, \
            (out / "times.bin").open("xb") as tm, (out / "host.log").open("xb") as log:
        fds = dict(V5_PLAN=plan.fileno(), V5_EVENTS=evt.fileno(), V5_TIMES=tm.fileno())
        env.update({k: str(n) for k, n in fds.items()})
        with subprocess.Popen([v.HOST, *files, big], stdout=log, stderr=subprocess.STDOUT,
                              pass_fds=tuple(fds.values()), env=env) as p:
            try:
                c.configure(p, False)
                c.check(c.request()["memoryLimitBytes"] == 1048576, "memory limit not applied")
                wall, t0 = time.time_ns(), time.monotonic_ns()
                state = submit(1)
                while state["loading"]:
                    c.check(time.monotonic_ns() - t0 < 4*c.NS, "load timeout")
                    time.sleep(0.02)
                    state = c.request()
                c.check(state["playing"] and state["trackId"] == 1, "small album did not start")
                try:
                    submit(2)
                except urllib.error.HTTPError as error:
                    code = error.code
                    error.close()
                    c.check(code == 413, "expected HTTP 413")
                else:
                    raise RuntimeError("oversized replacement was accepted")
                after = c.request()
                c.check(after["playing"] and after["trackId"] == 1 and
                        after["memoryBytes"] == state["memoryBytes"] == 352800, "active queue changed")
                endstate = after
                while endstate["playing"]:
                    c.check(time.monotonic_ns() - t0 < 10*c.NS, "finish timeout")
                    time.sleep(0.025)
                    endstate = c.request()
                end, elapsed = time.monotonic_ns(), time.time_ns() - wall
                c.check(endstate["memoryBytes"] == 0 and endstate["elapsedMs"] == 2000 and
                        not endstate["loading"] and not endstate["paused"], "final memory or position")
            finally:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
    arr = array.array("Q")
    arr.frombytes((out / "times.bin").read_bytes())
    r = c.evaluate((out / "events.txt").read_text(), arr, [1], 2, t0, end, elapsed, 80)
    r.update(result="FAIL" if r["shortages"] else "PASS", expected_s=2, mode="album",
             buffer_ms=80, http=code, preserved_bytes=after["memoryBytes"],
             released_bytes=endstate["memoryBytes"], host_sha256=v.digest(v.HOST),
             plugin_sha256=v.digest(v5dir / "target/v5/alsa/libasound_module_pcm_audioosv5.so"))
    c.write_json(out / "result.json", r)
    return r


def measure(v, scratch, out, source, ms, is_v6):
    c = v.v5
    ids, secs = (V6_IDS, 1) if is_v6 else ([1, 2, 3, 4], 120)
    files = c.prepare(scratch, ids, secs)
    hashes = [v.digest(p) for p in files]
    # Only truncate files created just above, in a new private temp directory.
    sizes = [p.stat().st_size - 44 for p in files]
    initial = c.request
    observed, cleared = [], []
    def inspect(*args):
        s = initial(*args)
        if s["playing"]:
            n = len(observed)
            key = s["trackId"]
            # After the final drain marker, the Host may still publish the
            # last playing state while it closes the stream. Let the original
            # final-state poll enforce stop, exact position and release.
            if n == len(ids):
                c.check(key == ids[-1], "unexpected track during final drain")
                return s
            c.check(key == ids[n], "track order changed")
            expected = sum(sizes) if source == "album" else sizes[key - 1]
            c.check(s["memoryBytes"] == expected, "PCM retention mismatch")
            observed.append({"track": key, "bytes": s["memoryBytes"]})
            if is_v6:
                remove = []
                if source == "album" and n == 0:
                    remove = list(range(1, len(files) + 1))
                if source == "track" and key not in ids[n+1:]:
                    remove = [key]
                for i in remove:
                    p = files[i-1]
                    c.check(p.parent == scratch and not p.is_symlink(), "unsafe fixture path")
                    p.write_bytes(b"")
                    cleared.append(i)
        return s
    old_buffer = v.BUFFER
    v.BUFFER = ms
    c.request = inspect
    try:
        r = v.trial(scratch, out, files, source, ids, secs)
    finally:
        c.request = initial
        v.BUFFER = old_buffer
        if out.exists():
            c.write_json(out / "memory.json", dict(observed=observed, cleared=cleared, sha256=hashes))
    c.check(len(observed) == len(ids), "missing memory sample")
    if is_v6:
        c.check(sorted(cleared) == list(range(1, 9)) and all(p.stat().st_size == 0 for p in files),
                "not all generated inputs were cleared")
    c.check(r["play"]["worker_syscr"] == r["play"]["worker_rchar"] == 0, "read during RAM playback")
    c.write_json(out / "result.json", r)
    return r


def run(v5dir, v7dir, case, root):
    sys.path.insert(0, str(v7dir / "scripts/v7"))
    import run_v7 as v
    build = v.kit()
    root.mkdir()
    data = dict(case=case, result="INCOMPLETE", build=build, trials=[])
    v.write_json(root / "summary.json", data)
    v6 = case == "v6"
    pairs = [(m, b) for b in (80, 500) for m in ("track", "album")] if v6 else [
        (case.split("-")[0], int(case.split("-")[1]))]
    with tempfile.TemporaryDirectory(dir=root, prefix="synthetic-") as folder:
        temp = Path(folder)
        if v6:
            data["trials"].append(reject_large(v, v5dir, temp, root / "0-limit"))
            v.write_json(root / "summary.json", data)
        for n, (mode, size) in enumerate(pairs, 1):
            name = f"{n}-{mode}-{size}"
            print(name, flush=True)
            dest = root / name
            try:
                r = measure(v, temp / name, dest, mode, size, v6)
            except Exception as exc:
                if dest.exists():
                    v.write_json(dest / "result.json", dict(result="FAIL", error=str(exc)))
                raise
            data["trials"].append(r)
            v.write_json(root / "summary.json", data)
    passed = all(t["result"] == "PASS" for t in data["trials"])
    data["result"] = "PASS" if passed else "FAIL"
    v.write_json(root / "summary.json", data)
    v.check(passed, "buffer exhaustion")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], Path(sys.argv[4]).resolve())
