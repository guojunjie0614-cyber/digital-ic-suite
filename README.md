# Digital IC Suite

[中文文档](README_zh.md)

Use the existing project flow to write synthesizable RTL and check the behavior that
changed. Start with the smallest relevant self-checking target. Add structural analysis,
formal or commercial EDA only when the task calls for it. See [SKILL.md](SKILL.md)
for the decision criteria. Project-required checks still apply.

## What It Covers (Pure Front-End Scope)

- **Macro-Architecture DSE ([`references/system-architecture.md`](references/system-architecture.md))**:
  For new architectures and major redesigns, compare throughput, memory bandwidth,
  area and energy under the same constraints. Check feasibility and numeric accuracy
  before committing to an implementation.
- **Microarchitecture, RTL, Verification, Formal & Basic CDC ([`references/rtl-and-verification.md`](references/rtl-and-verification.md))**:
  Keep state ownership, widths, latency and memory ports explicit. Test the affected
  cases against an independent reference. Use cycle tables to clarify ambiguous timing
  and focused formal checks for unresolved control risks.
- **Optional structural analysis (`rtl_check/scripts/pre_synth_check.py`)**:
  - `--static-only` (raw source scan): blocks cross-tool SV traps (impure continuous-assignment
    functions per IEEE 1800 §10.3, RTL inline `logic x = expr`, `casex`/`full_case`).
  - Full diagnostic mode (accepts `-f rtl.f` or direct source file(s), no budget YAML required):
    Verilator/iverilog lint + Yosys elaboration with **default hard-fail** on combinational loops
    (SCC), Yosys check problems (conflicting drivers, internal undriven nets), undriven outputs,
    unwaived latches, and missing sub-reports (`NOT_RUN`, never `0`), plus a **per-instance
    hardware ledger** (`FF (Reset)`, `Latch`, `MemBits`, `Mul`, `Shift`, `MuxBits`), logical
    memory `R/W` ports, black boxes, and widest multiplier/mux hotspots.
- **Offline Commercial Front-End Auditor (`eda_runner/scripts/audit_eda.py`) & Remote Runner ([`references/commercial-eda.md`](references/commercial-eda.md))**:
  Deterministic offline checks (`dc`, `vcs`, `saif`, `lec`) enforcing verdict precedence
  `FAIL > NOT_RUN > INCOMPARABLE > PASS`: catches `PWR-191`/`PWR-132`, `TIM-134`,
  unbound Foundry SRAM macros, missing stage evidence, VCS `rc=0 + $fatal`/stale SAIF,
  incomparable SAIF coverage/tuples, and Formality missing counts or unapproved black-boxes.

> Out of scope by design: DFT scan/ATPG/MBIST, UPF multi-voltage implementation,
> PrimeTime multi-corner physical signoff, and P&R handoff packaging.

## Quick Start

### 1. Start with a self-checking RTL simulation

From the repo root, check back-to-back requests, carry, stall recovery and drain.
This example needs only Verilator and its build dependencies.

```bash
(
  set -eu
  cd examples/tiny_alu_pipe
  build=$(mktemp -d "${TMPDIR:-/tmp}/alu.XXXXXXXX")
  verilator --binary --timing --assert --top-module tb_alu -f rtl.f tb_alu.sv --Mdir "$build"
  "$build/Vtb_alu"
)
```

Look for `PASS: aligned addends`. Proceed to [commercial acceptance](references/commercial-eda.md) only for requested synthesis or power results.

### 2. Optional diagnostics for a specific RTL question

```bash
# For a suspected source-level portability issue
python3 -B rtl_check/scripts/pre_synth_check.py \
  --static-only --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --out-dir /tmp/tiny_alu_static

# For a structural audit or resource budget, run this command on its own
python3 -B rtl_check/scripts/pre_synth_check.py \
  --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --budget examples/tiny_alu_pipe/qor_budget.yaml \
  --out-dir /tmp/tiny_alu_check
```

### 3. Audit Commercial Front-End Logs Offline

Use inline DC checks when they enforce the required setup before optimization.
Use validated native GLS-SAIF for energy. The power template now defaults to mapped
activity. Set `POWER_ACTIVITY=rtl` for RTL-SAIF inputs. See [commercial EDA](references/commercial-eda.md)
for separate preflight, activity capture and diagnostics.

```bash
# Synopsys DC (preflight or full compile)
python3 -B eda_runner/scripts/audit_eda.py dc \
  --log dc.log --reports-dir reports --expect-icg --expect-macro "SRAM_*=6"

# VCS simulation + fresh SAIF check
python3 -B eda_runner/scripts/audit_eda.py vcs \
  --log sim.log --case CASE0 --saif out/activity.saif --exit-code 0

# SAIF annotation coverage, energy-per-op, and A/B comparability
python3 -B eda_runner/scripts/audit_eda.py saif \
  --report reports_power/report_saif_CASE0.rpt --power-report reports_power/power_CASE0.rpt \
  --min-port-pct 100 --min-pin-pct 100 --min-net-pct 100 \
  --case CASE0 --instance tb/dut --window full --cycles 100000 --period-ns 10.0

# Formality LEC
python3 -B eda_runner/scripts/audit_eda.py lec \
  --log reports/lec_status.rpt --allow-blackbox "SRAM_*"
```

### 4. On-Demand Remote EDA Server Binding (Optional)

Server credentials and paths live strictly outside the repo under
`~/.config/digital-ic-suite/tools.yaml` (or `tools.d/*.yaml`, mode `0600`):

```bash
python3 -B eda_runner/scripts/eda_setup.py status
python3 -B eda_runner/scripts/eda_setup.py init --target eda-main --host eda-host
# Or mark local-only:
python3 -B eda_runner/scripts/eda_setup.py skip --reason "local-only"
```

## Repository Layout

```text
digital-ic-suite/
├── SKILL.md                           # Concise pure front-end router & gate contract
├── agents/openai.yaml                 # Agent UI metadata
├── references/
│   ├── system-architecture.md         # 5-step anti-mediocrity macro-architecture DSE
│   ├── rtl-and-verification.md        # Microarch, SV traps, DV/Formal, basic CDC, QoR
│   └── commercial-eda.md              # Front-end DC/VCS-SAIF/LEC & on-demand onboarding
├── rtl_check/scripts/
│   ├── pre_synth_check.py             # --static-only + full structural gate & ledger
│   ├── sv_static_guards.py            # Cross-tool SV anti-pattern scanner
│   ├── netlist_qor.py                 # Per-instance FF/reset-FF/op/mem QoR extractor
│   ├── qor_budget.py                  # Structural & regression budget evaluator
│   └── flist_parser.py                # VCS-style filelist parser
├── eda_runner/scripts/
│   ├── audit_eda.py                   # Offline commercial verdict: dc | vcs | saif | lec
│   ├── eda_env.py                     # Externalized config & remote wrapper builder
│   ├── eda_preflight.py               # Remote tool/license readiness check
│   ├── eda_setup.py                   # On-demand server discovery & onboarding wizard
│   ├── eda_exec.sh                    # Single-command remote execution
│   └── eda_job.sh                     # Atomic remote job init/sync/run/fetch
├── templates/
│   ├── prim_cells.sv                  # Verified 2-slot skid buf, 1-bit CDC sync, SRAM wrap
│   ├── syn_dc.tcl                     # DC with inline checks and optional preflight
│   ├── power_saif_dc.tcl              # Mapped GLS-SAIF and RTL activity reader
│   ├── lec_fm.tcl                     # Formality RTL-vs-netlist LEC template
│   └── eda_tools.example.yaml         # Example externalized EDA config
├── examples/tiny_alu_pipe/            # CI-verified runnable example + budget reference
└── tests/                             # Unit, integration, negative-replay, privacy tests
```

## Verification

```bash
python3 -B -m unittest discover -s tests -v
```
