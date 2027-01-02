"""Single source of truth for the run order, durations and acceptance criteria."""
import sys
from pathlib import Path
from support import BASE, FORMATS, NS, ensure, read, sha
from memory import V6_IDS

MODES = ["streaming", "track", "album"]
# Name, planned PCM seconds, description. Only the 8h entries are endurance runs.
CASES = {
    "control": (120, "追加対照・HostなしのC出力・48 kHz"),
    "smoke": (4, "V5 起動確認"),
    "switch": (151, "V5 再オープン100回・レート変更50回"),
    "v5": (28800, "V5 8時間判定・80 ms"),
    "v5-500": (28800, "V5 別条件8時間・500 ms"),
    "v6": (38, "V6 容量制限とRAM保持・解放"),
    "smoke7": (12, "V7 3方式の起動確認"),
    "pilot": (108, "V7 予備比較・3方式×3組"),
    "track-80": (480, "V7 1曲RAM・4曲1周・80 ms"),
    "album-80": (480, "V7 アルバムRAM・4曲1周・80 ms"),
    "track-500": (480, "補足 1曲RAM・4曲1周・500 ms"),
    "album-500": (480, "補足 アルバムRAM・4曲1周・500 ms"),
    "compare": (16200, "V7 本比較・30分×9試行"),
    "buffers": (10800, "V5 バッファ比較・30分×6試行"),
    "v7-track": (28800, "V7 1曲RAM・8時間判定"),
    "v7-album": (28800, "V7 アルバムRAM・8時間判定"),
    "v7-streaming": (28800, "V7 逐次・8時間判定")
}
PLANS = {
    "v7-all": ["v7-album", "v7-track", "v7-streaming"],
    "day": ["smoke", "switch", "v5", "v6", "pilot", "track-80", "album-80"],
    "quick": ["smoke", "switch", "v6", "pilot"],
    "boot": ["smoke", "smoke7"],
    "ram": ["track-80", "album-80"],
    "after": ["v6", "pilot", "track-80", "album-80"]
}
PLANS.update({k: [k] for k in CASES})
V5 = {"smoke": "smoke", "switch": "switch", "v5": "endurance", "v5-500": "endurance",
      "buffers": "compare-buffer"}
V7 = {"smoke7": "smoke", "pilot": "pilot", "compare": "compare",
      **{"v7-" + k: "endurance" for k in MODES}}


def invocation(key, work, target):
    cmd = [sys.executable, "-E", "-s", "-B"]
    if any(c.isspace() or c in ":,;" for c in str(target)+str(work)):
        cmd.append(BASE/"paths.py")
    if key == "control":
        cmd += [BASE/"control.py", work/"v7", target]
    elif key in V5:
        cmd += [work/"v5/scripts/v5/run.py", V5[key], "--out", target]
        if V5[key] == "endurance":
            cmd += ["--buffer-ms", "500" if key == "v5-500" else "80", "--stop-on-underrun"]
    elif key in V7:
        cmd += [work/"v7/scripts/v7/run_v7.py", V7[key], "--out", target]
        if V7[key] == "endurance":
            cmd += ["--mode", key[3:]]
    else:
        cmd += [BASE/"memory.py", work/"v5", work/"v7", key, target]
    return list(map(str, cmd))


def specs(key):
    """Yield (directory, mode, ms, ids, seconds per track) in original order."""
    cycle = [1, 2, 3, 4]
    if key == "control":
        yield "1-direct", "direct", 80, [2], 120
    elif key in V5:
        if key == "buffers":
            for i, order in enumerate(("AB", "BA", "AB"), 1):
                for arm in order:
                    yield f"{i}{arm}", "streaming", 80 if arm == "A" else 500, cycle*15, 30
        elif key == "switch":
            ids = [a for n in range(50) for a in (1+n%4, 5+n%4, 1+n%4)] + [3]
            yield "1A", "streaming", 80, ids, 1
        elif key == "smoke":
            yield "1A", "streaming", 80, cycle, 1
        else:
            yield "1A", "streaming", 500 if key == "v5-500" else 80, cycle*60, 120
    elif key == "v6":
        yield "0-limit", "album", 80, [1], 2
        for n, mode in enumerate(["track", "album"]*2, 1):
            ms = 80 if n < 3 else 500
            yield f"{n}-{mode}-{ms}", mode, ms, V6_IDS, 1
    elif key in ("smoke7", "pilot", "compare"):
        for i in range(1 if key == "smoke7" else 3):
            for m in MODES[i:] + MODES[:i]:
                yield f"{i+1}-{m}", m, 80, cycle*(15 if key == "compare" else 1), {
                    "pilot": 3, "compare": 30, "smoke7": 1}[key]
    elif key in V7:
        yield "1-" + key[3:], key[3:], 80, cycle*60, 120
    else:
        mode, ms = key.split("-")
        yield "1-" + key, mode, int(ms), cycle, 120


def rows(d):
    if not (d/"events.txt").exists():
        return []
    # A partial/corrupt event must not prevent progress, recovery or the next
    # trial. check_evidence also requires exactly one raw line per planned track.
    records = []
    for line in (d/"events.txt").read_bytes().splitlines(keepends=True):
        fields = line.split()
        if line.endswith(b"\n") and len(fields) == 12 and all(f.isdigit() and len(f) <= 20 for f in fields):
            records.append(list(map(int, fields)))
    return records


def check_evidence(key, data, builds):
    """Re-read the raw drain rows, timestamps and per-phase counters after a runner reports success."""
    import json
    s = read(data/"summary.json")
    plan = list(specs(key))
    ensure(s["case"] == V5.get(key, V7.get(key, key)) and s["result"] == "PASS", "集計が未完了または不合格")
    ensure(len(s["trials"]) == len(plan), "試行数が不一致")
    for r, (folder, mode, ms, ids, secs) in zip(s["trials"], plan):
        d = data/folder
        recorded = rows(d)
        ensure(len(recorded) == len(ids) == r["tracks"] and read(d/"result.json") == r, "曲数・結果記録が不一致")
        ensure(len((d/"events.txt").read_bytes().splitlines()) == len(ids), "不完全な行")
        ensure(r["result"] == "PASS" and r["buffer_ms"] == ms and r.get("mode", "streaming") == mode, "設定相違")
        version = "5" if key in V5 else "7"
        plugin = "5" if folder == "0-limit" else version
        if key == "control":
            ensure(r["source_sha256"] == sha(BASE/"direct.c") and
                   len((d/"writes.csv").read_text().splitlines()) == 6001, "対照出力の記録に不備")
        else:
            ensure(r["host_sha256"] == builds[version]["host"],"Hostの識別値が不一致")
        ensure(r["plugin_sha256"] == builds[plugin]["plugin"],"モジュールの識別値が不一致")
        t = secs * len(ids)
        ensure(t == r["expected_s"] and all(t <= r[n] <= t+30 for n in ("wall_s","monotonic_s")), "計測時間が範囲外")
        ensure(r["pcm_mismatches"] == r["shortages"] == r["unexpected_stops"] == 0, "照合、枯渇または停止異常")
        ensure(0 <= r["service_p999_ns"] <= r["service_max_ns"], "供給時間の記録が不正")
        if folder != "0-limit" and key != "control":
            ensure(r["peak_rss_kib"] >= max(r["initial_rss_kib"],r["final_rss_kib"]) > 0, "RSS記録が不正")
            if key in V5:
                ensure(r["cpu_percent"] >= 0 and r["placement"] == "default" and
                       r["worker"] == r["allowed"], "CPU計測値または配置が不正")
            else:
                ensure(all(r[x]["measurements"] == len(ids) and r[x]["cpu_percent"] >= 0
                           for x in ("prepare","play")), "区間別のCPU測定が不足")
        ensure("underrun " not in (d/"host.log").read_text(errors="replace"), "枯渇ログあり")
        samples = frames = changed = 0
        previous_rate = previous_end = 0
        pcm = {}
        for i, (row, k) in enumerate(zip(recorded, ids), 1):
            rate, bits = FORMATS[(k-1)%4]
            count = rate*secs
            ensure(row[:5] == [i, k, rate, bits, count] and row[8:] == [0,0,50*secs-1,ms],
                   f"{i}曲目の形式・フレーム数・枯渇・標本数のいずれかが不一致")
            ensure(row[5] >= previous_end and row[6]-row[5] >= secs*NS and 0 < row[7] <= (ms-20)*10**6,
                   "消費時刻または最小残量が不正")
            changed += int(i > 1 and rate != previous_rate)
            previous_rate, previous_end = rate, row[6]
            pcm[k] = rate * secs * (bits//4)
            frames += count
            samples += row[10]
        ensure(min(e[7] for e in recorded) == r["min_buffer_ns"] and samples == r["samples"] and frames == r["frames"]
               and (d/"times.bin").stat().st_size == samples*8, "記録欠落")
        ensure(r["rate_changes"] == changed and r["same_format_reopens"] == len(ids)-1-changed, "切替数が不一致")
        if t == 28800:
            ensure((len(ids), frames, samples, changed) == (240, 2736720000, 1439760, 239), "8時間の証跡が不足")
        if key == "switch":
            ensure((r["same_format_reopens"], changed) == (100, 50), "切替試験の件数が不一致")
        if folder == "0-limit":
            ensure((r["http"], r["preserved_bytes"], r["released_bytes"]) == (413,352800,0), "容量制御が不正")
        elif key not in V5 and key != "control":
            phases = [json.loads(l) for l in (d/"phases.jsonl").read_text().splitlines()]
            ensure(len(phases) == len(ids)*2, "準備・再生の計測が欠落")
            for phase in ("prepare","play"):
                for metric in ("worker_rchar","worker_syscr","read_bytes","cpu_ns","elapsed_ns"):
                    ensure(sum(x["counts"][metric] for x in phases if x["phase"] == phase)
                           == r[phase][metric], "区間別の集計値が不一致")
            expected = 0 if mode == "streaming" else (max(pcm.values()) if mode == "track" else sum(pcm.values()))
            ensure(expected == r["max_pcm_bytes"], "最大PCM保持量が不一致")
            for i, k in enumerate(ids):
                prep, play = phases[i*2:i*2+2]
                ensure((prep["phase"], play["phase"]) == ("prepare","play") and
                       prep["key"] == play["key"] == k and prep["seq"] == play["seq"] == i+1, "区間順が不一致")
                if mode == "track" or (mode == "album" and i == 0):
                    ensure(prep["counts"]["worker_rchar"] >= (pcm[k] if mode == "track" else sum(pcm.values())),
                           "先読みの記録が不足")
                wanted = (secs*50, pcm[k]) if mode == "streaming" else (0, 0)
                ensure((play["counts"]["worker_syscr"], play["counts"]["worker_rchar"]) == wanted,
                       "再生中のワーカー読取回数・バイト数が不一致")
            if key == "v6":
                m = read(d/"memory.json")
                ensure(sorted(m["cleared"]) == list(range(1, 9)) and
                       [v["track"] for v in m["observed"]] == ids, "入力を空にした後の検査が不足")
    return True
