"""Offline checks for the cold native activity flow. No PDK or EDA license needed."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eda_runner/scripts"))
import run_ppa
from audit_eda import dc_resources
from host_capacity import schedule


class NativeFlowTests(unittest.TestCase):
    def test_resource_bounds_and_throttling(self):
        host = dict(cpus=64, affinity=24, load_1m=31, busy_cores=40.1,
                    available_gib=18, disk_free_gib=100)
        plan = schedule(host, jobs=12, dc_cores=40, power_cores=10, job_gib=4)
        self.assertEqual((plan["dc_cores"], plan["jobs"], plan["power_cores"]), (23, 4, 5))
        host.update(load_1m=68)
        plan = schedule(host, jobs=12, dc_cores=8, power_cores=3)
        self.assertTrue(plan["saturated"])
        self.assertEqual((plan["dc_cores"], plan["jobs"], plan["power_cores"]), (1, 1, 1))
        for kwargs in ({"job_gib": 20}, {"min_free_gib": 101}):
            with self.assertRaises(ValueError):
                schedule(host, jobs=2, dc_cores=2, power_cores=1, **kwargs)
        resources = dc_resources("Warning: You requested 3 cores. However, load on host node is 69.81. "
                                  "Tool will ignore the request and use 1 cores. (UIO-231)\n")
        self.assertEqual((resources["requested_cores"], resources["reduced_to_cores"]), (3, 1))
        self.assertIsNone(resources["optimization_max_cores"])
        resources = dc_resources("DC_REQUESTED_CORES 12\nInformation: Running optimization using a maximum "
                                  "of 12 cores. (OPT-1500)\n")
        self.assertEqual(resources["optimization_max_cores"], 12)
        self.assertIsNone(resources["reduced_to_cores"])

    def test_shared_filelist_and_unique_workloads(self):
        project = ROOT / "examples/tiny_alu_pipe"
        cfg = json.loads((project / "ppa.json").read_text())
        run_ppa.validate(cfg)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_ppa.filelists(project, root, cfg)
            common = (root / "rtl.f").read_text()
            self.assertTrue(all(Path(p).is_absolute() for p in common.splitlines()))
            self.assertEqual((root / "dc.f").read_text(), "+define+SYNTHESIS\n" + common)
            self.assertNotIn("tb_alu", common)
        cfg["cases"] *= 2
        with self.assertRaises(ValueError):
            run_ppa.validate(cfg)

    def test_invalid_capture_stops_before_power(self):
        cfg = json.loads((ROOT / "examples/tiny_alu_pipe/ppa.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            (wd / "activity.saif").write_text(
                '(SAIFILE (DIRECTION "backward")(TIMESCALE 1 ps)(DURATION 60000)'
                '(INSTANCE tb_alu (INSTANCE dut (NET (clk_i (T0 30000)(T1 30000)(TX 0)(TC 11))))))')
            with patch.object(run_ppa, "simulate", return_value=(wd, {})), patch.object(run_ppa, "run") as run:
                with self.assertRaisesRegex(ValueError, "TC=11"):
                    run_ppa.measure(wd, cfg["cases"][0], cfg, wd / "design.ddc", {})
                run.assert_not_called()

    def test_online_sram_counts_and_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "sim.log"
            good = "SRAMOBS bank0 40000 10000 10000 2 1 5 1 0\n"
            log.write_text(good)
            memory = run_ppa.memory_activity(log, ["bank0"], 60)
            self.assertEqual(memory["bank0"]["reads"], 2)
            for bad in ("", good + good, good.replace("40000", "41000"), good.replace("2 1 5", "8 1 5"),
                        good.replace("1 0\n", "1 1\n")):
                log.write_text(bad)
                with self.assertRaises(ValueError):
                    run_ppa.memory_activity(log, ["bank0"], 60)


if __name__ == "__main__":
    unittest.main()
