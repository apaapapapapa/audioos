"""Inspect one USB audio controller. Only hold/restore can change an IRQ.

Keep this standalone: the privileged entry point runs with python3 -I, uses
only the standard library and never launches the Host or a caller command.
"""

import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import signal
import sys
import tempfile
import time

PROC = Path("/proc")
SYS = Path("/sys")
STATE = Path("/run/audioos-p1-irq.json")
PCI = r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def read(path):
    return path.read_text().strip()


def cpus(value):
    result = set()
    for part in value.split(","):
        require(re.fullmatch(r"[0-9]+(?:-[0-9]+)?", part), "invalid CPU list")
        first, _, last = part.partition("-")
        a, b = int(first), int(last or first)
        require(a <= b < 2**20, "invalid CPU range")
        result.update(range(a, b + 1))
    return result


def controller(card):
    device = (SYS / f"class/sound/card{card}/device").resolve(strict=True)
    for ancestor in device.parents:
        if re.fullmatch(PCI, ancestor.name):
            require((ancestor / "driver").resolve(strict=True).name == "xhci_hcd", "sound card is not on PCI xHCI")
            require(any(re.fullmatch(r"usb[0-9]+", p.name) for p in device.parents), "not a USB sound card")
            return ancestor
    raise RuntimeError("no PCI USB controller found")


def identity(bdf, irq):
    require(re.fullmatch(PCI, bdf) and type(irq) is int and irq > 0, "invalid PCI or IRQ")
    pci = SYS / "bus/pci/devices" / bdf
    require((pci / "driver").resolve(strict=True).name == "xhci_hcd", "not xHCI")
    vector = pci / "msi_irqs" / str(irq)
    require(vector.is_file(), "IRQ is not an MSI vector of this controller")
    action = read(SYS / f"kernel/irq/{irq}/actions")
    require(re.fullmatch(r"xhci_hcd(?::usb[0-9]+)?", action), "shared or unknown IRQ action")
    return dict(
        boot=read(PROC / "sys/kernel/random/boot_id"),
        bdf=bdf,
        irq=irq,
        vector_inode=vector.stat().st_ino,
        action=action,
    )


def masks(irq):
    base = PROC / "irq" / str(irq)
    requested = read(base / "smp_affinity_list")
    effective = read(base / "effective_affinity_list")
    require(cpus(effective) <= cpus(requested), "effective CPUs outside requested mask")
    return requested, effective


def counts(irq):
    rows = (PROC / "interrupts").read_text().splitlines()
    require(rows and rows[0].split(), "no IRQ counters")
    names = rows[0].split()
    require(all(re.fullmatch(r"CPU[0-9]+", name) for name in names), "invalid CPU header")
    for row in rows[1:]:
        key, _, body = row.partition(":")
        if key.strip() == str(irq):
            data = body.split()[: len(names)]
            require(len(data) == len(names), "short IRQ row")
            return dict(zip(names, map(int, data)))
    raise RuntimeError("IRQ not in /proc/interrupts")


def inspect():
    cards = []
    for node in sorted((SYS / "class/sound").glob("card[0-9]*")):
        try:
            card = int(node.name[4:])
            pci = controller(card)
            vectors = []
            for path in sorted((pci / "msi_irqs").glob("[0-9]*")):
                number = int(path.name)
                try:
                    req, eff = masks(number)
                    vectors.append(dict(irq=number, requested=req, effective=eff, counts=counts(number)))
                except (OSError, ValueError, RuntimeError) as exc:
                    vectors.append(dict(irq=number, unavailable=str(exc)))
            cards.append(dict(card=card, id=read(node / "id"), controller=pci.name, vectors=vectors))
        except (OSError, ValueError, RuntimeError):
            continue
    return dict(
        allowed=sorted(os.sched_getaffinity(0)),
        pci_usb_audio=cards,
        kernel=platform.release(),
        pending_restore=STATE.exists(),
    )


def balance_running():
    for path in PROC.glob("[0-9]*/comm"):
        try:
            if read(path) == "irqbalance":
                return True
        except FileNotFoundError:
            continue
    return False


def plan(card, irq, worker, target):
    require("microsoft" not in platform.release().lower(), "IRQ changes require native Linux")
    pci = controller(card)
    current = identity(pci.name, irq)
    requested, effective = masks(irq)
    topology = SYS / "devices/system/cpu"
    online = cpus(read(topology / "online"))
    require({target, worker} <= online & os.sched_getaffinity(0), "offline or disallowed CPU")
    siblings = cpus(read(topology / f"cpu{worker}/topology/thread_siblings_list"))
    require(worker in siblings and target not in siblings, "choose another physical core")
    require(cpus(effective) != {target}, "IRQ already routed to that CPU")
    return dict(
        device=current,
        card=card,
        worker_cpu=worker,
        target=target,
        irqbalance=balance_running(),
        requested=requested,
        effective=effective,
        counts=counts(irq),
    )


def check_device(record):
    dev = record["device"]
    require(identity(dev["bdf"], dev["irq"]) == dev, "IRQ identity changed; refusing to write")
    return dev["irq"]


def write_mask(irq, value):
    cpus(value)
    (PROC / f"irq/{irq}/smp_affinity_list").write_text(value + "\n")


def verify(irq, requested, effective=None):
    # A controller can finish migration after the write returns.
    for _ in range(50):
        try:
            req, eff = masks(irq)
            if cpus(req) == cpus(requested) and (effective is None or cpus(eff) == cpus(effective)):
                return eff
        except RuntimeError:
            pass
        time.sleep(0.02)
    raise RuntimeError("IRQ affinity readback failed")


def restore():
    record = json.loads(STATE.read_text())
    irq = check_device(record)
    old = record["requested"]
    # A failed application may have changed the requested mask without moving
    # the effective IRQ. Read the requested mask independently for rollback.
    now = read(PROC / f"irq/{irq}/smp_affinity_list")
    if cpus(now) != cpus(old):
        require(cpus(now) == {record["target"]}, "external affinity change; recovery file kept")
        write_mask(irq, old)
    effective = verify(irq, old)
    STATE.unlink()
    return dict(restored=old, effective=effective, previous_effective=record["effective"])


def emit(**fields):
    print(json.dumps(fields, sort_keys=True), flush=True)


def measure(record, seconds, stop, apply):
    irq = check_device(record)
    target = str(record["target"])
    requested, effective = (target, target) if apply else (record["requested"], record["effective"])
    require(not stop(), "stopped before measurement")
    require(masks(irq) == (requested, effective), "unexpected initial affinity")
    start = counts(irq)
    begin = time.monotonic()
    emit(measuring=seconds, irq=irq, requested=requested, effective=effective)
    while not stop():
        time.sleep(min(1, max(0, seconds - (time.monotonic() - begin))))
        check_device(record)
        require(controller(record["card"]).name == record["device"]["bdf"], "card changed")
        require(masks(irq) == (requested, effective), "affinity changed during observation")
        if time.monotonic() - begin >= seconds:
            break
    end = counts(irq)
    require(
        end.keys() == start.keys() and all(end[k] >= v for k, v in start.items()),
        "CPU list changed or IRQ counter regressed",
    )
    diff = {k: end[k] - v for k, v in start.items()}
    routed = cpus(effective)
    outside = sum(n for cpu, n in diff.items() if int(cpu[3:]) not in routed)
    emit(
        elapsed_s=time.monotonic() - begin,
        interrupted=stop(),
        irq_delta=diff,
        active=sum(diff.values()) > 0,
        outside_effective=outside,
    )
    if stop():
        raise InterruptedError("measurement interrupted")
    require(not outside, "IRQ deliveries outside the effective CPU set")


def hold(record, seconds, stop):
    # Exclusive, durable journal before the first kernel write. Never accept
    # user-selected backup paths or execute commands with elevated privileges.
    require(not record["irqbalance"], "irqbalance is active; no changes made")
    # Publish only a complete journal, without replacing another session.
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE.parent) as journal:
        json.dump(record, journal)
        journal.flush()
        os.fsync(journal.fileno())
        os.link(journal.name, STATE)
    attempted = False
    try:
        require(not balance_running(), "irqbalance is active")
        require(controller(record["card"]).name == record["device"]["bdf"], "card changed")
        irq = check_device(record)
        require(masks(irq) == (record["requested"], record["effective"]), "affinity changed")
        require(not stop(), "stopped before IRQ change")
        target = str(record["target"])
        attempted = True
        write_mask(irq, target)
        verify(irq, target, target)
        measure(record, seconds, stop, True)
    finally:
        if attempted:
            emit(**restore())
        else:
            STATE.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=("show", "plan", "observe", "hold", "restore"), default="show")
    for option in ("card", "irq", "worker-cpu", "irq-cpu"):
        parser.add_argument("--" + option, type=int)
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    if args.action == "show":
        emit(**inspect())
        return
    interrupted = False

    def interrupt(*_):
        nonlocal interrupted
        interrupted = True

    def stopped():
        return interrupted

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    if args.action in ("hold", "restore"):
        require(os.geteuid() == 0, "only hold and restore need root")
        lock = os.open(STATE.with_suffix(".lock"), os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "restore":
            emit(**restore())
            return
        require(not STATE.exists(), f"restore pending: {STATE}")
    values = args.card, args.irq, args.worker_cpu, args.irq_cpu
    if None in values or min(values) < 0 or not 1 <= args.seconds <= 3600:
        parser.error("supply --card --irq --worker-cpu --irq-cpu and 1..3600 seconds")
    record = plan(*values)
    emit(plan={k: v for k, v in record.items() if k != "device"}, controller=record["device"]["bdf"], irq=args.irq)
    if args.action == "hold":
        hold(record, args.seconds, stopped)
    elif args.action == "observe":
        measure(record, args.seconds, stopped, False)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        if STATE.exists():
            print(f"Recovery pending: {STATE}. Check the controller and run restore.", file=sys.stderr)
        sys.exit(str(exc))
