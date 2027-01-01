# Digital IC Suite

[简体中文](README_zh.md) · [Skill instructions](SKILL.md)

Design synthesizable RTL, exercise changed behavior early and measure the current
mapped design when the task calls for it. Keep existing project checks and constraints.

## Start with a small functional test

From the repository root, run the self-checking ALU with Verilator and a C++ toolchain.

```bash
(
  set -eu
  cd examples/tiny_alu_pipe
  build=$(mktemp -d "${TMPDIR:-/tmp}/alu.XXXXXXXX")
  verilator --binary --timing --assert --top-module tb_alu -f rtl.f tb_alu.sv --Mdir "$build"
  "$build/Vtb_alu"
)
```

Look for `PASS: aligned addends case=alu cycles=6 operations=2`. For a complete
signed datapath with a Python golden model, use [the dot-product example](examples/dot4_accel/README.md).

| Need | Entry |
| --- | --- |
| Arithmetic, SRAM, pipelines, handshakes, AXI, CDC or focused verification | [RTL guide](references/rtl-and-verification.md) |
| Open throughput, bandwidth or dataflow decision | [Architecture guide](references/system-architecture.md) |
| Optional source scan, Yosys diagnostics or budget | [Structural checks](rtl_check/scripts/pre_synth_check.py) |
| Fresh RTL → DC → native GLS-SAIF → energy, resource planning or LEC | [Commercial flow](references/commercial-eda.md) |
| Existing DC, VCS, SAIF or Formality reports | [Offline auditor](eda_runner/scripts/audit_eda.py) |

## Commercial entry

On the configured Linux EDA server, set `DC_LIB_DB` and `CELL_V` to matching library
and model paths. Use a fresh `RUN` directory. Choose concurrency to fit the licenses.

```bash
python3 -B eda_runner/scripts/run_ppa.py examples/dot4_accel/ppa.json --plan --jobs 2
python3 -B eda_runner/scripts/run_ppa.py examples/dot4_accel/ppa.json --out "$RUN" --jobs 2
```

Use `--stage dc` for synthesis only after the functional checks. Energy uses the
mapped view and native SAIF. No automatic VCD conversion. This is a front-end
estimate. Physical signoff requires the project's implementation flow.

## Suite regression

Install the Python dependencies in [requirements.txt](requirements.txt). With Verilator,
Yosys, Icarus Verilog, Tcl and tcsh available, run `python3 -B -m unittest discover -s tests -v`.
Check skipped items for optional tools. No licensed libraries are bundled.
