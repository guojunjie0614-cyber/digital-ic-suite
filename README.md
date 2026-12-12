# Digital IC Suite

[中文文档](README_zh.md)

A focused **pure digital IC front-end engineering skill** for AI coding agents
(Codex, Claude Code, Antigravity, Cursor). Built around machine-verifiable gates
rather than long style essays: **anti-mediocrity macro-architecture DSE ->
slice-by-slice RTL & independent verification -> <=1s local hardware ledger ->
offline commercial DC/VCS-SAIF/LEC auditing**.

## What It Covers (Pure Front-End Scope)

- **Macro-Architecture DSE ([`references/system-architecture.md`](references/system-architecture.md))**:
  Quantify the textbook baseline first in a minimal analytical model to expose the
  dominant physical bottleneck(s) (memory movement, wide-shallow SRAM periphery,
  redundant work), apply orthogonal architectural levers, compare structurally distinct
  feasible candidates on the same cost model, and red-team hidden mux/control overhead
  and bit-exact accuracy before RTL.
- **Microarchitecture, RTL, Verification, Formal & Basic CDC ([`references/rtl-and-verification.md`](references/rtl-and-verification.md))**:
  Explicit Change Contracts, shortest 2-transaction cycle tables when cycle semantics
  change, boundary-driven partitioning + OOC early elaboration, SSOT small generators,
  fail-first spec golden checkers (Python/Cocotb or existing SV), ZipCPU formal with
  trigger-precondition `cover`, and verified cross-tool SV rules.
- **Local Hardware Eyes (`rtl_check/scripts/pre_synth_check.py`)**:
  - `--static-only` (raw source scan): blocks cross-tool SV traps (impure continuous-assignment
    functions per IEEE 1800 §10.3, RTL inline `logic x = expr`, `casex`/`full_case`).
  - Default elaboration mode (accepts `-f rtl.f` or direct source file(s), no budget YAML required):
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

### 1. Run Local Fast Static Guard & Structural Hardware Ledger

```bash
# Fast source-only static guard on every RTL edit
python3 -B rtl_check/scripts/pre_synth_check.py \
  --static-only --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --out-dir /tmp/tiny_alu_static

# Full lint + Yosys elaboration + hardware ledger (with or without --budget)
python3 -B rtl_check/scripts/pre_synth_check.py \
  --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --budget examples/tiny_alu_pipe/qor_budget.yaml \
  --out-dir /tmp/tiny_alu_check
```

### 2. Audit Commercial Front-End Logs Offline

```bash
# Synopsys DC (preflight or full compile)
python3 -B eda_runner/scripts/audit_eda.py dc \
  --log dc.log --reports-dir reports --expect-icg --expect-macro "SRAM_*=6"

# VCS simulation + fresh SAIF check
python3 -B eda_runner/scripts/audit_eda.py vcs \
  --log sim.log --case CASE0 --saif out/activity.saif --exit-code 0

# SAIF annotation coverage, energy-per-op, and A/B comparability
python3 -B eda_runner/scripts/audit_eda.py saif \
  --report reports_power/report_saif.rpt --power-report reports_power/power.rpt \
  --case CASE0 --instance tb/dut --window full --cycles 100000 --period-ns 10.0

# Formality LEC
python3 -B eda_runner/scripts/audit_eda.py lec \
  --log reports/lec_status.rpt --allow-blackbox "SRAM_*"
```

### 3. On-Demand Remote EDA Server Binding (Optional)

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
│   ├── syn_dc.tcl                     # Two-stage DC preflight + compile_ultra template
│   ├── power_saif_dc.tcl              # Dual-flow RTL-SAIF / VCD->SAIF power template
│   ├── lec_fm.tcl                     # Formality RTL-vs-netlist LEC template
│   └── eda_tools.example.yaml         # Example externalized EDA config
├── examples/tiny_alu_pipe/            # CI-verified runnable example + budget reference
└── tests/                             # Unit, integration, negative-replay, privacy tests
```

## Verification

```bash
python3 -B -m unittest discover -s tests -v
```
