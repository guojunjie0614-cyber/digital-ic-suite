"""Behavioral tests for the portable arithmetic, storage and measurement assets."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples/dot4_accel"


@unittest.skipUnless(shutil.which("verilator"), "Verilator required")
class Dot4Tests(unittest.TestCase):
    def build(self, work, name, sources):
        cmd = ["verilator", "--binary", "--timing", "--timescale", "1ns/1ps",
               "-Wall", "-Wno-DECLFILENAME", "--top-module", name, "--Mdir", str(work / "obj"), *sources]
        p = subprocess.run(cmd, cwd=PROJECT, text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout[-600:])
        return work / "obj" / ("V" + name)

    def test_stalled_and_back_to_back_against_python(self):
        cfg = json.loads((PROJECT / "ppa.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, "-B", PROJECT / "golden.py"], cwd=work, check=True, capture_output=True)
            sim = self.build(work, cfg["tb"], ["-f", cfg["rtl"], *cfg["tb_sources"]])
            for case in cfg["cases"]:
                name, cycles = case["name"], case["cycles"]
                cmd = [sim, f"+CASE={name}", f"+DATA_DIR={work}"]
                p = subprocess.run(cmd, cwd=work, text=True, capture_output=True)
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn(f"PASS case={name} cycles={cycles} operations=64", p.stdout)
                self.assertIn(f"SRAMOBS weights {cycles * 10000} 0 0 64 9 {cycles} {cycles - 73} 0", p.stdout)
            # Corrupt one valid golden output. A scoreboard blind to data must fail this test.
            stimulus = work / "sparse.txt"
            rows = stimulus.read_text().splitlines()
            idx = next(i for i, line in enumerate(rows[1:], 1) if line.split()[6] == "1")
            rows[idx] = rows[idx][:-2] + f"{int(rows[idx][-2:], 16) ^ 1:02x}"
            stimulus.write_text("\n".join(rows) + "\n")
            p = subprocess.run([sim, "+CASE=sparse", f"+DATA_DIR={work}"], cwd=work, text=True, capture_output=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("result=", p.stdout + p.stderr)

    def test_rounding_all_inputs_and_sleep_residency(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            tb = work / "tb_assets.sv"
            tb.write_text("""
module tb_assets;
  logic signed [17:0] x;
  logic signed [7:0] y0, y1, y4;
  logic sampling, clk, sleep, shutdown;
  fixed_rne_sat #(.SHIFT(0)) r0 (x, y0);
  fixed_rne_sat #(.SHIFT(1)) r1 (x, y1);
  fixed_rne_sat #(.SHIFT(4)) r4 (x, y4);
  sram_activity m (sampling, clk, 1'b0, 1'b0, sleep, shutdown);
  function automatic logic signed [7:0] expected(input integer value, divisor);
    integer magnitude, q, twice_rem;
    magnitude = value < 0 ? -value : value;
    q = magnitude / divisor;
    twice_rem = 2 * (magnitude % divisor);
    if (twice_rem > divisor || (twice_rem == divisor && q[0])) q++;
    if (value < 0) q = -q;
    if (q < -128) q = -128;
    if (q > 127) q = 127;
    return 8'(q);
  endfunction
  initial begin
    sampling = 0; clk = 0; sleep = 0; shutdown = 0; x = 0;
    #1; sampling = 1;
    #2; clk = 1;
    #2; clk = 0;
    #1; sleep = 1;
    #3; shutdown = 1;
    #2; sampling = 0;
    for (int i = -131072; i < 131072; i++) begin
      x = 18'(i);
      #1;
      if (y0 !== expected(i, 1) || y1 !== expected(i, 2) || y4 !== expected(i, 16))
        $fatal(1, "rounding at %0d", i);
    end
    $display("PASS 262144 signed inputs");
    $finish;
  end
endmodule
""")
            sim = self.build(work, "tb_assets", ["../../templates/fixed_rne_sat.sv",
                                                   "../../templates/sram_activity.sv", str(tb)])
            p = subprocess.run([sim], cwd=work, text=True, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("SRAMOBS weights 5000 3000 2000 0 0 1 1 0", p.stdout)
            self.assertIn("PASS 262144 signed inputs", p.stdout)


if __name__ == "__main__":
    unittest.main()
