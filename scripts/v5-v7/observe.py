"""Independent timer in the supervising process. No code runs in the playback loop."""
import csv
import subprocess
import time
import re
from program import rows
from support import NS, save

CYCLE = 20_000_000
EVENT = re.compile(r"underrun track=(\d+) frame=(\d+) stage=(\S+) late_ns=(\d+) service_ns=(\d+) compare_ns=(\d+) wait_ns=(\d+)")


def watch(p, dest, record, seconds, notify):
    start = time.monotonic_ns()
    boot = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - start
    deadline = start + (seconds + 600)*NS
    due = start + CYCLE
    last = start
    heartbeat = start
    print_at = start + 60*NS
    count = worst = skips = 0
    with open("/proc/stat") as stat, (dest/"timer.csv").open("x", encoding="ascii") as log:
        def tick():
            stat.seek(0)
            return int(stat.readline().split()[8])
        ticks = tick()
        log.write("previous_ns,due_ns,woke_ns,late_ns,steal_delta_ticks\n")
        while p.poll() is None:
            if record:
                time.sleep(max(0, (due-time.monotonic_ns())/NS))
            else:
                try:
                    p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            now = time.monotonic_ns()
            if now >= deadline:
                raise TimeoutError("試験が予定時間を10分以上超えました。")
            if record:
                value = tick()
                late = max(0, now-due)
                missed = late//CYCLE
                worst = max(worst, late)
                count += 1
                skips += missed
                if late >= 2_000_000 or now - heartbeat >= NS:
                    log.write(f"{last},{due},{now},{late},{value-ticks}\n")
                    if now - heartbeat >= NS or late >= 20_000_000:
                        log.flush()
                        heartbeat = now
                last, ticks = now, value
                due += (missed+1)*CYCLE
            if now >= print_at:
                notify((now-start)//NS)
                print_at += 60*NS
        elapsed = time.monotonic_ns()
        suspended = max(0, time.clock_gettime_ns(time.CLOCK_BOOTTIME) - elapsed - boot)
    details = dict(timer=record, samples=count, max_late_ns=worst, skipped=skips,
                   suspend_estimate_ns=suspended, elapsed_s=(elapsed-start)/NS)
    save(dest/"observation.json", details)
    return details


def incidents(case_dir):
    data = case_dir/"data"
    found = []
    for log in sorted(data.glob("*/host.log")):
        events = {r[0]: r for r in rows(log.parent)}
        added = {}
        for match in EVENT.finditer(log.read_text(errors="replace")):
            seq, frame, stage, late, service, compare, wait = match.groups()
            seq, frame, late, service, compare, wait = map(int,(seq,frame,late,service,compare,wait))
            item = dict(trial=log.parent.name, track=seq, frame=frame, stage=stage, late_ns=late,
                        service_ns=service, compare_ns=compare, wait_ns=wait)
            if seq in events:
                r = events[seq]
                exhausted = r[5] + frame*NS//r[2] + added.get(seq, 0)
                accepted = exhausted + late
                ready = accepted - wait
                entry = ready - compare
                room = exhausted - (r[11]-20)*1_000_000
                prior = entry - service
                added[seq] = added.get(seq,0) + late
                begin = {"device-wait": max(ready, room), "compare":entry,
                         "before-transfer":prior}.get(stage,prior)
                end = {"device-wait":accepted, "compare":ready, "before-transfer":entry}.get(stage,accepted)
                item.update(start_ns=begin, stop_ns=end, buffer_ms=r[11], position_s=frame/r[2],
                            planned_wait_ns=max(0,room-ready), remaining_after_check_ns=exhausted-ready)
                if stage == "device-wait" and ready < room:
                    item["admission_overdue_ns"] = accepted - room
            found.append(item)
    path = case_dir/"timer.csv"
    if found and path.is_file():
        with path.open() as f:
            for point in csv.DictReader(f):
                try:
                    due, woke, late, ticks = [int(point[k]) for k in
                        ("due_ns", "woke_ns", "late_ns", "steal_delta_ticks")]
                except (ValueError,TypeError):
                    continue
                if late < 2_000_000:
                    continue
                for r in found:
                    if "start_ns" not in r:
                        continue
                    overlap = min(r["stop_ns"],woke) - max(r["start_ns"],due)
                    if overlap > r.get("overlap_ns",0):
                        r.update(overlap_ns=overlap, timer_late_ns=late, steal_delta_ticks=ticks)
    return found
