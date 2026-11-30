---
name: digital-ic-suite
description: >
  Pure digital IC front-end engineering: macro-architecture DSE, microarchitecture,
  synthesizable Verilog/SystemVerilog RTL, cross-tool static/elaboration gates,
  simulation & formal verification, basic CDC, DC front-end synthesis, VCS/SAIF
  power analysis, and Formality LEC. Use for 芯片/IP 宏观架构设计、数字 IC 前端
  RTL 设计与重构、验证/Formal、面积功耗时序 PPA 优化、综合与功耗分析.
---

# Digital IC Suite (Front-End)

Locate the project's existing spec, RTL filelist, regression scripts, and EDA
entrypoints first; reuse them instead of inventing parallel flows. `<suite>` is
the directory containing this `SKILL.md`. Pick the matching entry below and
advance using machine-checkable evidence.

## Macro-Architecture Design (0->1 IP or Major Re-Architecture)
- Quantify the textbook baseline first with a minimal reproducible analytical model
  (e.g., Python) to expose the dominant physical bottleneck(s) driving the real trade-off.
- Apply orthogonal levers against those bottlenecks (algorithm-hardware co-design,
  dataflow reuse, physical SRAM folding, folding/sharing, control specialization) —
  never compare mere parallelism scaling on one mediocre topology.
- Compare the baseline against structurally distinct feasible candidates in the same
  model (add another Pareto corner when viable; if only two topologies are feasible,
  document excluded routes explicitly), red-team hidden mux/control overhead, and
  verify accuracy on a spec-derived bit-exact golden model before locking the ADR.
- Read [`references/system-architecture.md`](references/system-architecture.md).

## New Module (Greenfield Block)
- Lock ports, legal inputs, and observable outcomes; write a minimal 2-transaction
  cycle table whenever handshake, latency, shared-port, or stall semantics change.
- Prove new checkers fail red first on a deliberate bad response (dropped/duplicated
  beat or wrong rounding tie), then connect RTL.
- Implement and elaborate the highest-risk slice first; partition by state ownership
  and verifiable hardware boundaries (not arbitrary line counts).
- Generate repetitive CSR/LUT/bank-wrapper RTL from one authoritative data source
  with a small script, and verify generated output independently.

## Brownfield PPA Optimization
- Lock the comparable configuration, workload, and Change Contract first (bit-exact
  replacement vs. cycle-reordered schedule vs. approximate algorithm change).
- Test hypotheses with minimal edits and local/OOC elaboration hardware ledgers;
  verify cross-boundary behavior and final PPA on same-tuple top-level runs.

## Local Bug Fix
- Reproduce the first failing cycle/output before editing, fix directly, and rerun.
- Run structural elaboration or formal checks whenever cycle semantics, state,
  widths, or storage topology changed.

## Commercial Front-End Synthesis, Power & LEC
- Audit existing logs/reports first; reuse project libraries, SDC, and entrypoints.
- Run DC preflight (`DC_PREFLIGHT_ONLY=1`: analyze/elaborate/link/check_timing/macro
  references) before launching full `compile_ultra`.
- Verdict every commercial run with `eda_runner/scripts/audit_eda.py dc|vcs|saif|lec`
  (never trust exit code `0` alone).
- Read [`references/commercial-eda.md`](references/commercial-eda.md) only when
  running commercial flows or when no remote EDA target is configured yet.

## Gate Rules
- Every RTL edit: run `rtl_check/scripts/pre_synth_check.py --static-only` (<=1s
  raw source scan; macro/ifdef expansion is verified in full elaboration/simulation).
- Structural edits: run full `pre_synth_check.py` (blocks SCC, multi-drivers,
  undriven outputs, unwaived latches, missing reports, and shows per-instance ledger).
- Control/handshake risk: run targeted BMC + trigger-precondition `cover` (add
  `prove` only for long-horizon invariants).
- CDC edits: verify source/destination domains, crossing protocol, and reset release.
- Mark missing required evidence `NOT_RUN` (never `0`); report only verified checks.

Load on demand: [`references/system-architecture.md`](references/system-architecture.md)
| [`references/rtl-and-verification.md`](references/rtl-and-verification.md)
| [`references/commercial-eda.md`](references/commercial-eda.md).
