---
name: digital-ic-suite
description: >
  Pure digital IC front-end engineering: macro-architecture DSE, microarchitecture,
  synthesizable Verilog/SystemVerilog RTL, cross-tool static/elaboration gates,
  simulation & formal verification, basic CDC, DC front-end synthesis, VCS/SAIF
  power analysis, and Formality LEC. Use for 芯片/IP 宏观架构设计、数字 IC 前端
  RTL 设计与重构、既有 RTL 体检与优化、验证/Formal、面积功耗时序 PPA 优化、综合与功耗分析.
---

# Digital IC Suite (Front-End)

Locate existing specs, RTL filelists, regression scripts, and EDA entrypoints first;
reuse them instead of inventing parallel flows. `<suite>` is the directory containing
this `SKILL.md`. Pick the matching entry below and advance on machine-checked evidence.

## Macro-Architecture Design (0->1 IP or Major Re-Architecture)
- Build a minimal reproducible analytical model of the textbook baseline first to expose
  the dominant physical bottleneck(s), then compare structurally distinct candidates using
  orthogonal hardware levers before touching RTL.
- Red-team hidden mux/control/port-peak overhead and verify bit-exact accuracy on a
  spec-derived golden model before locking the architecture. Read [`references/system-architecture.md`](references/system-architecture.md).

## New Module (Greenfield Block)
- Lock ports, legal inputs, and observable outcomes; write a minimal 2-transaction cycle
  table whenever handshake, latency, shared-port, or stall semantics change.
- Prove new checkers fail red first on a deliberate bad response (dropped/duplicated beat
  or wrong rounding tie), then connect RTL.
- Implement and elaborate the highest-risk slice first; partition by state ownership and
  verifiable hardware boundaries (not arbitrary line counts).
- Generate repetitive CSR/LUT/bank-wrapper RTL from one authoritative data source with a
  small script, and verify generated output independently.

## Existing RTL Audit & PPA Optimization
- Read interfaces and dataflow first, preserve existing behavior by default, and lock the
  Change Contract (bit-exact vs. cycle-reordered vs. algorithmic change) before editing.
- Reuse the project's `-f` filelist — or pass source file(s) directly to `pre_synth_check.py`
  without a budget YAML — to inspect the hardware ledger before proposing changes.
- Prioritize high-leverage hardware smells: unnecessary datapath resets, broken memory
  inference or exploded read/write ports, oversized multipliers/mux trees, high non-clk/rst
  control fanout, and pipeline data-alignment bugs.
- Report only the top actionable findings with source location, hardware cost, minimal edit,
  and how to prove behavior stayed intact; verify cross-boundary PPA on same-tuple runs.

## Local Bug Fix
- Reproduce the first failing cycle/output before editing, fix directly, and rerun.
- Run structural elaboration whenever cycle semantics, state, widths, or storage topology changed.

## Commercial Front-End Synthesis, Power & LEC
- Load [`references/commercial-eda.md`](references/commercial-eda.md) only when running
  or auditing commercial DC/VCS-SAIF/Formality flows.
- Reuse project libraries, SDC, and scripts; run DC preflight (`DC_PREFLIGHT_ONLY=1`)
  before `compile_ultra`, and verdict every commercial run with
  `eda_runner/scripts/audit_eda.py dc|vcs|saif|lec` (never trust exit code `0` alone).

## Gate Rules
- Fast RTL edit check: run `rtl_check/scripts/pre_synth_check.py --static-only` (raw source
  scan without macro/ifdef expansion; does not overwrite the full QoR baseline).
- Structural edits / RTL audits: run full `pre_synth_check.py` (`-f rtl.f` or direct source
  files; blocks SCC, Yosys check problems/multi-drivers/undriven nets, unwaived latches,
  missing reports, and prints per-instance FF/Reset/Memory-port/operator/mux hotspots).
- High-risk control/handshake changes: add targeted BMC + trigger-precondition `cover`
  (ordinary local edits do not require full formal).
- CDC edits: verify source/destination domains, crossing protocol, and reset release.
- Mark missing required evidence `NOT_RUN` (never `0`); report only verified checks.

Load on demand: [`references/system-architecture.md`](references/system-architecture.md)
| [`references/rtl-and-verification.md`](references/rtl-and-verification.md)
| [`references/commercial-eda.md`](references/commercial-eda.md).
