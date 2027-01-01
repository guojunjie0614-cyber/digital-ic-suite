---
name: digital-ic-suite
description: >
  Digital IC front-end design and verification. Use for synthesizable Verilog/SystemVerilog,
  RTL debugging, low-cost functional checks, architecture tradeoffs, CDC, formal, DC
  synthesis, native GLS-SAIF energy and PPA.
  适用于数字芯片架构、RTL 编写与优化、验证、综合、时序及功耗分析。
---

# Digital IC Suite

Start with the requested deliverable and the project's own build and test targets.
For analysis or review, inspect existing sources and reports read-only. For implementation,
work in the existing flow. Respect mandatory project checks. Do not start an architecture
study, full-chip precheck or commercial run merely because the request mentions RTL.

## Design before coding

- Read the relevant spec, caller and testbench. Identify the accepted input, visible
  output, latency, reset behavior and any allowed change. Preserve the interface by default.
- Account for work per cycle, peak simultaneous accesses, and the longest data and
  control paths. Fit the datapath to the available ports and timing budget. Look for
  wide selection trees, redundant movement and idle switching before adding hardware.
- Give each state element one writer. Use nonblocking clocked updates, complete combinational
  assignments and explicit next-state priority. Reset control and any data visible before
  a valid write. Keep data, valid and sidebands aligned through stalls and flushes.
- Size and sign operands before arithmetic. Make carry, truncation, rounding, saturation
  and index bounds explicit. Match memory latency, collision behavior and ports to the macro.
- Use the canonical filelist, defines, package order, parameters and constraints. Keep
  synthesizable RTL, models and test code separate. Update affected callers and tests
  together. Keep generated outputs in the project's run directory. Comment hardware intent.
- For a new block, build the smallest useful end-to-end path first. For a fix, use the
  failing vector or first divergent cycle as the regression. Avoid unrelated refactors.

## Catch mistakes with one focused test

Run the smallest existing target that builds the affected configuration and checks its
observable behavior. A self-checking simulation that already compiles the change covers
both steps. Batch related edits and rerun when inputs to the result change.
Use the project's simulator, or Verilator for a new lightweight check. Keep four-state
simulation where X behavior, initialization or library models matter. Use an independent
bit-exact reference for numerical outputs. Start with the [pipeline test](examples/tiny_alu_pipe/tb_alu.sv)
or [int8 accelerator](examples/dot4_accel/README.md) for signed MACs, RNE, SRAM and idle switching.

| Change or request | Evidence to obtain |
| --- | --- |
| Documentation, comments or build metadata | Check the changed links or affected build entry. Skip unrelated RTL tools. |
| Arithmetic or combinational RTL | Compare with an independent expected value at the changed boundary, e.g. overflow or a negative tie. |
| Pipeline, handshake, reset or storage | Exercise the affected sequence, e.g. stall and drain, first beat after reset or a port collision. Check order, latency and data. |
| Interface, parameter or integration change | Build the consuming parent with the actual options and exercise the affected path. |
| CDC, arbitration or complex control | Check the protocol and reset release. Use focused assertions or BMC with a reachable trigger when simulation leaves a specific invariant untested. |
| Structural audit, resource budget or suspected hardware issue | Inspect the relevant report. Use scoped Yosys elaboration when it answers an open structural question. |

If there is no relevant test, add a small directed check for changed behavior where feasible.
A source scan or successful build alone cannot establish functional correctness. Report
the observed result, any failure and missing required evidence (`NOT_RUN`). Do not waive
diagnostics or weaken assertions to shorten a run.

## Decide when to escalate

- [RTL and verification](references/rtl-and-verification.md) covers numerical details,
  protocol checks, CDC and optional tools. Use `pre_synth_check.py --static-only`
  for a source-level concern. Yosys and sv2v are opt-in diagnostics. Keep them out of
  routine development and the DC path unless explicitly required or investigating a
  concrete structural question. Start at the affected module.
- Use [architecture exploration](references/system-architecture.md) when a design choice
  remains open. Derive options from the limiting resource and compare on equal terms.

## Commercial acceptance

Before a full PPA run, confirm the intended top and configuration, passing functional
regression for affected modes, and no unresolved functional or structural blockers.
If the user requests a diagnostic run on a failing design, label it as such.

Use the [commercial flow](references/commercial-eda.md) on the target server. Build
from current RTL for a fresh run. Check binding and constraints before optimization
in the same session when supported. Report setup, hold, electrical violations and
power targets separately. Run LEC on request or when required by the project.
For a new flow, [run_ppa.py](eda_runner/scripts/run_ppa.py) supports a read-only
`--plan`, scoped RTL or DC runs and cold energy runs. Limit workers by host and
license capacity. Report actual throttling and stage times.

Stop after synthesis for area or timing. For energy, use native VCS GLS-SAIF from
the mapped DUT, with online memory counters where needed. Match the DDC and models.
Check completed work, raw SAIF duration and clock transitions, direct port/pin/net
coverage across the DUT (`report_saif -hierarchy`), power units and DC diagnostics.
Keep RTL estimates separate. No automatic
VCD fallback. Limit explicit diagnostic waveforms to the affected scope and interval.
