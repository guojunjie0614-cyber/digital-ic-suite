# Commercial Front-End EDA Flows & On-Demand Server Onboarding

Pure front-end commercial scope: **Synopsys DC synthesis (preflight + compile),
VCS simulation + SAIF/VCD power analysis, and Formality LEC**. Out of scope: DFT/ATPG/MBIST,
UPF multi-voltage implementation, PrimeTime multi-corner physical signoff, and P&R handoff.

---

## 1. DC synthesis and report checks

### 1.1 Check the active setup once
Use the project entrypoint. For a fresh build, elaborate the current RTL with its real
defines and libraries, link, apply the SDC, and check clocks, endpoints and expected
macro counts before optimization. Prefer one DC session when the project enforces
these checks before `compile_ultra`. Stop on missing clocks, broken links or wrong
bindings. Do not automatically run full-top Yosys or a second DC elaboration.

Use a standalone preflight for new or changed technology, uncertain constraints or
macro integration, a previous setup failure, or a flow that cannot reject bad setup
inline. Honor explicit project requirements. The [DC template](../templates/syn_dc.tcl)
checks for clocks, design and timing diagnostics, and required macro counts in the
same session. Supply the expected reference patterns as a Tcl list, for example
`DC_EXPECT_MACROS='SRAM_* 6 ROM_* 1'`. Check technology-specific rules separately.
Set `DC_PREFLIGHT_ONLY=1` to stop and inspect them when separate validation is needed.
For example, with six expected SRAM instances:

```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" dc \
  --log dc_preflight.log --reports-dir reports --preflight-only \
  --expect-macro "SRAM_*=6"
```

### 1.2 Check final results
Read the tool diagnostics and final reports. Use project checks that cover the required
evidence or the applicable `audit_eda.py` mode below. Do not repeat a completed audit.
Keep setup, hold and electrical violations separate. Report missing or failed checks.
- **`PWR-191` / `PWR-132`**: DC silently ignored or failed `set_clock_gating_style` even
  if the final netlist still reports 90%+ gated registers. `audit_eda.py dc` flags this as **FAIL**.
- **`TIM-134`**: High-fanout clock-gating / net delay estimation warning; tighten
  `-max_fanout` or inspect the exact net/stage.
- **Foundry macro binding**: verify compiled `.db` macros actually linked via
  `--expect-macro "GLOB=N"` against `report_reference` (Yosys cannot prove macro link).
- **WNS / DRV / Latches**: check zero setup violation (`report_qor`), zero DRV
  (`max_transition`/`max_capacitance`/`max_fanout` in `constraints.rpt`), and zero
  unexpected synthesized latches (`latches.rpt`).

```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" dc \
  --log dc.log --reports-dir reports --expect-icg --expect-macro "SRAM_*=6"
```

---

## 2. VCS Simulation & Same-Tuple SAIF / VCD Power Flow

### 2.1 VCS Audit (Never Trust `rc=0`)
VCS can exit with status `0` even after `$fatal`, assertion failure, or early truncation.
Audit the log and any required activity output in the same run. Omit `--saif` for a functional test without activity capture.
Print the exact workload name on the PASS line. For multi-case logs, bind
`--pass-pattern` to the final per-case summary if the bench prints intermediate PASS lines.
```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" vcs \
  --log sim.log --case PRN6 --saif out/activity.saif --exit-code "$VCS_RC"
```

### 2.2 Gate-level energy measurement
- For a cold run, generate the mapped netlist and DDC together from this RTL. Compile
  the gate simulator once per distinct design and configuration in this run. Start
  independent workloads when their design is ready. Run long cases first and limit
  concurrency to available CPU, memory, storage bandwidth and licenses.
- Use native VCS backward SAIF from the mapped DUT. Enable internal net monitoring with
  `$set_gate_level_monitoring("on")`, set the DUT scope with `$set_toggle_region` and bracket the
  specified window with `$toggle_start` and `$toggle_stop`. Report the same scope with
  `$toggle_report`. Confirm the time unit and duration match the measured cycles.
  Preserve the specified initialization and delay model. Reject ignored initialization
  targets. Collect SRAM edge counts and sleep durations online if required.
  For a VCS flow with cell-specific initialization, try `-debug_access+line` with
  `-debug_region=cell+lib` if the project has validated it. Removing all visibility
  can invalidate module-specific initialization. Check for `VICSE` before long runs.
- For a new simulator configuration, validate a representative case against the
  established reference. Check functional results, cycles, scope, direct pin/net/port
  coverage and relevant macro activity. Inspect unmapped names. Use VCD conversion
  for diagnosis or when native capture fails qualification. Keep RTL-SAIF for synthesis
  guidance or an explicitly requested RTL estimate. Label its source separately.
- Reload the matching DDC, link and check macros, reset activity and check the result
  of `read_saif` with the recorded DUT path. Collect `report_saif` and `report_power`.
  The [power template](../templates/power_saif_dc.tcl) reads mapped names by default.
  Set `POWER_ACTIVITY=rtl` explicitly for existing RTL-SAIF inputs. Use a fresh report
  directory for each independent run.
- Compare the same workload, window definition, corner, clock and annotation quality.
  Compute energy per operation from power × measured cycles × period divided by the
  number of completed operations. Report cycle changes and any separately modeled energy.

```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" saif \
  --report reports_power/report_saif_PRN6.rpt \
  --power-report reports_power/power_PRN6.rpt \
  --case PRN6 --instance tb_top/dut --window full_acq \
  --min-port-pct 100 --min-pin-pct 100 --min-net-pct 100 \
  --cycles 105028 --period-ns 10.0 \
  --compare-json baseline_saif_audit.json
```
The example requires full direct coverage for all three object types. Use the validated
project thresholds. Compare the same metric on both sides, and verify the activity
duration independently of the cycle argument. The audit computes energy for the entire
window. Omit `--compare-json` for one run. `INCOMPARABLE` blocks an A/B claim.

### 2.3 Small end-to-end example

Use [tb_alu.sv](../examples/tiny_alu_pipe/tb_alu.sv) for both the RTL test and the
mapped example. After the RTL test passes, synthesize `tiny_alu_pipe` with
`clk_i`, `rst_ni` and a 10 ns clock using the project library and constraints.
Define `SYNTHESIS` for DC and keep the testbench out of the synthesis filelist.
In an isolated run directory, set `SUITE` to this skill directory and `CELL_V`
to the matching cell models. The following commands assume the DC template outputs.

```bash
set -eu
export DC_DDC="$PWD/out/tiny_alu_pipe_syn.ddc"
export POWER_ACTIVITY=gls POWER_CASE=alu SAIF_INSTANCE=tb_alu/dut
export POWER_SAIF="$PWD/alu.saif"
vcs -full64 -sverilog -timescale=1ns/1ps +define+GLS_SAIF \
  -debug_access+line -debug_region=cell+lib -v "$CELL_V" \
  out/tiny_alu_pipe_syn.v "$SUITE/examples/tiny_alu_pipe/tb_alu.sv" -top tb_alu -o simv
./simv "+SAIF_OUT=$POWER_SAIF" > sim.log 2>&1
python3 -B "$SUITE/eda_runner/scripts/audit_eda.py" vcs \
  --log sim.log --case "aligned addends" --saif "$POWER_SAIF" --exit-code 0
dc_shell -f "$SUITE/templates/power_saif_dc.tcl" </dev/null > power.log 2>&1
grep -Fx "POWER_DONE alu (gls)" power.log
python3 -B "$SUITE/eda_runner/scripts/audit_eda.py" saif \
  --report reports_power/report_saif_alu.rpt --power-report reports_power/power_alu.rpt \
  --case alu --instance "$SAIF_INSTANCE" --window after_reset --cycles 6 --period-ns 10 \
  --min-port-pct 100 --min-pin-pct 100 --min-net-pct 100
```

Check for 60,000 ps after reset, 12 clock transitions, two accepted outputs and an
empty pipeline at the end. Use the project's model flags, including required delays.
Keep the same `DC_LIB_DB` as synthesis.

---

## 3. Front-End Formality LEC (`RTL vs. Synthesized Netlist`)

Use [`templates/lec_fm.tcl`](../templates/lec_fm.tcl) with DC's `.svf` guidance to prove
the synthesized netlist matches **the current golden RTL** (do not feed unrelated revisions):
- Constrain only explicit project functional constants via `FM_CONST_ZERO_PINS` (never
  auto-tie guessed pin names).
- Audit the result with `audit_eda.py lec` to verify explicit `Verification SUCCEEDED`,
  `Passing > 0`, `Failing == 0`, `Aborted == 0`, `Unverified == 0`, and only approved
  black-boxed SRAM wrappers:
```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" lec \
  --log reports/lec_status.rpt --allow-blackbox "SRAM_*"
```

---

## 4. On-Demand Remote Server Access (`eda_runner/` & `eda_setup.py`)

If the project already defines its own SSH/jump-host helper and EDA scripts, reuse them
directly. Otherwise use `eda_runner/` (externalized config at
`~/.config/digital-ic-suite/tools.yaml` or `tools.d/*.yaml`; never store private IPs or
paths inside the skill or git repo).

### 4.1 Check Status Only When Commercial EDA Is Needed
```bash
python3 -B "<suite>/eda_runner/scripts/eda_setup.py" status
```
- `configured`: run preflight/jobs directly (`eda_preflight.py`, `eda_job.sh`, `eda_exec.sh`).
- `pending`: ask the user once for their EDA server address (SSH alias/host or local helper
  command, port/jump host if any, or local-only), then run `eda_setup.py init` or `skip`.
- `local-only`: stay local unless the user asks to bind a server now.
- `error`: report the config error verbatim and ask how to fix it.

### 4.2 Bind a Server (SSH or Helper Command) & Run Isolated Jobs
```bash
# SSH transport (key-based auth; never prompt for or store passwords)
python3 -B "<suite>/eda_runner/scripts/eda_setup.py" init \
  --target eda-main --host eda-host --license synopsys=27000@lic-host

# Or local helper connector (e.g. jump-host / bastion script)
python3 -B "<suite>/eda_runner/scripts/eda_setup.py" init \
  --target eda-main --command "/path/to/connect.sh --cmd"

# Record local-only choice so future commercial prompts stop asking
python3 -B "<suite>/eda_runner/scripts/eda_setup.py" skip --reason "local-only workflow"
```

Run commercial jobs cleanly (`sync` automatically excludes `.git`, `.DS_Store`, `__pycache__`;
if preflight/SSH/license returns `rc=20`, stop and report the infrastructure block — never
modify RTL or constraints to work around environment failures):
```bash
EDA="<suite>/eda_runner/scripts"
python3 -B "$EDA/eda_preflight.py" syn-dc --level probe
bash "$EDA/eda_job.sh" init <job> --reuse
bash "$EDA/eda_job.sh" sync <job> ./rtl src
bash "$EDA/eda_job.sh" run <job> syn-dc --cmd 'cd "$EDA_JOB_DIR" && DC_FILELIST=src/rtl/rtl.f "$EDA_TOOL_BIN" -64bit -f src/rtl/run.tcl'
bash "$EDA/eda_job.sh" fetch <job> ./results reports
```
Template reference: [`templates/eda_tools.example.yaml`](../templates/eda_tools.example.yaml).
