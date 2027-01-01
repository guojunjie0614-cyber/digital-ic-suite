#!/usr/bin/env python3
"""Offline replay tests for eda_runner/scripts/audit_eda.py (DC, VCS, SAIF, Formality LEC)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT = ROOT / "eda_runner" / "scripts" / "audit_eda.py"


def run_audit(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(AUDIT), *args, "--json"],
        text=True,
        capture_output=True,
    )
    return proc.returncode, json.loads(proc.stdout)


class AuditEdaReplayTests(unittest.TestCase):
    def test_dc_unquoted_timing_and_echoed_tcl_are_not_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "pre.log"
            args = ("dc", "--log", str(log), "--preflight-only")
            log.write_text('  puts stderr "ERROR: unresolved references during link"\n'
                           'Information: Checking unconstrained_endpoints...\nDC PREFLIGHT COMPLETE\n')
            self.assertEqual(run_audit(*args)[0], 0)
            log.write_text(log.read_text() + "Warning: Unable to resolve reference 'ram'. (LINK-5)\n")
            self.assertEqual(run_audit(*args)[0], 1)

    def test_vcs_case_needs_its_own_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "sim.log"
            args = ("vcs", "--log", str(log), "--case", "ecg train")
            for text in ("PASS gscd W8A8\nSTART ecg train\n",
                         "Running ecg train\nPASS gscd W8A8\n",
                         "PASS ecg training\n",
                         "Warning-[VICSE] initreg configuration ignored\nPASS ecg train\n"):
                with self.subTest(text=text):
                    log.write_text(text)
                    self.assertEqual(run_audit(*args)[0], 1)
            log.write_text("PASS gscd W8A8\nPASS full_top trace=ecg train mismatches=0\n")
            self.assertEqual(run_audit(*args)[0], 0)

    def test_pin_coverage_cannot_come_from_nets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rpt = Path(tmp) / "saif.rpt"
            args = ("saif", "--report", str(rpt), "--min-pin-pct", "99")
            for rows in ("Nets 100/100 (100%)\nPins 10/100 (10%)",
                         "Pins 10/100 (10%)\nNets 100/100 (100%)",
                         "Net coverage: 100%\nPin coverage: 10%",
                         "Annotated 100 out of 100 nets (100%)\nAnnotated 10 out of 100 pins (10%)"):
                with self.subTest(rows=rows):
                    rpt.write_text("Ports 5/5 (100%)\n" + rows + "\n")
                    rc, data = run_audit(*args)
                    self.assertEqual(rc, 1)
                    self.assertEqual(data["metrics"]["pin_pct"], 10)
                    self.assertEqual(data["metrics"]["net_pct"], 100)
            rpt.write_text("Ports 5/5 (100%)\nNets 100/100 (100%)\n")
            self.assertEqual(run_audit(*args)[1]["status"], "not_run")

    def test_dc_saif_table_uses_direct_counts_and_top_power(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rpt = Path(tmp) / "saif.rpt"
            power = Path(tmp) / "power.rpt"
            rpt.write_text("Nets 100(100.00%) 0(0.00%) 0(0.00%) 100\n"
                           "Ports 5(100.00%) 0(0.00%) 0(0.00%) 5\n"
                           "Pins 99999(100.00%) 0(0.00%) 1(0.00%) 100000\n")
            power.write_text("Dynamic Power Units = 1uW\nLeakage Power Units = 1nW\n"
                             "Hierarchy  Power Power Power Power %\n-------\n"
                             "chip 100 890 1e4 1000 100.0\n  child (sub) 1 1 0 2 0.2\n")
            args = ("saif", "--report", str(rpt), "--power-report", str(power),
                    "--min-port-pct", "100", "--min-net-pct", "100")
            self.assertEqual(run_audit(*args, "--min-pin-pct", "100")[0], 1)
            rc, data = run_audit(*args, "--min-pin-pct", "99")
            self.assertEqual(rc, 0, data)
            self.assertAlmostEqual(data["metrics"]["pin_pct"], 99.999)
            self.assertAlmostEqual(data["metrics"]["power_mw"], 1)

    def test_dc_timing_requires_evidence_and_counts_real_violations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "dc.log"
            args = ("dc", "--reports-dir", tmp, "--log", str(log))
            log.write_text("dc_shell> check_timing -include {no_clock}\n"
                           "DC PREFLIGHT COMPLETE: top (audit check_timing_pre.rpt)\n")
            self.assertEqual(run_audit(*args, "--preflight-only")[1]["status"], "not_run")
            pre = root / "check_timing_pre.rpt"
            pre.write_text("check_timing -include {unconstrained_endpoints}\n")
            self.assertEqual(run_audit(*args, "--preflight-only")[0], 2)
            pre.write_text("Warning: There are 3 endpoints which are not constrained.\n")
            rc, result = run_audit(*args, "--preflight-only")
            self.assertEqual(rc, 1)
            self.assertEqual(result["metrics"]["check_timing"]["unconstrained"], 3)
            self.assertEqual(run_audit(*args, "--preflight-only", "--allow-unconstrained")[0], 0)

            (root / "check_timing_post.rpt").write_text("Information: Checking 'loops'.\n")
            (root / "constraints.rpt").write_text("No violations found.\n")
            latches = root / "latches.rpt"
            latches.write_text("****\nReport : latches\nDesign: top\n----\nWarning: No objects matched '*'.\n")
            qor = root / "qor.rpt"
            for wns in ("-0.12", "0.12"):
                qor.write_text(f"Design WNS: {wns}\n")
                rc, result = run_audit(*args)
                self.assertEqual(rc, 1)
                self.assertEqual(result["metrics"]["wns"], -0.12)
                self.assertEqual(result["metrics"]["latches"], 0)
            qor.write_text("Number of Violating Paths: 2\nNo. of Violating Paths: 1\n"
                           "Design WNS: 0.00 TNS: 0.00 No. of Violating Paths: 3\n")
            rc, result = run_audit(*args)
            self.assertEqual(rc, 1)
            self.assertEqual(result["metrics"]["violating_paths"], 3)
            qor.write_text("Critical Path Slack: 0.01\nNo. of Violating Paths: 1\n")
            self.assertEqual(run_audit(*args)[0], 1)
            qor.write_text("Design WNS: 0.00 TNS: 0.00 Number of Violating Paths: 0\n"
                           "Design (Hold) WNS: 0.16 TNS: 1.2 Number of Violating Paths: 8\n")
            rc, result = run_audit(*args)
            self.assertEqual(rc, 1)
            self.assertEqual(result["metrics"]["violating_paths"], 0)
            self.assertEqual(result["metrics"]["hold_violating_paths"], 8)
            self.assertTrue(any("hold timing" in x for x in result["failures"]))
            qor.write_text("Critical Path Slack: 0.01\n")
            self.assertEqual(run_audit(*args)[0], 0)
            latches.write_text("Latch Name\n---\ntop/latch_q\n")
            self.assertEqual(run_audit(*args)[1]["metrics"]["latches"], 1)
            latches.unlink()
            log.write_text("all_registers -level_sensitive\n")
            self.assertEqual(run_audit(*args)[0], 2)
            log.write_text("Number of level-sensitive: 2\n")
            rc, result = run_audit(*args)
            self.assertEqual(rc, 1)
            self.assertEqual(result["metrics"]["latches"], 2)
            self.assertEqual(run_audit(*args, "--allow-latches", "2")[0], 0)

    def test_dc_constraint_sections_rounded_violations_and_pipe_icg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "check_timing_post.rpt").write_text("Information: Checking no_clock.\n")
            (root / "latches.rpt").write_text("")
            (root / "qor.rpt").write_text("Cell Area: 250316.253591\nCritical Path Slack: 0.25\n")
            (root / "clock_gating.rpt").write_text(
                "| Number of Clock gating elements | 743 |\n| Number of Gated registers | 19763 (99.53%) |\n")
            con = root / "constraints.rpt"
            con.write_text("min_delay/hold ('clk' group)\nq -0.12 (VIOLATED)\n"
                           "d 0.00 (VIOLATED: increase significant digits)\n"
                           "max_leakage_power\nchip -100 (VIOLATED)\nmax_delay/setup\nq -0.01 (VIOLATED)\n"
                           "max_fanout\nnet 12 (VIOLATED)\nmax_area\nchip 1 (VIOLATED)\n")
            args = ("dc", "--reports-dir", tmp, "--expect-icg")
            rc, data = run_audit(*args, "--allow-drv")
            self.assertEqual(rc, 1, data)
            metrics = data["metrics"]
            self.assertEqual(metrics["constraint_violations"],
                             dict(drv=1, setup=1, hold=2, power=1, other=1))
            self.assertEqual(metrics["drv_violations"], 1)
            self.assertEqual(metrics["icg_elements"], 743)
            self.assertEqual(metrics["icg_gated_registers"], 19763)
            self.assertEqual(metrics["icg_gated_pct"], 99.53)
            self.assertEqual(metrics["total_cell_area"], 250316.253591)
            con.write_text("max_transition\nn1 -2 (VIOLATED)\nmax_capacitance\nn2 -1 (VIOLATED)\n")
            self.assertEqual(run_audit(*args)[1]["metrics"]["drv_violations"], 2)
            self.assertEqual(run_audit(*args, "--allow-drv")[0], 0)
            con.write_text("Report : constraint\n")
            self.assertEqual(run_audit(*args)[0], 2)
            con.write_text("This design has no violated constraints.\n")
            self.assertEqual(run_audit(*args)[0], 0)
            log = root / "dc.log"
            args += ("--log", str(log))
            con.write_text("max_leakage_power\nchip 0.00 179.39 -179.39 (VIOLATED)\n")
            marker = "Beginning Leakage Power Optimization  (max_leakage_power 0)\n"
            log.write_text(marker)
            self.assertEqual(run_audit(*args)[0], 1)
            log.write_text("DC_BUILTIN_CONSTRAINTS no_power_budget\n" + marker)
            rc, result = run_audit(*args)
            self.assertEqual(rc, 0, result)
            self.assertEqual(result["metrics"]["constraint_violations"]["leakage_objective"], 1)
            self.assertIn("minimization", result["warnings"][0])
            con.write_text("max_leakage_power\nchip 100.00 179.39 -79.39 (VIOLATED)\n")
            self.assertEqual(run_audit(*args)[0], 1)

    def test_vcs_pass_does_not_mask_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "sim.log"
            for line in ("FAIL: mismatch", "Error: X", "UVM_ERROR", "UVM_ERROR @ 30: mismatch",
                         "UVM_ERROR : 1", "deadlock detected", "10 deadlock"):
                with self.subTest(line=line):
                    log.write_text(f"PASS: done\n{line}\n")
                    self.assertEqual(run_audit("vcs", "--log", str(log))[0], 1)
            log.write_text("0 deadlock\nUVM_ERROR : 0\nPASS: done\n")
            self.assertEqual(run_audit("vcs", "--log", str(log))[0], 0)

    def test_dc_fails_on_pwr_191_checks_macros_and_enforces_stage_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rpts = root / "reports"
            rpts.mkdir()
            (rpts / "qor.rpt").write_text(
                "Critical Path Slack: 0.42\n"
                "Total cell area: 95351.00\n"
                "Macro/Black Box area: 39461.00\n"
                "Design  WNS: 0.00  TNS: 0.00  Number of Violating Paths: 0\n"
            )
            (rpts / "clock_gating.rpt").write_text(
                "Number of Clock gating elements : 895\n"
                "Number of Gated registers       : 4200\n"
                "Percent of Gated registers      : 99.10%\n"
            )
            ref_table = (
                "Reference                Library       Unit Area   Count   Total Area  Attributes\n"
                "--------------------------------------------------------------------------------\n"
                "SRAM_1RW_256X32          sram_lib       6576.80        6    39460.80   h, n\n"
            )
            (rpts / "references.rpt").write_text(ref_table)
            (rpts / "references_pre.rpt").write_text(ref_table)
            (rpts / "constraints.rpt").write_text("No violations found.\n")
            (rpts / "latches.rpt").write_text("")
            (rpts / "check_timing_pre.rpt").write_text("Information: Checking 'no_clock'.\n")
            (rpts / "check_timing_post.rpt").write_text("Information: Checking 'no_clock'.\n")

            # Fake green light replay: high ICG % in report, yet PWR-191 in DC stdout log.
            bad_log = root / "dc_pwr191.log"
            bad_log.write_text(
                "Warning: Clock gating style ignored for design top. (PWR-191)\n"
                "Optimization Complete\n"
            )
            rc, data = run_audit(
                "dc", "--log", str(bad_log), "--reports-dir", str(rpts),
                "--expect-icg", "--expect-macro", "SRAM_1RW*=6",
            )
            self.assertEqual(rc, 1)
            self.assertEqual(data["status"], "fail")
            self.assertTrue(any("PWR-191" in f for f in data["failures"]))

            # Missing expected macro count fails.
            clean_log = root / "dc_clean.log"
            clean_log.write_text("Link succeeded.\nOptimization Complete\n")
            rc_mac, data_mac = run_audit(
                "dc", "--log", str(clean_log), "--reports-dir", str(rpts),
                "--expect-macro", "SRAM_1RW*=8",
            )
            self.assertEqual(rc_mac, 1)
            self.assertTrue(any("macro link check failed" in f for f in data_mac["failures"]))

            # Clean preflight and clean full compile pass.
            rc_pre, data_pre = run_audit(
                "dc", "--log", str(clean_log), "--reports-dir", str(rpts),
                "--preflight-only", "--expect-macro", "SRAM_1RW*=6",
            )
            self.assertEqual(rc_pre, 0, data_pre)
            rc_ok, data_ok = run_audit(
                "dc", "--log", str(clean_log), "--reports-dir", str(rpts),
                "--expect-icg", "--expect-macro", "SRAM_1RW*=6",
            )
            self.assertEqual(rc_ok, 0, data_ok)
            self.assertEqual(data_ok["status"], "pass")

            # Preflight with non-zero --exit-code MUST FAIL (never early-return PASS).
            rc_pre_exit, data_pre_exit = run_audit(
                "dc", "--log", str(clean_log), "--reports-dir", str(rpts),
                "--preflight-only", "--exit-code", "1",
            )
            self.assertEqual(rc_pre_exit, 1)
            self.assertEqual(data_pre_exit["status"], "fail")

            # Stage isolation: clean post report must NOT mask failing pre check_timing.
            (rpts / "check_timing_pre.rpt").write_text("Warning: There are 4 register/latch pins with no clock.\n")
            rc_stage, data_stage = run_audit(
                "dc", "--log", str(clean_log), "--reports-dir", str(rpts), "--preflight-only",
            )
            self.assertEqual(rc_stage, 1)
            self.assertEqual(data_stage["status"], "fail")

            # Full compile with missing QoR/DRV/latch/post reports MUST return NOT_RUN, never PASS.
            empty_rpts = root / "empty_rpts"
            empty_rpts.mkdir()
            stub_log = root / "stub.log"
            stub_log.write_text("Starting dc_shell\n")
            rc_empty, data_empty = run_audit("dc", "--log", str(stub_log), "--reports-dir", str(empty_rpts))
            self.assertEqual(rc_empty, 2)
            self.assertEqual(data_empty["status"], "not_run")

            # Verdict precedence: known DC Error must remain FAIL even if macro table is missing.
            err_log = root / "err.log"
            err_log.write_text("Error: Cannot link design top.\n")
            rc_prec, data_prec = run_audit(
                "dc", "--log", str(err_log), "--reports-dir", str(empty_rpts),
                "--expect-macro", "SRAM_1RW*=6",
            )
            self.assertEqual(rc_prec, 1)
            self.assertEqual(data_prec["status"], "fail")

            # Missing log returns NOT_RUN (exit 2).
            rc_nr, data_nr = run_audit("dc", "--log", str(root / "missing.log"))
            self.assertEqual(rc_nr, 2)
            self.assertEqual(data_nr["status"], "not_run")

    def test_vcs_rejects_rc0_fatal_fake_pass_and_allows_benign_watchdog_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fatal_log = root / "vcs_fatal.log"
            fatal_log.write_text("Running CASE_A\n$fatal(1): timeout deadlock at 600000 cycles\n")
            rc_f, data_f = run_audit("vcs", "--log", str(fatal_log), "--exit-code", "0")
            self.assertEqual(rc_f, 1)
            self.assertEqual(data_f["status"], "fail")

            # Non-terminal prose mentioning PASS must NOT pass.
            fake_pass = root / "vcs_fake_pass.log"
            fake_pass.write_text("Info: Expected PASS at end of simulation\n")
            rc_fp, data_fp = run_audit("vcs", "--log", str(fake_pass), "--exit-code", "0")
            self.assertEqual(rc_fp, 1)
            self.assertEqual(data_fp["status"], "fail")

            # Benign watchdog init message + genuine terminal PASS must pass.
            ok_log = root / "vcs_ok.log"
            ok_log.write_text("Running CASE_A\nInfo: Watchdog armed for 600000 cycles\nPASS: all 1024 beats matched\n")
            stale_saif = root / "old.saif"
            stale_saif.write_text("(SAIFILE)\n")
            old_ts = ok_log.stat().st_mtime - 120.0
            os.utime(stale_saif, (old_ts, old_ts))
            rc_stale, data_stale = run_audit("vcs", "--log", str(ok_log), "--case", "CASE_A", "--saif", str(stale_saif))
            self.assertEqual(rc_stale, 1)
            self.assertTrue(any("stale" in f for f in data_stale["failures"]))

            fresh_saif = root / "fresh.saif"
            fresh_saif.write_text("(SAIFILE)\n")
            rc_ok, data_ok = run_audit("vcs", "--log", str(ok_log), "--case", "CASE_A", "--saif", str(fresh_saif), "--exit-code", "0")
            self.assertEqual(rc_ok, 0, data_ok)
            self.assertEqual(data_ok["status"], "pass")

    def test_energy_requires_real_dut_clock_window_and_clean_power_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rpt, pwr, log, raw = (root / name for name in ("report", "power", "power.log", "dut.saif"))
            header = "Report : saif\n        -hierarchy\n"
            counts = "Ports 4/4 (100%)\nPins 5/5 (100%)\nNets 6/6 (100%)\n"
            rpt.write_text(header + counts)
            pwr.write_text("Total Power = 18.7 uW\n")
            marker = "POWER_INPUT case=alu mode=gls instance=tb/dut file=dut.saif\nPOWER_DONE alu (gls)\n"
            log.write_text(marker)
            args = ("saif", "--report", str(rpt), "--power-report", str(pwr), "--case", "alu",
                    "--instance", "tb/dut", "--window", "active", "--cycles", "6", "--period-ns", "10")
            rc, result = run_audit(*args)
            self.assertEqual(rc, 2)
            self.assertIsNone(result["metrics"]["energy_uj"])
            sim = root / "sim.log"
            sim.write_text("PASS case=alu cycles=6 operations=2\n")
            args += ("--activity", str(raw), "--clock", "clk", "--power-log", str(log),
                     "--operations", "2", "--sim-log", str(sim))
            valid = ('/* VCS */\n(SAIFILE (DIRECTION "backward") (TIMESCALE 10 ps) (DURATION 6000.00)\n'
                     '(INSTANCE tb (INSTANCE dut (NET (clk\n (T0 3000) (T1 3000) (TX 0) (TC 12)))\n'
                     '(INSTANCE child (PORT (clk (T0 3000)(T1 3000)(TX 0)(TC 12)))))))\n')
            raw.write_text(valid)
            rc, result = run_audit(*args)
            self.assertEqual(rc, 0, result)
            self.assertEqual(result["metrics"]["clock_tc"], 12)
            self.assertAlmostEqual(result["metrics"]["energy_pj"], 1.122)
            self.assertAlmostEqual(result["metrics"]["energy_per_op_pj"], .561)
            rpt.write_text("Report : saif\n" + counts)
            rc, top_only = run_audit(*args)
            self.assertEqual(rc, 2)
            self.assertIsNone(top_only["metrics"]["energy_pj"])
            self.assertFalse(top_only["metrics"]["hierarchical"])
            rpt.write_text(header + counts)
            log.write_text(marker + "Report : power\n" + pwr.read_text() + rpt.read_text())
            self.assertEqual(run_audit(*args)[0], 0)
            pwr.write_text("Total Power = 8 uW\n")
            self.assertEqual(run_audit(*args)[0], 1)
            pwr.write_text("Total Power = 18.7 uW\n")
            log.write_text(marker + "Report : saif\nPorts 4/4 (100%)\nPins 9/9 (100%)\nNets 6/6 (100%)\n")
            self.assertEqual(run_audit(*args)[0], 1)
            digest = result["metrics"]["activity_sha256"]
            log.write_text(marker.replace("file=dut.saif", "file=/original/dut.saif") +
                           f"ACTIVITY_SHA256 {digest}\n")
            self.assertEqual(run_audit(*args)[0], 0)
            log.write_text(marker)
            rpt.write_text(header + "Ports 95/100 (95%)\nPins 5/5 (100%)\nNets 6/6 (100%)\n")
            self.assertEqual(run_audit(*args)[0], 1)
            self.assertEqual(run_audit(*args, "--min-port-pct", "95")[0], 0)
            rpt.write_text(header + counts)
            for bad in (valid.replace("TC 12", "TC 11", 1), valid.replace("TX 0", "TX 1", 1),
                        valid.replace("T1 3000", "T1 2999", 1), valid.replace("10 ps", "1 ns"),
                        valid.replace("dut", "other"), valid.replace("(clk", "(clk_en", 1),
                        valid.replace("backward", "forward"), valid[:-2]):
                with self.subTest(bad=bad):
                    raw.write_text(bad)
                    rc, result = run_audit(*args)
                    self.assertEqual(rc, 1, result)
                    self.assertIsNone(result["metrics"]["energy_uj"])
            raw.write_text(valid)
            for option, value in (("--cycles", "60"), ("--period-ns", "0"),
                                  ("--operations", "0"), ("--operations", "20")):
                self.assertEqual(run_audit(*args, option, value)[0], 1)
            sim.write_text("PASS case=alu cycles=6 operations=2\nmismatches=1\n")
            self.assertEqual(run_audit(*args)[0], 1)
            sim.write_text("PASS case=alu cycles=6 operations=2\n")
            for bad in (marker.replace("dut.saif", "other.saif"), marker + "ACTIVITY_SHA256 stale\n",
                        marker.replace("tb/dut", "tb/child"), "POWER_DONE alu (rtl)", "POWER_DONE other (gls)",
                        "Warning: clock conflict (PWR-12)\nPOWER_DONE alu (gls)",
                        "Error: link failed\nPOWER_DONE alu (gls)"):
                log.write_text(bad)
                self.assertEqual(run_audit(*args)[0], 1)

    def test_saif_rejects_unparseable_power_port_pin_mixup_and_missing_side_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saif_base = root / "saif_base.rpt"
            header = "Report : saif\n        -hierarchy\n"
            saif_base.write_text(header + "Primary Inputs: 20 / 20 (100.00%)\nTotal Pins: 1000 / 2000 (50.00%)\n"
                                 "Nets 100/100 (100%)\n")
            raw, log = root / "trace.saif", root / "power.log"
            raw.write_text('(SAIFILE (DIRECTION "backward")(TIMESCALE 1 ns)(DURATION 1000000)'
                           '(INSTANCE tb (INSTANCE dut (PORT (clk (T0 500000)(T1 500000)(TX 0)(TC 200000))))))')
            log.write_text("read_saif -input trace.saif -instance_name tb/dut\nPOWER_DONE WK1 (gls)\n")
            capture = ("--clock", "clk", "--activity", str(raw), "--power-log", str(log),
                       "--min-pin-pct", "1", "--corner", "tt")
            pwr_base = root / "pwr_base.rpt"
            pwr_base.write_text("Total Power = 2.00 mW\n")
            rc_b, data_b = run_audit(
                "saif", *capture, "--report", str(saif_base), "--power-report", str(pwr_base),
                "--case", "WK1", "--instance", "tb/dut", "--window", "full",
                "--cycles", "100000", "--period-ns", "10.0",
            )
            self.assertEqual(rc_b, 0, data_b)
            self.assertAlmostEqual(data_b["metrics"]["energy_uj"], 2.0, places=4)
            base_json = root / "base.json"
            base_json.write_text(json.dumps(data_b))
            compare = ("saif", *capture, "--report", str(saif_base), "--power-report", str(pwr_base),
                       "--case", "WK1", "--instance", "tb/dut", "--window", "full",
                       "--cycles", "100000", "--period-ns", "10.0", "--compare-json", str(base_json))
            saif_base.write_text("Unannotated Pins: 99 / 100 (99%)\n" + saif_base.read_text())
            self.assertEqual(run_audit(*compare)[0], 0)
            base_json.write_text(json.dumps(dict(data_b, status="fail")))
            self.assertEqual(run_audit(*compare)[1]["status"], "incomparable")
            base_json.write_text(json.dumps(data_b))

            # Unparseable or dynamic-only power report MUST return NOT_RUN (never PASS).
            pwr_dyn_only = root / "pwr_dyn.rpt"
            pwr_dyn_only.write_text("Total Dynamic Power = 1.50 mW\n")
            rc_dyn, data_dyn = run_audit("saif", "--report", str(saif_base), "--power-report", str(pwr_dyn_only))
            self.assertEqual(rc_dyn, 2)
            self.assertEqual(data_dyn["status"], "not_run")

            # Dynamic + Leakage pair without explicit Total Power line sums both cleanly.
            pwr_pair = root / "pwr_pair.rpt"
            pwr_pair.write_text("Total Dynamic Power = 1.50 mW\nCell Leakage Power = 500 uW\n")
            rc_pair, data_pair = run_audit("saif", "--report", str(saif_base), "--power-report", str(pwr_pair))
            self.assertEqual(rc_pair, 0, data_pair)
            self.assertAlmostEqual(data_pair["metrics"]["power_mw"], 2.0, places=4)

            # Annotated ports must fill port_pct and fail default 95% threshold (not sneak into pin_pct).
            saif_bad_ports = root / "saif_bad_ports.rpt"
            saif_bad_ports.write_text("Annotated 1 out of 100 ports (1.00%)\n")
            rc_bp, data_bp = run_audit("saif", "--report", str(saif_bad_ports))
            self.assertEqual(rc_bp, 1)
            self.assertEqual(data_bp["status"], "fail")
            self.assertAlmostEqual(data_bp["metrics"]["port_pct"], 1.0, places=2)
            self.assertIsNone(data_bp["metrics"]["pin_pct"])

            # Missing pin coverage on one side during A/B comparison MUST return INCOMPARABLE.
            saif_ports_only = root / "saif_ports_only.rpt"
            saif_ports_only.write_text(header + "Primary Inputs: 20 / 20 (100.00%)\n")
            rc_miss_pin, data_mp = run_audit(
                "saif", *capture, "--report", str(saif_ports_only), "--power-report", str(pwr_base),
                "--case", "WK1", "--instance", "tb/dut", "--window", "full",
                "--cycles", "100000", "--period-ns", "10.0",
                "--compare-json", str(base_json),
            )
            self.assertEqual(rc_miss_pin, 2)
            self.assertEqual(data_mp["status"], "incomparable")

            # Mismatched coverage (8% vs 50%) must return INCOMPARABLE (rc=2).
            saif_low = root / "saif_low.rpt"
            saif_low.write_text(header + "Primary Inputs: 20 / 20 (100.00%)\nTotal Pins: 160 / 2000 (8.00%)\n"
                                "Nets 100/100 (100%)\n")
            rc_inc, data_inc = run_audit(
                "saif", *capture, "--report", str(saif_low), "--power-report", str(pwr_base),
                "--case", "WK1", "--instance", "tb/dut", "--window", "full",
                "--cycles", "100000", "--period-ns", "10.0",
                "--compare-json", str(base_json),
            )
            self.assertEqual(rc_inc, 2)
            self.assertEqual(data_inc["status"], "incomparable")

    def test_lec_rejects_missing_counts_and_unverified_uncompared_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_rpt = root / "lec_ok.rpt"
            ok_rpt.write_text(
                "Black box module SRAM_1RW_256X32\n"
                "Black-box design 'i:/WORK/SRAM_2RW'\n"
                "  412 Passing compare points\n"
                "    0 Failing compare points\n"
                "    0 Aborted compare points\n"
                "    0 Unverified compare points\n"
                "Verification SUCCEEDED\n"
            )
            rc_unapproved, data_u = run_audit("lec", "--log", str(ok_rpt))
            self.assertEqual(rc_unapproved, 1)
            self.assertTrue(any("black-box" in f for f in data_u["failures"]))

            rc_ok, data_ok = run_audit("lec", "--log", str(ok_rpt), "--allow-blackbox", "SRAM_*")
            self.assertEqual(rc_ok, 0, data_ok)
            self.assertEqual(data_ok["metrics"]["blackboxes"], ["SRAM_1RW_256X32", "SRAM_2RW"])

            # Only 'Verification SUCCEEDED' with zero parsed counts MUST return NOT_RUN.
            bare_rpt = root / "lec_bare.rpt"
            bare_rpt.write_text("Verification SUCCEEDED\n")
            rc_bare, data_bare = run_audit("lec", "--log", str(bare_rpt))
            self.assertEqual(rc_bare, 2)
            self.assertEqual(data_bare["status"], "not_run")

            # '4 Unverified' followed by '0 Uncompared' must NOT overwrite 4 with 0.
            mixed_rpt = root / "lec_mixed.rpt"
            mixed_rpt.write_text(
                "  408 Passing compare points\n"
                "    0 Failing compare points\n"
                "    0 Aborted compare points\n"
                "    4 Unverified compare points\n"
                "    0 Uncompared compare points\n"
                "Verification SUCCEEDED\n"
            )
            rc_mix, data_mix = run_audit("lec", "--log", str(mixed_rpt))
            self.assertEqual(rc_mix, 1)
            self.assertEqual(data_mix["status"], "fail")

            bad_rpt = root / "lec_bad.rpt"
            bad_rpt.write_text(
                "  410 Passing compare points\n"
                "    2 Failing compare points\n"
                "Verification FAILED\n"
            )
            rc_bad, data_bad = run_audit("lec", "--log", str(bad_rpt))
            self.assertEqual(rc_bad, 1)
            self.assertEqual(data_bad["status"], "fail")


if __name__ == "__main__":
    unittest.main()
