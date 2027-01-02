"""No root, hardware or write to real procfs required."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bench import differences, trials
import irq
import placement


class PlacementTests(unittest.TestCase):
    def test_reverse_and_missing(self):
        arms = trials("affinity", False, True)
        self.assertEqual(arms, ["affinity", "album", "album", "affinity", "affinity", "album"])
        pairs = []
        for arm in arms:
            fixed = arm == "affinity"
            pairs.append(
                dict(
                    arm=arm,
                    worker=[4] if fixed else [0, 4],
                    allowed=[0, 4],
                    pin=4 if fixed else None,
                    placement=dict(migrations=0 if fixed else 3),
                    host_sha256="h",
                    plugin_sha256="p",
                    wav_sha256=["w"],
                    max_pcm_bytes=4,
                    keys=[1],
                    seconds=1,
                    frames=1,
                    windows=[],
                    service_p999_ns=1,
                    service_max_ns=1,
                    min_buffer_ns=1,
                    peak_rss_kib=1,
                    prepare=dict(cpu_ns=1),
                    play=dict(cpu_ns=1),
                )
            )
        result = differences("affinity", pairs)
        self.assertEqual([p["worker_migrations"] for p in result["pairs"]], [-3] * 3)
        del pairs[-1]["placement"]["migrations"]
        self.assertNotIn("worker_migrations", differences("affinity", pairs)["median"])
        pairs[0]["worker"] = [0, 4]
        with self.assertRaisesRegex(RuntimeError, "invalid affinity"):
            differences("affinity", pairs)

    def test_sparse_cpu_and_missing_irqs(self):
        raw = " CPU0 CPU3\n 40: 7 10 MSI xhci_hcd\n LOC: 80 90 local\n"
        start = placement.interrupts(raw)
        end = placement.interrupts(raw.replace("7 10", "7 12"))
        self.assertEqual(placement.cpu_delta(start, end), {"0": 0, "3": 2})
        with self.assertRaises(ValueError):
            placement.cpu_delta(end, start)
        with self.assertRaises(ValueError):
            placement.cpu_delta(start, placement.interrupts(raw.replace("MSI", "GIC")))
        soft = placement.interrupts("CPU0 CPU3\nNET_RX: 4 5\nTIMER: 0 0", True)
        sample = dict(ns=1, worker={}, interrupts="denied", softirqs=soft)
        result = placement.delta(sample, sample)
        self.assertIn("interrupts", result["unavailable"])
        self.assertNotIn("interrupts", result)
        self.assertEqual(result["softirqs"], {"0": 0, "3": 0})


class IrqTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for key, val in [("SYS", root / "sys"), ("PROC", root / "proc"), ("STATE", root / "state")]:
            swap = patch.object(irq, key, val)
            swap.start()
            self.addCleanup(swap.stop)
        for mock in [
            patch.object(irq, "emit"),
            patch.object(irq.platform, "release", return_value="linux"),
            patch.object(os, "sched_getaffinity", return_value={0, 1, 2, 3}),
        ]:
            mock.start()
            self.addCleanup(mock.stop)
        self.pci = irq.SYS / "bus/pci/devices/0000:03:00.0"
        self.req = irq.PROC / "irq/42/smp_affinity_list"
        self.eff = self.req.with_name("effective_affinity_list")
        self.actions = irq.SYS / "kernel/irq/42/actions"
        self.vector = self.pci / "msi_irqs/42"
        for path, value in [
            (self.vector, "msix"),
            (self.actions, "xhci_hcd"),
            (self.req, "0-3"),
            (self.eff, "2"),
            (irq.PROC / "sys/kernel/random/boot_id", "a"),
            (irq.SYS / "devices/system/cpu/online", "0-3"),
            (irq.SYS / "devices/system/cpu/cpu2/topology/thread_siblings_list", "2-3"),
            (irq.PROC / "interrupts", "CPU0 CPU1 CPU2 CPU3\n42: 0 0 22 0 MSI xhci_hcd"),
        ]:
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(value)
        (self.pci / "xhci_hcd").mkdir()
        (self.pci / "driver").symlink_to(self.pci / "xhci_hcd")
        device = self.pci / "usb1/1-7/1-7:1.0"
        device.mkdir(parents=True)
        card = irq.SYS / "class/sound/card3"
        card.mkdir(parents=True)
        (card / "id").write_text("USB")
        (card / "device").symlink_to(device)
        self.record = irq.plan(3, 42, 2, 1)

    def emulate(self, number, mask):
        self.assertEqual(number, 42)
        self.assertTrue(irq.STATE.exists())
        self.req.write_text(mask)
        self.eff.write_text("2" if mask == "0-3" else mask)

    def test_discovery_and_observe_are_read_only(self):
        self.assertEqual(irq.inspect()["pci_usb_audio"][0]["vectors"][0]["irq"], 42)
        with patch.object(irq, "write_mask") as write:
            irq.measure(self.record, 0, lambda: False, False)
            write.assert_not_called()
        self.assertFalse(irq.STATE.exists())

    def test_apply_then_restore_including_interruption(self):
        for interrupt in (False, True):
            with patch.object(irq, "write_mask", side_effect=self.emulate) as write:
                if interrupt:
                    stop = iter([False, False, True, True, True])
                    with self.assertRaises(InterruptedError):
                        irq.hold(self.record, 60, lambda stop=stop: next(stop))
                else:
                    irq.hold(self.record, 0, lambda: False)
                self.assertEqual([c.args[1] for c in write.call_args_list], ["1", "0-3"])
            self.assertFalse(irq.STATE.exists())
            self.assertEqual(irq.masks(42), ("0-3", "2"))

    def test_only_count_deliveries_on_effective_cpu(self):
        counts = [{"CPU1": 3, "CPU2": 2}, {"CPU1": 5, "CPU2": 3}]
        with (
            patch.object(irq, "write_mask", side_effect=self.emulate),
            patch.object(irq, "counts", side_effect=counts),
            self.assertRaisesRegex(RuntimeError, "outside the effective"),
        ):
            irq.hold(self.record, 0, lambda: False)
        self.assertEqual(irq.masks(42), ("0-3", "2"))

    def test_changed_before_first_write(self):
        self.req.write_text("1")
        self.eff.write_text("1")
        with patch.object(irq, "write_mask") as write, self.assertRaisesRegex(RuntimeError, "changed"):
            irq.hold(self.record, 0, lambda: False)
        write.assert_not_called()
        self.assertFalse(irq.STATE.exists())

    def test_recovery_after_kill(self):
        irq.STATE.write_text(json.dumps(self.record))
        self.emulate(42, "1")
        with patch.object(irq, "write_mask", side_effect=self.emulate):
            self.assertEqual(irq.restore()["restored"], "0-3")
        self.assertEqual(irq.masks(42), ("0-3", "2"))
        self.assertFalse(irq.STATE.exists())

    def test_failed_readback_rolls_back(self):
        with patch.object(irq.time, "sleep"), self.assertRaisesRegex(RuntimeError, "readback"):
            irq.hold(self.record, 0, lambda: False)
        self.assertEqual(irq.masks(42), ("0-3", "2"))
        self.assertFalse(irq.STATE.exists())

    def test_stale_journal_and_external_changes(self):
        irq.STATE.write_text(json.dumps(self.record))
        with self.assertRaises(FileExistsError):
            irq.hold(self.record, 0, lambda: False)
        self.req.write_text("0")
        with self.assertRaisesRegex(RuntimeError, "external"):
            irq.restore()
        self.assertTrue(irq.STATE.exists())
        self.req.write_text("1")
        (irq.PROC / "sys/kernel/random/boot_id").write_text("b")
        with self.assertRaisesRegex(RuntimeError, "identity"):
            irq.restore()
        self.assertEqual(self.req.read_text(), "1")

    def test_smt_unrelated_irq_and_balance(self):
        for args in [(3, 42, 2, 3), (3, 42, 2, 2), (3, 43, 2, 0), (3, 42, 2, 9)]:
            with self.assertRaises(RuntimeError):
                irq.plan(*args)
        with (
            patch.object(irq, "balance_running", return_value=True),
            self.assertRaisesRegex(RuntimeError, "irqbalance"),
        ):
            irq.hold(irq.plan(3, 42, 2, 1), 0, lambda: False)
        self.actions.write_text("xhci_hcd,other")
        with self.assertRaises(RuntimeError):
            irq.plan(3, 42, 2, 0)
        self.assertEqual(self.req.read_text(), "0-3")


if __name__ == "__main__":
    unittest.main()
