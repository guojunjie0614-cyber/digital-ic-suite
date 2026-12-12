#!/usr/bin/env python3
"""Behavioral tests for adaptive toolchain probe, pre-synthesis QoR check, dead-logic guards, and degradation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
RTL_CHECK_DIR = ROOT / "rtl_check" / "scripts"
CHECK_CLI = RTL_CHECK_DIR / "pre_synth_check.py"
PRIM_CELLS_SV = ROOT / "templates" / "prim_cells.sv"
sys.path.insert(0, str(RTL_CHECK_DIR))
sys.dont_write_bytecode = True

import flist_parser  # noqa: E402
import netlist_qor  # noqa: E402
import pre_synth_check  # noqa: E402
import qor_budget  # noqa: E402
import sv_static_guards  # noqa: E402


@unittest.skipUnless(shutil.which("verilator") and shutil.which("yosys"), "Verilator and Yosys required")
class RtlCheckIntegrationTests(unittest.TestCase):
    def test_included_rtl_is_scanned_but_not_compiled_twice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inc = root / "inc dir"
            inc.mkdir()
            (inc / "body.sv").write_text("module helper; endmodule\n")
            (inc / "defs.svh").write_text("// header\n")
            (root / "top.sv").write_text(
                "`include \"body.sv\"\n`include \"defs.svh\"\n"
                "module top(input logic a, clk, output logic y);\n"
                "`ifdef SYNTHESIS\n`ifdef FF\nalways @(posedge clk) y <= a;\n`endif\n"
                "`else\nassign y = a;\n`endif\nendmodule\n"
            )
            flist = root / "rtl.f"
            flist.write_text('-I"inc dir" -DFF top.sv\n')
            for mode in (["off", "on"] if shutil.which("sv2v") else ["off"]):
                out = root / mode
                result = subprocess.run(
                    [sys.executable, str(CHECK_CLI), "--top", "top", "-f", str(flist),
                     "--sv2v", mode, "--out-dir", str(out)], text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                data = json.loads((out / "qor_summary.json").read_text())
                self.assertEqual(data["qor"]["ff_bits"], 1)
                self.assertEqual(data["tools"]["static_guards"]["files_checked"], 3)
                self.assertEqual(len(data["build"]["source_files"]), 3)
                self.assertNotIn("body.sv", (out / "pre_synth.ys").read_text())

    def test_direct_sources_guard_flags_and_baseline_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "m.sv"
            full = root / "qor_summary.json"
            good = root / "last_good_summary.json"
            cmd = [sys.executable, str(CHECK_CLI), "--top", "m", str(src), "--skip-lint",
                   "--style", "off", "--out-dir", tmp]
            src.write_text("module m(input a, output y); assign y=a; endmodule\n")
            subprocess.run(cmd, check=True, capture_output=True)
            passed = full.read_bytes()
            self.assertEqual(good.read_bytes(), passed)
            good.unlink()  # Legacy output directory with a passing full summary.
            src.write_text("module m(input a, output y); logic b = 0; assign y=a; endmodule\n")
            self.assertEqual(subprocess.run(cmd + ["--static-only"], capture_output=True).returncode, 1)
            self.assertEqual(full.read_bytes(), passed)
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
            failed = json.loads(full.read_text())
            self.assertEqual(failed["tools"]["static_guards"]["status"], "fail")
            self.assertIsNotNone(failed["baseline"])
            self.assertEqual(good.read_bytes(), passed)
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
            self.assertEqual(good.read_bytes(), passed)
            subprocess.run(cmd + ["--skip-static-guards"], check=True, capture_output=True)
            self.assertEqual(good.read_bytes(), full.read_bytes())

    def test_yosys_check_blocks_internal_errors_without_lint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "m.sv"
            for body, diagnostic in [
                ("assign y=a; assign y=1'b0;", "conflicting with a constant"),
                ("wire w; assign y=a & w;", "has no driver"),
                ("wire clk; always @(posedge clk) y <= a;", "has no driver"),
            ]:
                with self.subTest(body=body):
                    src.write_text(f"module m(input a, output logic y); {body} endmodule\n")
                    result = subprocess.run(
                        [sys.executable, str(CHECK_CLI), "--top", "m", str(src), "--skip-lint",
                         "--style", "off", "--out-dir", tmp], text=True, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    qor = json.loads((Path(tmp) / "qor_summary.json").read_text())["qor"]
                    self.assertEqual(qor["check_problems"], 1)
                    self.assertIn(diagnostic, qor["check_issues"][0])
                    self.assertIn(diagnostic, result.stdout)

    def test_lazy_libdir_skips_unused_broken_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "lib"
            lib.mkdir()
            (lib / "used_mac.sv").write_text(
                "module used_mac #(parameter W=8) (input logic [W-1:0] a, b, output logic [2*W-1:0] p);\n"
                "  assign p = a * b;\n"
                "endmodule\n"
            )
            (lib / "unused_broken.v").write_text("module unused_broken( THIS WOULD FAIL PARSE ;\n")
            (root / "top.sv").write_text(
                "module top(input logic [15:0] a, b, output logic [31:0] p);\n"
                "  used_mac #(.W(16)) u_mac (.a(a), .b(b), .p(p));\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("-y lib\n+libext+.sv+.v\ntop.sv\n")
            budget = root / "budget.yaml"
            budget.write_text(
                "design: top\n"
                "resources:\n"
                "  mac_mul:\n"
                "    operation: multiply\n"
                "    expected: 1\n"
                "    a_width: 16\n"
                "    match:\n"
                "      module: used_mac\n"
            )
            proc = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "top", "-f", str(root / "rtl.f"),
                 "--budget", str(budget), "--out-dir", str(root / "out")],
                text=True, capture_output=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            summary = json.loads((root / "out" / "qor_summary.json").read_text())
            self.assertEqual(summary["qor"]["operator_inventory"][0]["module"], "used_mac")

    def test_latch_separation_and_iterative_optimization_trend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "rtl_check"
            rtl = root / "sum8.sv"
            flist = root / "rtl.f"
            flist.write_text("sum8.sv\n")
            budget = root / "budget.yaml"
            budget.write_text("design: sum8\nlimits:\n  latch_bits_max: 0\n")

            rtl.write_text(
                "module sum8(\n"
                "  input  logic        clk, rst_n, en,\n"
                "  input  logic [7:0]  a0, a1, a2, a3, a4, a5, a6, a7,\n"
                "  output logic [10:0] y_q,\n"
                "  output logic [7:0]  dbg_lat\n"
                ");\n"
                "  logic [10:0] acc;\n"
                "  always_comb begin\n"
                "    acc = ((((((({3'b0,a0}+{3'b0,a1})+{3'b0,a2})+{3'b0,a3})+{3'b0,a4})+{3'b0,a5})+{3'b0,a6})+{3'b0,a7});\n"
                "  end\n"
                "  always_latch if (en) dbg_lat = a0;\n"
                "  always_ff @(posedge clk or negedge rst_n) begin\n"
                "    if (!rst_n) y_q <= '0;\n"
                "    else        y_q <= acc;\n"
                "  end\n"
                "endmodule\n"
            )
            r1 = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "sum8", "-f", str(flist),
                 "--budget", str(budget), "--out-dir", str(out)],
                text=True, capture_output=True,
            )
            self.assertEqual(r1.returncode, 1, r1.stdout)
            s1 = json.loads((out / "qor_summary.json").read_text())
            self.assertEqual(s1["qor"]["latch_bits"], 8)
            self.assertEqual(s1["qor"]["ff_bits"], 11)

            rtl.write_text(
                "module sum8(\n"
                "  input  logic        clk, rst_n, en,\n"
                "  input  logic [7:0]  a0, a1, a2, a3, a4, a5, a6, a7,\n"
                "  output logic [10:0] y_q,\n"
                "  output logic [7:0]  dbg_lat\n"
                ");\n"
                "  wire [8:0]  s0 = {1'b0,a0}+{1'b0,a1}, s1 = {1'b0,a2}+{1'b0,a3};\n"
                "  wire [8:0]  s2 = {1'b0,a4}+{1'b0,a5}, s3 = {1'b0,a6}+{1'b0,a7};\n"
                "  wire [9:0]  p0 = {1'b0,s0}+{1'b0,s1}, p1 = {1'b0,s2}+{1'b0,s3};\n"
                "  wire [10:0] acc = {1'b0,p0}+{1'b0,p1};\n"
                "  assign dbg_lat = en ? a0 : 8'h00;\n"
                "  always_ff @(posedge clk) if (en) y_q <= acc;\n"
                "endmodule\n"
            )
            r2 = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "sum8", "-f", str(flist),
                 "--budget", str(budget), "--out-dir", str(out)],
                text=True, capture_output=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            s2 = json.loads((out / "qor_summary.json").read_text())
            self.assertIsNone(s2["baseline"])
            self.assertEqual(s2["qor"]["latch_bits"], 0)
            self.assertLess(s2["qor"]["word_depth"], s1["qor"]["word_depth"])
            self.assertLess(s2["qor"]["gate_depth"], s1["qor"]["gate_depth"])
            self.assertEqual(len((out / "qor_history.jsonl").read_text().strip().splitlines()), 2)

    def test_parameter_sweep_computes_trend_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "sweep"
            (root / "vec.sv").write_text(
                "module vec #(parameter LANES=4) (\n"
                "  input logic [LANES*8-1:0] a, b,\n"
                "  output logic [LANES*16-1:0] y\n"
                ");\n"
                "  genvar i;\n"
                "  generate for (i=0; i<LANES; i=i+1) begin : gen_lane\n"
                "    assign y[i*16 +: 16] = a[i*8 +: 8] * b[i*8 +: 8];\n"
                "  end endgenerate\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("vec.sv\n")
            subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "vec", "-f", str(root / "rtl.f"),
                 "-G", "LANES=4", "--out-dir", str(out)],
                check=True, capture_output=True,
            )
            r2 = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "vec", "-f", str(root / "rtl.f"),
                 "-G", "LANES=2", "--out-dir", str(out)],
                text=True, capture_output=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout)
            self.assertIn("config changed vs baseline", r2.stdout)
            self.assertIn("Prev", r2.stdout)
            self.assertIn("Delta", r2.stdout)
            summary = json.loads((out / "qor_summary.json").read_text())
            mul_row = next(m for m in summary["baseline"]["metrics"] if m["metric"] == "multiply")
            self.assertEqual((mul_row["baseline"], mul_row["current"], mul_row["delta"]), (4, 2, -2))

    def test_dead_logic_stuck_output_and_pruned_ff_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "dead.sv").write_text(
                "module dead(input logic clk, input logic [7:0] d_i, output logic [7:0] q_o);\n"
                "  logic [7:0] stage_q;\n"
                "  always_ff @(posedge clk) begin\n"
                "    stage_q <= d_i;\n"
                "    q_o <= 1'b0 ? stage_q : 8'h00;\n"
                "  end\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("dead.sv\n")
            (root / "budget.yaml").write_text("design: dead\nlimits:\n  stuck_output_bits_max: 0\n")
            r = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "dead", "-f", str(root / "rtl.f"),
                 "--budget", str(root / "budget.yaml"), "--out-dir", str(root / "out")],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("Dead-Logic Guard", r.stdout)
            self.assertIn("Pruned-FF Guard", r.stdout)
            summary = json.loads((root / "out" / "qor_summary.json").read_text())
            self.assertEqual(summary["qor"]["stuck_output_bits"], 8)
            self.assertEqual(summary["qor"]["pre_opt_ff_bits"], 16)
            self.assertEqual(summary["qor"]["ff_bits"], 0)

    def test_fatal_blkseq_and_high_fanout_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad_blk.sv").write_text(
                "module bad_blk(input logic clk, d_i, output logic q_o);\n"
                "  always_ff @(posedge clk) q_o = d_i;\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("bad_blk.sv\n")
            r_bad = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "bad_blk", "-f", str(root / "rtl.f"),
                 "--out-dir", str(root / "out1")],
                text=True, capture_output=True,
            )
            self.assertNotEqual(r_bad.returncode, 0)

            (root / "fan.sv").write_text(
                "module fan(input logic clk, en_i, input logic [39:0] d_i, output logic [39:0] q_o);\n"
                "  always_ff @(posedge clk) if (en_i) q_o <= d_i;\n"
                "endmodule\n"
            )
            (root / "rtl2.f").write_text("fan.sv\n")
            r_fan = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "fan", "-f", str(root / "rtl2.f"),
                 "--out-dir", str(root / "out2")],
                text=True, capture_output=True,
            )
            self.assertEqual(r_fan.returncode, 0, r_fan.stdout + r_fan.stderr)
            summary = json.loads((root / "out2" / "qor_summary.json").read_text())
            self.assertGreaterEqual(summary["qor"]["max_fanout"], 40)

    def test_graceful_degradation_when_optional_tools_absent(self) -> None:
        yosys_path = shutil.which("yosys")
        assert yosys_path is not None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            wrapper = fake_bin / "yosys"
            wrapper.write_text(f'#!/bin/sh\nexec "{yosys_path}" "$@"\n')
            wrapper.chmod(0o755)
            (root / "simple.sv").write_text(
                "module simple(input logic clk, a_i, output logic y_o);\n"
                "  always_ff @(posedge clk) y_o <= a_i;\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("simple.sv\n")
            # PATH holds only the yosys wrapper: distro packages put verilator and
            # iverilog in /usr/bin, so adding system dirs would defeat the test.
            env = {**os.environ, "PATH": str(fake_bin)}
            r = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "simple", "-f", str(root / "rtl.f"),
                 "--out-dir", str(root / "out")],
                text=True, capture_output=True, env=env,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads((root / "out" / "qor_summary.json").read_text())
            self.assertEqual(summary["tools"]["lint"]["status"], "missing")
            self.assertEqual(summary["tools"]["verible"]["status"], "skipped")
            self.assertEqual(summary["qor"]["ff_bits"], 1)

    @unittest.skipUnless(shutil.which("sv2v"), "sv2v required for complex-SV fallback test")
    def test_sv2v_auto_fallback_for_complex_package_sv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg.sv").write_text(
                "package my_pkg;\n"
                "  typedef struct packed { logic [7:0] data; logic valid; } pkt_t;\n"
                "endpackage\n"
            )
            (root / "pkg_top.sv").write_text(
                "module pkg_top import my_pkg::*; (\n"
                "  input  logic clk,\n"
                "  input  pkt_t in_i,\n"
                "  output pkt_t out_o\n"
                ");\n"
                "  always_ff @(posedge clk) out_o <= in_i;\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("pkg.sv\npkg_top.sv\n")
            r = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "pkg_top", "-f", str(root / "rtl.f"),
                 "--out-dir", str(root / "out")],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            summary = json.loads((root / "out" / "qor_summary.json").read_text())
            self.assertEqual(summary["qor"]["ff_bits"], 9)

    def test_prim_cells_compile_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rtl.f").write_text(f'"{PRIM_CELLS_SV}"\n')
            for mod in ("prim_flop_2sync", "prim_rst_sync", "prim_skid_buf", "prim_sram_1rw_wrap"):
                r = subprocess.run(
                    [sys.executable, str(CHECK_CLI), "--top", mod, "-f", str(root / "rtl.f"),
                     "--out-dir", str(root / f"out_{mod}")],
                    text=True, capture_output=True,
                )
                self.assertEqual(r.returncode, 0, f"{mod} failed:\n{r.stdout}\n{r.stderr}")
                summary = json.loads((root / f"out_{mod}" / "qor_summary.json").read_text())
                self.assertEqual(summary["qor"]["latch_bits"], 0)
                if mod == "prim_sram_1rw_wrap":
                    self.assertIn("prim_sram_1rw_wrap/mem: 256 x 32 (1R/1W)", r.stdout)
                    self.assertNotIn("CRITICAL (Pruned-FF Guard)", r.stdout)
            r_icg = subprocess.run(
                ["verilator", "--lint-only", "-Wall", "-Wno-LATCH", "--top-module", "prim_icg", str(PRIM_CELLS_SV)],
                text=True, capture_output=True,
            )
            self.assertEqual(r_icg.returncode, 0, r_icg.stdout + r_icg.stderr)

    def test_example_tiny_alu_pipe_is_lint_clean(self) -> None:
        """The runnable example must pass -Wall lint and the QoR gate with reset-FF separation."""
        src = ROOT / "examples" / "tiny_alu_pipe" / "tiny_alu_pipe.sv"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lint = subprocess.run(
                ["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "--top-module", "tiny_alu_pipe",
                 str(PRIM_CELLS_SV), str(src)],
                text=True, capture_output=True,
            )
            self.assertEqual(lint.returncode, 0, f"tiny_alu_pipe:\n{lint.stdout}{lint.stderr}")
            flist = root / "tiny_alu_pipe.f"
            flist.write_text(f'"{PRIM_CELLS_SV}"\n"{src}"\n')
            r = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "tiny_alu_pipe", "-f", str(flist),
                 "--budget", str(src.parent / "qor_budget.yaml"), "--out-dir", str(root / "out_tiny"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, f"tiny_alu_pipe:\n{r.stdout}{r.stderr}")
            qor = json.loads((root / "out_tiny" / "qor_summary.json").read_text())["qor"]
            self.assertEqual(qor["latch_bits"], 0)
            self.assertEqual(qor["stuck_output_bits"], 0)
            self.assertEqual(qor["reset_ff_bits"], 2)
            self.assertGreater(qor["ff_bits"], qor["reset_ff_bits"])
            self.assertTrue(qor["instance_ledger"])

    def test_default_structural_gate_fails_without_budget_on_scc_latch_and_undriven(self) -> None:
        """Even without --budget, SCC loops, unwaived latches, and undriven outputs must FAIL."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Combinational loop (SCC) without --budget
            (root / "loop.sv").write_text(
                "module loop(input logic a, b, output logic y);\n"
                "  wire w;\n"
                "  assign w = a ? ~w : b;\n"
                "  assign y = w;\n"
                "endmodule\n"
            )
            (root / "loop.f").write_text("loop.sv\n")
            r_scc = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "loop", "-f", str(root / "loop.f"),
                 "--skip-lint", "--out-dir", str(root / "out_scc"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_scc.returncode, 1, r_scc.stdout + r_scc.stderr)
            s_scc = json.loads((root / "out_scc" / "qor_summary.json").read_text())
            self.assertGreater(s_scc["qor"]["comb_loops"], 0)
            self.assertEqual(s_scc["gate"]["status"], "fail")

            # 2. Unwaived latch without --budget fails, explicit --allow-latch waives it
            (root / "lat_mod.sv").write_text(
                "module lat_mod(input logic en, input logic [3:0] d, output logic [3:0] q);\n"
                "  always_latch if (en) q = d;\n"
                "endmodule\n"
            )
            (root / "lat.f").write_text("lat_mod.sv\n")
            r_lat_fail = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "lat_mod", "-f", str(root / "lat.f"),
                 "--skip-lint", "--out-dir", str(root / "out_lat_fail"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_lat_fail.returncode, 1, r_lat_fail.stdout)
            r_lat_ok = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "lat_mod", "-f", str(root / "lat.f"),
                 "--skip-lint", "--allow-latch", "*lat_mod*", "--out-dir", str(root / "out_lat_ok"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_lat_ok.returncode, 0, r_lat_ok.stdout + r_lat_ok.stderr)

            # 3. Undriven output bit without --budget
            (root / "undrv.sv").write_text(
                "module undrv(input logic a, output logic y, output logic z_o);\n"
                "  assign y = a;\n"
                "endmodule\n"
            )
            (root / "undrv.f").write_text("undrv.sv\n")
            r_undrv = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "undrv", "-f", str(root / "undrv.f"),
                 "--skip-lint", "--out-dir", str(root / "out_undrv"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_undrv.returncode, 1, r_undrv.stdout)
            s_undrv = json.loads((root / "out_undrv" / "qor_summary.json").read_text())
            self.assertEqual(s_undrv["qor"]["undriven_output_bits"], 1)

            # 4. Yosys conflicting multi-driver with --skip-lint must FAIL
            (root / "mdrv.sv").write_text(
                "module mdrv(input logic i, j, output logic q);\n"
                "  assign q = i;\n"
                "  assign q = j;\n"
                "endmodule\n"
            )
            (root / "mdrv.f").write_text("mdrv.sv\n")
            r_mdrv = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "mdrv", "-f", str(root / "mdrv.f"),
                 "--skip-lint", "--out-dir", str(root / "out_mdrv"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_mdrv.returncode, 1, r_mdrv.stdout + r_mdrv.stderr)
            s_mdrv = json.loads((root / "out_mdrv" / "qor_summary.json").read_text())
            self.assertGreater(s_mdrv["qor"]["multi_driver_nets"], 0)

            # 5. YAML null limit (comb_loops_max: null) must NOT bypass default structural gate
            (root / "null_budget.yaml").write_text("design: loop\nlimits:\n  comb_loops_max: null\n")
            r_null = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "loop", "-f", str(root / "loop.f"),
                 "--skip-lint", "--budget", str(root / "null_budget.yaml"),
                 "--out-dir", str(root / "out_null"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_null.returncode, 1, r_null.stdout)

            # 6. Fanout must NOT exclude non-clock control port named clk_enable
            (root / "cen.sv").write_text(
                "module cen(input logic clk, clk_enable, input logic [3:0] d, output logic [3:0] q);\n"
                "  always_ff @(posedge clk) if (clk_enable) q <= d;\n"
                "endmodule\n"
            )
            (root / "cen.f").write_text("cen.sv\n")
            r_cen = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "cen", "-f", str(root / "cen.f"),
                 "--out-dir", str(root / "out_cen"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_cen.returncode, 0, r_cen.stdout + r_cen.stderr)
            s_cen = json.loads((root / "out_cen" / "qor_summary.json").read_text())
            self.assertGreaterEqual(s_cen["qor"]["max_fanout"], 4)

            # 7. regression_pct_max configured without any baseline must FAIL (NOT_RUN)
            (root / "reg_budget.yaml").write_text(
                "design: cen\nlimits:\n  regression_pct_max:\n    ff_bits: 5.0\n"
            )
            r_nobase = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "cen", "-f", str(root / "cen.f"),
                 "--budget", str(root / "reg_budget.yaml"), "--no-auto-baseline",
                 "--out-dir", str(root / "out_nobase"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_nobase.returncode, 1, r_nobase.stdout)
            self.assertIn("no baseline available", r_nobase.stdout)

    def test_prim_skid_buf_zero_bubble_back_to_back_and_stall_sim(self) -> None:
        """Verify prim_skid_buf is a true 2-slot zero-bubble full-throughput skid buffer."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tb = root / "tb_skid.sv"
            tb.write_text(
                "module tb_skid;\n"
                "  logic clk;\n"
                "  initial clk = 1'b0;\n"
                "  initial forever #5 clk = ~clk;\n"
                "  logic rst_ni, in_valid_i, in_ready_o, out_valid_o, out_ready_i;\n"
                "  logic [15:0] in_data_i, out_data_o;\n"
                "  prim_skid_buf #(.DATA_W(16)) dut (\n"
                "    .clk_i(clk), .rst_ni(rst_ni),\n"
                "    .in_valid_i(in_valid_i), .in_ready_o(in_ready_o), .in_data_i(in_data_i),\n"
                "    .out_valid_o(out_valid_o), .out_ready_i(out_ready_i), .out_data_o(out_data_o)\n"
                "  );\n"
                "  logic [15:0] exp_q[$];\n"
                "  int sent = 0, recv = 0;\n"
                "  logic stalled = 0;\n"
                "  initial begin\n"
                "    rst_ni = 1'b0; in_valid_i = 1'b0; in_data_i = '0; out_ready_i = 1'b0;\n"
                "    repeat (2) @(posedge clk);\n"
                "    @(negedge clk); rst_ni = 1'b1;\n"
                "    // Phase 1: Fill both slots while downstream stalled (0 -> 1 -> 2 items).\n"
                "    for (int i = 0; i < 2; i++) begin\n"
                "      @(negedge clk); in_valid_i = 1'b1; in_data_i = 16'(100 + i); out_ready_i = 1'b0;\n"
                "      @(posedge clk); if (!in_ready_o) $fatal(1, \"expected in_ready on fill %0d\", i);\n"
                "      exp_q.push_back(in_data_i); sent++;\n"
                "    end\n"
                "    // Both slots full: in_ready_o must be 0 on next cycle before drain.\n"
                "    @(negedge clk); in_valid_i = 1'b1; in_data_i = 16'd200; out_ready_i = 1'b1;\n"
                "    @(posedge clk);\n"
                "    if (in_ready_o !== 1'b0) $fatal(1, \"expected registered full in_ready_o=0\");\n"
                "    if (!out_valid_o || out_data_o !== exp_q.pop_front()) $fatal(1, \"bad beat 0 on drain\");\n"
                "    recv++;\n"
                "    // Next cycle after draining 1 of 2: out_valid_o MUST stay 1 (zero bubble!) and in_ready_o=1.\n"
                "    @(negedge clk); in_valid_i = 1'b1; in_data_i = 16'd200; out_ready_i = 1'b1;\n"
                "    @(posedge clk);\n"
                "    if (!out_valid_o || !in_ready_o) $fatal(1, \"bubble or stall after 2-slot drain\");\n"
                "    if (out_data_o !== exp_q.pop_front()) $fatal(1, \"bad beat 1 on drain\");\n"
                "    exp_q.push_back(in_data_i); sent++; recv++;\n"
                "    // Phase 2: Continuous II=1 + randomized backpressure for 64 beats.\n"
                "    for (int cyc = 0; cyc < 140 && recv < 66; cyc++) begin\n"
                "      @(negedge clk);\n"
                "      in_valid_i  = stalled || ((sent < 66) && ((cyc < 20) || (((cyc * 7 + 3) % 5) != 0)));\n"
                "      out_ready_i = (cyc < 20) || (((cyc * 11 + 1) % 4) != 0);\n"
                "      in_data_i   = 16'(1000 + sent);\n"
                "      @(posedge clk);\n"
                "      stalled = in_valid_i && !in_ready_o;\n"
                "      if (in_valid_i && in_ready_o) begin exp_q.push_back(in_data_i); sent++; end\n"
                "      if (out_valid_o && out_ready_i) begin\n"
                "        logic [15:0] exp_v;\n"
                "        if (exp_q.size() == 0) $fatal(1, \"unexpected output beat\");\n"
                "        exp_v = exp_q.pop_front();\n"
                "        if (out_data_o !== exp_v) $fatal(1, \"mismatch got=%0d exp=%0d\", out_data_o, exp_v);\n"
                "        recv++;\n"
                "      end\n"
                "    end\n"
                "    if (sent != 66 || recv != 66 || exp_q.size() != 0)\n"
                "      $fatal(1, \"incomplete transfer sent=%0d recv=%0d rem=%0d\", sent, recv, exp_q.size());\n"
                "    $display(\"PASS: prim_skid_buf verified (%0d beats)\", recv);\n"
                "    $finish;\n"
                "  end\n"
                "endmodule\n"
            )
            self.run_sim(tb, "PASS: prim_skid_buf verified")

    def run_sim(self, tb: Path, expected: str, *sources: Path) -> None:
        mdir = tb.parent / "vlt"
        build = subprocess.run(
            ["verilator", "--binary", "--timing", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSED",
             "-Mdir", str(mdir), "--top-module", tb.stem, str(PRIM_CELLS_SV), *map(str, sources), str(tb)],
            text=True, capture_output=True,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        sim = subprocess.run([str(mdir / f"V{tb.stem}")], text=True, capture_output=True)
        self.assertEqual(sim.returncode, 0, sim.stdout + sim.stderr)
        self.assertIn(expected, sim.stdout)

    def test_tiny_alu_pipe_aligns_addends_across_stall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tb = Path(tmp) / "tb_alu.sv"
            tb.write_text("""module tb_alu;
  logic clk_i, rst_ni, in_valid_i, in_ready_o, out_valid_o, out_ready_i;
  logic [7:0] a_i, b_i;
  logic [15:0] c_i;
  logic [16:0] y_o;
  tiny_alu_pipe dut (.*);
  initial clk_i = 0;
  initial forever #5 clk_i = ~clk_i;
  initial begin
    rst_ni = 0; in_valid_i = 0; out_ready_i = 0;
    @(negedge clk_i);
    rst_ni = 1; in_valid_i = 1; a_i = 2; b_i = 3; c_i = 7;
    @(posedge clk_i); if (!in_ready_o || out_valid_o) $fatal(1, "first input");
    @(negedge clk_i); a_i = 255; b_i = 255; c_i = 1024;
    @(posedge clk_i); if (!in_ready_o || out_valid_o) $fatal(1, "second input");
    @(negedge clk_i); in_valid_i = 0; c_i = 0;
    @(posedge clk_i); if (!out_valid_o || y_o !== 17'd13 || in_ready_o) $fatal(1, "stall");
    @(negedge clk_i); out_ready_i = 1;
    @(posedge clk_i); if (!out_valid_o || y_o !== 17'd13) $fatal(1, "first result");
    @(posedge clk_i); if (!out_valid_o || y_o !== 17'd66049) $fatal(1, "second result");
    @(posedge clk_i); if (out_valid_o) $fatal(1, "extra result");
    $display("PASS: aligned addends");
    $finish;
  end
endmodule
""")
            self.run_sim(tb, "PASS: aligned addends", ROOT / "examples/tiny_alu_pipe/tiny_alu_pipe.sv")

    def test_pre_synth_check_blocks_impure_continuous_assign_function(self) -> None:
        """Verilator accepts impure functions in wire/assign, but VCS/Xcelium deadlock."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rtl = root / "sched.sv"
            flist = root / "rtl.f"
            flist.write_text("sched.sv\n")

            # Buggy version: dwell_segments implicitly reads module-scope `fast_mode`.
            rtl.write_text(
                "module sched(\n"
                "  input  logic [1:0] mode_i,\n"
                "  input  logic [1:0] dwell_i,\n"
                "  output logic [4:0] segs_o\n"
                ");\n"
                "  wire fast_mode = (mode_i == 2'd0);\n"
                "  function automatic logic [4:0] dwell_segments(input logic [1:0] d);\n"
                "    if (fast_mode) dwell_segments = 5'd12;\n"
                "    else           dwell_segments = (d == 2'd2) ? 5'd4 : 5'd16;\n"
                "  endfunction\n"
                "  wire [4:0] segs_w = dwell_segments(dwell_i);\n"
                "  assign segs_o = segs_w;\n"
                "endmodule\n"
            )
            r_bad = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "sched", "-f", str(flist),
                 "--out-dir", str(root / "out_bad"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_bad.returncode, 1, r_bad.stdout + r_bad.stderr)
            self.assertIn("impure_cont_func", r_bad.stdout)
            s_bad = json.loads((root / "out_bad" / "qor_summary.json").read_text())
            self.assertEqual(s_bad["tools"]["static_guards"]["status"], "fail")

            # Fixed version: pure function takes mode_i explicitly; always_ff helper may still read state.
            rtl.write_text(
                "module sched(\n"
                "  input  logic       clk_i,\n"
                "  input  logic [1:0] mode_i,\n"
                "  input  logic [1:0] dwell_i,\n"
                "  output logic [4:0] segs_o,\n"
                "  output logic [4:0] reg_o\n"
                ");\n"
                "  localparam logic [1:0] MODE_FAST = 2'd0;\n"
                "  function automatic logic [4:0] dwell_segments(\n"
                "    input logic [1:0] m,\n"
                "    input logic [1:0] d\n"
                "  );\n"
                "    if (m == MODE_FAST) dwell_segments = 5'd12;\n"
                "    else                dwell_segments = (d == 2'd2) ? 5'd4 : 5'd16;\n"
                "  endfunction\n"
                "  function automatic logic [4:0] ff_helper(input logic [1:0] d);\n"
                "    ff_helper = (mode_i == MODE_FAST) ? 5'd12 : {3'b0, d};\n"
                "  endfunction\n"
                "  wire [4:0] segs_w = dwell_segments(mode_i, dwell_i);\n"
                "  assign segs_o = segs_w;\n"
                "  always_ff @(posedge clk_i) reg_o <= ff_helper(dwell_i);\n"
                "endmodule\n"
            )
            r_ok = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--top", "sched", "-f", str(flist),
                 "--out-dir", str(root / "out_ok"), "--style", "off"],
                text=True, capture_output=True,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
            s_ok = json.loads((root / "out_ok" / "qor_summary.json").read_text())
            self.assertEqual(s_ok["tools"]["static_guards"]["status"], "pass")


class UnitSafetyTests(unittest.TestCase):
    def test_filelist_literals_options_and_explicit_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"RTL": tmp}):
            root = Path(tmp).resolve()
            (root / "top file.sv").write_text("module top;\n child u();\nendmodule\n")
            (root / "explicit.sv").write_text("module child; endmodule\n")
            (root / "child.sv").write_text("invalid library duplicate\n")
            flist = root / "rtl.f"
            flist.write_text(
                '-y $RTL "${RTL}/top file.sv" $RTL/explicit.sv // absent.v\n'
                "+define+MASK=8'hff -timescale=1ns/1ps +vcs+lic+wait +notimingcheck # absent.sv\n"
                "-ntb_opts uvm -debug_access+all\n"
            )
            inputs = flist_parser.parse_filelist(flist)
            self.assertEqual(inputs.defines, ["MASK=8'hff"])
            self.assertEqual(inputs.ignored_options, [
                "-timescale=1ns/1ps", "+vcs+lic+wait", "+notimingcheck", "-ntb_opts", "-debug_access+all",
            ])
            self.assertEqual(flist_parser.resolve_library_files(inputs.files, inputs.library_dirs, inputs.libexts),
                             [root / "top file.sv", root / "explicit.sv"])
            for option in ("-f", "-F", "-v", "-y", "-I", "-D"):
                flist.write_text("explicit.sv " + option)
                with self.assertRaisesRegex(SystemExit, "Missing argument"):
                    flist_parser.parse_filelist(flist)

    def test_synthesis_view_headers_functions_tasks_and_pragmas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            header = Path(tmp) / "m.svh"
            header.write_text("""module m(input a, output [7:0] y);
`ifdef SYNTHESIS
  pkg::type_t hidden = a;
`elsif FORMAL
  logic excluded1 = 1;
`else
  logic excluded2 = 1;
`endif
`ifdef FORMAL
  logic excluded3 = 1;
`elsif SIMULATION
  logic excluded4 = 1;
`else
  function automatic logic [$clog2(256)-1:0] f(input logic arg);
    f = arg + hidden;
  endfunction
  assign y = f(a);
`endif
// synthesis translate_off
  logic excluded5 = 1;
// synthesis translate_on
// synopsys translate_off
  logic excluded6 = 1;
// synopsys translate_on
// never use synopsys full_case here
task automatic t; casex (a) default: ; endcase endtask
endmodule
""")
            other = Path(tmp) / "m.vh"
            other.write_text("/* synthesis parallel_case */\nlogic q = 0;\n")
            data = sv_static_guards.run_static_guards([header, other])
            self.assertEqual(data["files_checked"], 2)
            self.assertEqual([(item["rule"], item["line"]) for item in data["findings"]], [
                ("rtl_inline_init", 3), ("impure_cont_func", 17), ("unsafe_case", 26), ("unsafe_case", 1),
                ("rtl_inline_init", 2),
            ])
            self.assertIn("hidden", data["findings"][1]["message"])

    def test_no_sources_or_no_scannable_rtl_cannot_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [sys.executable, str(CHECK_CLI), "--top", "m", "--static-only", "--out-dir", tmp]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
            source = Path(tmp) / "empty.txt"
            source.touch()
            result = subprocess.run(cmd + [str(source), "--json"], capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)["tools"]["static_guards"]["status"], "not_run")

    def test_reset_fanout_mux_widths_blackboxes_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "net.json"
            pins = "ARST SRST R RST RST_N RSTN SET CLR ALOAD".split()
            cells = {
                "ram": {"type": "SRAM_X"},
                "mux": {"type": "$mux", "parameters": {"WIDTH": 8}},
                "pmux": {"type": "$pmux", "parameters": {"WIDTH": 32, "S_WIDTH": 3}},
                "mul": {"type": "$mul", "parameters": {"A_WIDTH": 24, "B_WIDTH": 16, "Y_WIDTH": 40}},
            }
            path.write_text(json.dumps({"modules": {
                "top": {"cells": {"u": {"type": "child", "connections": {**dict.fromkeys(pins, [2]), "D": [3]}}}},
                "child": {"cells": cells},
            }}))
            self.assertEqual(netlist_qor.analyze_mapped_netlist(path, "top")["fanout_top"],
                             [{"net": "net_3", "fanout": 1}])
            qor = netlist_qor.summarize_netlist(path, "top")
            self.assertEqual([b["path"] for b in qor["blackbox_inventory"]], ["top/u/ram"])
            self.assertEqual(qor["instance_ledger"][0]["blackboxes"], 1)
            self.assertEqual([(op["a_width"], op["b_width"], op["y_width"])
                              for op in qor["operator_inventory"] if op["operation"] == "mux"],
                             [(8, 8, 8), (32, 32, 32)])
            summary = {"top": "top", "gate": {"status": "pass", "failures": []}, "qor": qor,
                       "tools": {"lint": {"status": "pass"}, "yosys": {"status": "pass"}}, "warnings": []}
            with mock.patch("builtins.print") as output:
                pre_synth_check.print_human_report(summary, path.parent)
            for snippet in ("top/u/ram (SRAM_X)", "Widest multiply: top/u", "Widest mux: top/u"):
                self.assertIn(snippet, str(output.call_args_list))

    def test_warning_priority_and_explicit_synthesis_define(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = flist_parser.Filelist([], [], ["SYNTHESIS=1"], [], [], [])
            with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "")) as run:
                pre_synth_check._run_sv2v("sv2v", inputs, [], root, root)
            self.assertEqual(run.call_args.args[0], ["sv2v", "-DSYNTHESIS=1"])
            (root / "yosys.log").write_text("Warning: Replacing memory mem with list of registers\n")
            (root / "verilator.log").write_text("%Warning-DECLFILENAME\n" * 90 +
                                               "%Warning-WIDTHTRUNC\n%Warning-UNDRIVEN\n%Warning-LATCH\n%Error-BLKSEQ\n")
            warnings = pre_synth_check.collect_warnings(root, {"tool": "verilator"}, {"status": "pass"})
            self.assertIn("Replacing memory", warnings[4])
            self.assertIn("DECLFILENAME", warnings[5])

    @unittest.skipUnless(shutil.which("tclsh"), "Tcl required")
    def test_dc_keeps_system_search_path(self) -> None:
        lines = (ROOT / "templates/syn_dc.tcl").read_text().splitlines()
        command = next(line for line in lines if line.startswith("set_app_var search_path "))
        script = ("proc set_app_var {var value} {puts $value}\n"
                  "set search_path {/dw /db}\nset search_dirs {/db /macros}\n" + command)
        result = subprocess.run(["tclsh"], input=script, text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.split(), ["/db", "/dw", "/macros"])

    def test_static_only_mode_and_missing_yosys_reports_not_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ok.sv").write_text(
                "module ok(input logic clk, a, output logic y);\n"
                "  always_ff @(posedge clk) y <= a;\n"
                "endmodule\n"
            )
            (root / "ok.f").write_text("ok.sv\n")
            r_ok = subprocess.run(
                [sys.executable, str(CHECK_CLI), "--static-only", "--top", "ok", "-f", str(root / "ok.f"),
                 "--out-dir", str(root / "out_ok")],
                text=True, capture_output=True,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
            s_ok = json.loads((root / "out_ok" / "static_summary.json").read_text())
            self.assertEqual(s_ok["mode"], "static-only")
            self.assertIsNone(s_ok["qor"])
            self.assertEqual(s_ok["tools"]["yosys"]["status"], "not_run")

            # Missing sub-reports must NEVER silently default to 0; they must fail as NOT_RUN.
            minimal_json = root / "elaborated.json"
            minimal_json.write_text(json.dumps({"modules": {"ok": {"cells": {}, "memories": {}, "ports": {}}}}))
            qor = pre_synth_check.collect_yosys_metrics(
                minimal_json,
                root / "missing_pre.json",
                root / "missing_mapped.json",
                root / "missing_word.rpt",
                root / "missing_gate.rpt",
                root / "missing_scc.rpt",
                "ok",
            )
            self.assertIsNone(qor["comb_loops"])
            self.assertIsNone(qor["word_depth"])
            self.assertIsNone(qor["gate_depth"])
            self.assertIsNone(qor["stuck_output_bits"])
            self.assertIsNone(qor["undriven_output_bits"])
            self.assertIn("scc_loops", qor["missing_reports"])
            self.assertIn("mapped_netlist", qor["missing_reports"])
            gate_fails = pre_synth_check.evaluate_structural_gate(qor, None, [])
            self.assertTrue(any("NOT_RUN" in msg for msg in gate_fails))

    def test_filelist_f_vs_F_bases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "sub"
            sub.mkdir()
            (root / "m.sv").write_text("module m_root; endmodule\n")
            (sub / "m.sv").write_text("module m_sub; endmodule\n")
            (sub / "nested.f").write_text("m.sv\n")
            (root / "low.f").write_text("-f sub/nested.f\n")
            (root / "up.f").write_text("-F sub/nested.f\n")
            self.assertEqual(flist_parser.parse_filelist(root / "low.f").files, [(root / "m.sv").resolve()])
            self.assertEqual(flist_parser.parse_filelist(root / "up.f").files, [(sub / "m.sv").resolve()])

    def test_exclusive_resource_claim_catches_accidental_overlap(self) -> None:
        qor = {"operator_inventory": [{"id": "top/m0", "operation": "multiply", "a_width": 8}]}
        res = qor_budget.check_budget(
            {"resources": {
                "r1": {"operation": "multiply", "expected": 1},
                "r2": {"operation": "multiply", "expected": 1},
            }},
            qor,
        )
        self.assertEqual(res["status"], "fail")

    def test_regression_pct_max_rejects_typos_invalid_types_and_missing_metrics(self) -> None:
        base = {"qor": {"ff_bits": 10, "gate_depth": 20}}
        cur = {"ff_bits": 11, "gate_depth": None}

        # Missing constrained metric must fail regression check, never pass silently.
        r_miss = qor_budget.compare_baseline(base, cur, {"limits": {"regression_pct_max": {"gate_depth": 5.0}}})
        self.assertEqual(r_miss["status"], "fail")
        self.assertTrue(r_miss["failures"])

        # Misspelled metric name must fail both shape check and compare_baseline.
        typo_budget = {"limits": {"regression_pct_max": {"ff_bit_typo": 5.0}}}
        self.assertEqual(qor_budget.check_budget(typo_budget, {"ff_bits": 10})["status"], "fail")
        self.assertEqual(qor_budget.compare_baseline(base, {"ff_bits": 10}, typo_budget)["status"], "fail")

        # Non-numeric threshold or null limit must fail shape check.
        bad_type = {"limits": {"regression_pct_max": {"ff_bits": "not-a-number"}}}
        self.assertEqual(qor_budget.check_budget(bad_type, {"ff_bits": 10})["status"], "fail")
        self.assertEqual(qor_budget.compare_baseline(base, {"ff_bits": 10}, bad_type)["status"], "fail")
        self.assertEqual(qor_budget.check_budget({"limits": {"comb_loops_max": None}}, {"comb_loops": 0})["status"], "fail")

    def test_pre_synth_check_runs_without_pyyaml_when_no_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "m.sv").write_text(
                "module m(input logic clk, a_i, output logic y_o);\n"
                "  always_ff @(posedge clk) y_o <= a_i;\n"
                "endmodule\n"
            )
            (root / "rtl.f").write_text("m.sv\n")
            run_check = "0"
            if shutil.which("yosys"):
                run_check = "1"
            code = (
                "import sys\n"
                "sys.modules['yaml'] = None\n"
                f"sys.path.insert(0, {str(RTL_CHECK_DIR)!r})\n"
                "import pre_synth_check, qor_budget\n"
                "cmp_res = qor_budget.compare_baseline({'qor': {'ff_bits': 1}}, {'ff_bits': 1})\n"
                "assert cmp_res['status'] == 'pass'\n"
                f"if {run_check!r} == '1':\n"
                f"    sys.argv = ['pre_synth_check.py', '--top', 'm', '-f', {str(root / 'rtl.f')!r}, '--out-dir', {str(root / 'out')!r}]\n"
                "    rc = pre_synth_check.main()\n"
                "    assert rc == 0, rc\n"
            )
            proc = subprocess.run([sys.executable, "-c", code], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_static_guards_catch_rtl_inline_init_and_unsafe_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "traps.sv"
            bad.write_text(
                "module traps(input logic [1:0] sel, input logic [7:0] a, b, output logic [7:0] y);\n"
                "  logic [7:0] sum = a + b;\n"
                "  always_comb begin\n"
                "    casex (sel) // synopsys full_case\n"
                "      2'b1?: y = sum;\n"
                "      default: y = '0;\n"
                "    endcase\n"
                "  end\n"
                "`ifndef SYNTHESIS\n"
                "  logic sim_only = 1'b0;\n"
                "`endif\n"
                "endmodule\n"
            )
            findings = sv_static_guards.check_file(bad, root)
            rules = [f["rule"] for f in findings]
            self.assertIn("rtl_inline_init", rules)
            self.assertEqual(rules.count("unsafe_case"), 2)
            self.assertFalse(any("sim_only" in f["message"] for f in findings))


if __name__ == "__main__":
    unittest.main()
