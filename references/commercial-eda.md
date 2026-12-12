# Commercial Front-End EDA Flows & On-Demand Server Onboarding

Pure front-end commercial scope: **Synopsys DC synthesis (preflight + compile),
VCS simulation + SAIF/VCD power analysis, and Formality LEC**. Out of scope: DFT/ATPG/MBIST,
UPF multi-voltage implementation, PrimeTime multi-corner physical signoff, and P&R handoff.

---

## 1. Two-Stage DC Front-End Flow & Offline Auditing

### 1.1 Preflight Before Compile (`DC_PREFLIGHT_ONLY=1`)
Before spending minutes on `compile_ultra`, run [`templates/syn_dc.tcl`](../templates/syn_dc.tcl)
with `DC_PREFLIGHT_ONLY=1` (or the repository's own preflight target) to execute
`analyze -> elaborate -> link -> uniquify -> SDC -> check_design_pre -> references_pre -> check_timing_pre`.
Audit immediately with `audit_eda.py dc --preflight-only`:
```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" dc \
  --log dc_preflight.log --reports-dir reports --preflight-only \
  --expect-macro "SRAM_*=6"
```
Fix unresolved links, missing clocks, unconstrained endpoints, or unbound Foundry SRAM
macros before compiling.

### 1.2 Full Compile Audit (Kill Silent DC Traps)
Never accept exit code `0` or high reported ICG % at face value:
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
Always audit the actual log and freshness of generated activity dumps:
```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" vcs \
  --log sim.log --case PRN6 --saif out/activity.saif --exit-code "$VCS_RC"
```

### 2.2 Dual-Flow SAIF Power & Comparability Guard
Use [`templates/power_saif_dc.tcl`](../templates/power_saif_dc.tcl) on a `.ddc` compiled
with `saif_map -start`:
- **VCD -> `vcd2saif`** gives higher internal-net annotation coverage and is preferred for
  final A/B power claims; **native VCS RTL-SAIF** is faster for screening and cross-checking.
- **Never compare power across mismatched tuples** (different workload/case, capture window,
  clock period, DUT instance path, or wildly different pin annotation coverage).
- Whenever a refactor changes workload cycle count/latency, report **energy per operation**
  (`Energy = Power * Cycles * Period`) alongside average power.

```bash
python3 -B "<suite>/eda_runner/scripts/audit_eda.py" saif \
  --report reports_power/report_saif_case.rpt \
  --power-report reports_power/power_case.rpt \
  --case PRN6 --instance tb_top/dut --window full_acq \
  --cycles 105028 --period-ns 10.0 \
  --compare-json baseline_saif_audit.json
```
Status `INCOMPARABLE` (exit `2`) blocks misleading A/B claims while still showing raw power.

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
