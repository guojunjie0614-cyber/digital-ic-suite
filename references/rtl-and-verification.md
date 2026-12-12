# Front-End Microarchitecture, RTL, Verification, Formal & Basic CDC

Read the relevant section on demand before non-trivial front-end design, RTL audits,
refactoring, or verification. Keep changes minimal, direct, and backed by machine-checked evidence.

---

## 0. Six Hardware First-Principles Checks (Write & Audit RTL)

Apply these both when designing new RTL and when auditing existing code for inefficiency:

- **Reset**: Ask which states must be observable right after reset; `valid`-qualified datapath flops usually stay reset-free so synthesis can infer clock gating.
- **Storage**: Count how many independent addresses are read/written per cycle before picking array shape or macros; whole-array sync/async clear loops can explode write ports or dissolve memories into flip-flops.
- **Operators**: Derive true value ranges and minimum bit-widths first before instantiating general multipliers, dividers, or wide barrel shifters.
- **Mux & Sharing**: Dynamic indexing into wide register arrays builds large mux trees; time-sharing an operator also pays input-mux and arbitration overhead.
- **Timing & Control**: After pipelining the datapath, inspect backward combinational chains and fanout on `ready`, `enable`, and `reset`.
- **Power & Dataflow**: Compare designs by bits moved, memory accesses, and wasted operations per useful result — never by raw FF count alone.

---

## 1. Change Contract, Cycle Semantics & Partitioning

### 1.1 Lock the Change Contract First
Before refactoring or optimizing an existing block, classify what is allowed to change
and pair it with the matching proof:
- **Bit-exact structural replacement** (e.g., general multiplier -> MCM shift-add):
  prove bit-exact equality (exhaustive check on small input domains; Formality LEC
  compares *current* golden RTL against *current* synthesized netlist).
- **Cycle-reordered schedule** (e.g., pipeline retiming, folded replay scheduler):
  verify transaction-level output alignment plus explicit latency/throughput assertions;
  do not accidentally freeze incidental cycle counts unless required by spec.
- **Algorithmic / numeric approximation** (e.g., lower bit-width quantization, pruning):
  lock a fixed business/statistical test suite on the bit-exact golden model first.

### 1.2 Shortest Cycle-Accurate Timing Table (Only When Cycle Semantics Change)
Write a minimal two-transaction (`T0`, `T1`) `posedge clk`-aligned ASCII table whenever
you modify handshakes, latency, shared SRAM/operator ports, read-return ownership,
post-reset first beat, or stall recovery. Mark: accept edge, return edge, conflict winner,
and held signals during stall. Skip timing tables for pure combinational or sign-bit fixes.

### 1.3 Partition by Verifiable Hardware Boundaries (Not Arbitrary Line Counts)
- Split along clean ownership and observation points: SRAM wrappers, arbiters,
  fixed-point cores, CDC wrappers. Never shatter tightly coupled scheduling state just
  to satisfy an arbitrary line-count quota.
- Keep top-level modules clean; system-level arbitration or mode interlocks may live at
  the top when they have a single clear owner and targeted regression coverage.
- Run local/OOC elaboration (`pre_synth_check.py`) on the riskiest sub-block early to
  inspect FF/reset-FF counts, operators, and logical memories; then verify constant
  propagation, cross-boundary paths, and true PPA at the parent level.

### 1.4 Single-Source-of-Truth Small Generators
For repetitive CSRs, LUTs, constant coefficients, or identical multi-bank wrappers
derived from authoritative data, prefer a deterministic small Python generator over
hand-copying hundreds of SV lines. Always verify generated output with an independent
check (e.g., direct multiplication checking generated MCM). Do not create a second
parallel filelist if the repository already maintains an official one.

---

## 2. Fixed-Point Numerics & Physical SRAM Wrappers

- **Explicit format & growth**: specify width `W`, signedness (`S`/`U`), integer/fraction
  bits. Exact `W_a x W_b` product is `W_a + W_b` bits; summing `N` terms needs
  `ceil(log2(N))` guard bits before rounding.
- **Rounding vs. saturation order**: always **round first** at extended guard width,
  then **saturate** to target rails (`[-2^(W-1), 2^(W-1)-1]` signed; `[0, 2^W-1]`
  unsigned). Beware two's-complement `>>>` floors toward `-inf` (`-1 >>> 1 == -1`);
  explicitly test negative half-LSB ties (`-0.5`, `-1.5`) against an integer reference.
- **Physical SRAM wrapper boundary**: isolate every multi-Kb array behind a clean
  wrapper (`*_wrap.sv` / `templates/prim_cells.sv:prim_sram_1rw_wrap`). Simulation uses
  behavioral 1-cycle latency + legal address assertion; DC binds the compiled Foundry `.db`;
  Formality black-boxes the wrapper identically on both sides. Never fake dual-port
  access on a 1RW macro in RTL; resolve bandwidth via banking, wide-word fetch, or 1R1W.

---

## 3. Cross-Tool SystemVerilog Traps & Minimal Commenting

Goal: **same design intent across Verilator, VCS, Xcelium, Yosys, and DC**, with any
sim/synth view difference explicitly isolated (assertions, behavioral vs. foundry SRAM).

1. **Sequential vs. combinational discipline**: `always_ff` uses `<=` only; `always_comb`
   uses `=` only with top-of-block defaults, full `default:` on `case`, and zero
   self-assignments (`a = a;`). Never drive a variable from two `always` blocks (VCS `ICPD`).
2. **4-state `logic` on hardware paths**: reserve `int` / `int unsigned` for parameters
   and `for` loop indices. Base enums on `logic`.
3. **No RTL inline initialization (`logic x = expr;`)**: time-0 procedural init is ignored
   by DC/Genus and diverges from pre-sim. Separate `logic x;` from `assign x = expr;`.
   Caught in <=1s by `pre_synth_check.py --static-only`.
4. **Pure functions only in continuous assignments**: per IEEE 1800 §10.3, `assign`/`wire`
   is sensitive only to lexical RHS arguments, NOT module-scope state read inside a helper
   `function`. Verilator inlines and passes; VCS/Xcelium silently deadlock on mode changes.
   Pass every dynamic dependency explicitly. Caught by `--static-only` for direct calls;
   add targeted mode-flip regression for macro-hidden calls.
5. **No `casex`, no `full_case` / `parallel_case` pragmas**: use `unique case (...)`
   or `unique case (...) inside` with `default:`. Caught by `--static-only`.
6. **Bit-width, signedness & dynamic indexing**:
   - Explicit widths in `{...}` concatenations; explicit carry/sign extension (`{1'b0, a}`).
   - Never mix `signed` and `unsigned` in one expression (`$signed({1'b0, u_val})`).
   - For non-power-of-2 arrays, prove/assert legal index range (`addr < DEPTH`); only
     synthesize bounds clamping (`idx < DEPTH ? arr[idx] : '0`) when out-of-bounds access
     has defined hardware semantics (otherwise clamping adds muxes and masks address bugs).
7. **Handshakes, AXI & CSR `W1C`**:
   - Single-channel `valid/ready`: `valid` never depends combinatorially on `ready`; once
     asserted under `ready == 0`, `valid` and payload stay stable until `valid && ready`.
     Use the 2-slot zero-bubble `prim_skid_buf` (`templates/prim_cells.sv`) to cut long
     forward/backward comb paths.
   - AXI4 / AXI-Lite (Arm Spec A3.3): a manager `VALID` must never wait on `READY`;
     a subordinate `AWREADY` / `WREADY` *may* depend on `VALID` (including cross-channel
     `AWVALID`/`WVALID` arrival) provided there is no circular dependency or combinational
     loop, and `BVALID` asserts only after both `AW` and `WLAST` are accepted. Test
     independent `AW`-first, `W`-first, and same-cycle arrivals explicitly.
   - CSR `W1C`: hardware set beats simultaneous software write-1-clear on the same cycle.
8. **Minimal commenting rule (zero bureaucracy)**:
   - Do **not** waste lines on 10-field headers or trailing comments restating signal names.
   - Comment **only hardware constraints the code itself cannot express**: arbitration
     priority, rounding/truncation math, CDC domain assumptions, SRAM RW collision rules,
     and why a datapath flop is intentionally reset-free (`valid`-qualified).

---

## 4. Independent Verification, Fail-First & Lightweight Formal

### 4.1 Spec Golden Model, Independent Checks & Fail-First Sanity
- **Spec-derived expected values**: reuse the bit-exact specification golden model from
  DSE/architecture to generate RTL expected outputs (independent of the RTL's bit-sliced
  or shift-add implementation — never copy RTL internals into the testbench). To prevent
  common-mode bugs in the golden model itself, cross-check high-risk rounding, saturation,
  or approximation rules using closed-form math, hand-computed directed vectors, or a
  second implementation.
- **Choose the right TB carrier**: use Python/Cocotb for new fixed-point engines,
  randomized backpressure, and complex transaction scoreboards; reuse existing SV
  testbenches, short directed vectors, or VCS 4-state/native-SAIF harnesses when the
  project already has them. Track in-order transactions via TB queues (or existing IDs
  for out-of-order); do not pollute RTL with test-only tag signals.
- **Prove every new checker fails red first**: for bug fixes, reproduce the red failure
  on the broken commit first. For new modules or PPA checkers, feed one deliberate bad
  response (duplicate beat, missing beat, wrong rounding tie) to confirm the checker
  flags the first mismatch before connecting the real RTL.
- **Mandatory stress scenarios**: back-to-back traffic at the design's promised minimum II,
  sudden downstream stall & drain recovery, 1RW read/write contention, consecutive
  back-to-back requests *without* intervening reset, and arithmetic extrema / negative half-LSB ties.
- Keep temporary simulator build outputs under `${TMPDIR:-/tmp}` so repos stay clean.

### 4.2 Targeted Formal Verification (ZipCPU Discipline)
Use `sby` (with `z3` / `btormc`) or `yosys-smtbmc` on high-risk control logic (FIFOs,
arbiters, skid buffers, handshake/stall FSMs):
- Put `assume` **strictly on external environment inputs**; put `assert` on internal
  invariants and DUT outputs. Guard `$past(...)` with `f_past_valid`.
- Size BMC depth from reset to the shortest path that triggers the risk.
- **Mandatory precondition `cover`**: write `cover` for the *triggering precondition* of
  each high-risk property (e.g., buffer full + stalled + draining while new input arrives),
  not merely reaching an idle state — this catches vacuous proofs from over-constrained
  `assume` or stuck resets.
- Run `prove` (k-induction) only when a long-horizon invariant truly matters; if induction
  times out or fails to converge, report its actual status honestly (`INCONCLUSIVE`/`NOT_RUN`).

---

## 5. Basic Front-End CDC / RDC Hygiene

- **Single-bit level**: register in source clock domain (never feed comb logic into a
  synchronizer), cross via `prim_flop_2sync` (`templates/prim_cells.sv`), and guarantee
  source pulse holds >= 2 destination clock periods.
- **Single-bit pulse**: toggle-synchronizer (toggle flop in src -> `prim_flop_2sync` ->
  edge detect in dst) or closed-loop req/ack handshake when source clock can be faster.
- **Multi-bit data / buses**: never sync parallel bits independently; use an async
  Gray-code FIFO (power-of-2 depth, 1-bit pointer change per beat) or mux-hold handshake
  (hold payload stable until ack returns).
- **Resets**: async-assert, sync-deassert per clock domain (`prim_rst_sync`); never gate
  async reset pins with combinational logic; keep software clears synchronous.

---

## 6. Local Hardware Eyes (`pre_synth_check.py` & Budgets)

- **Fast edit check (raw source scan without macro/ifdef expansion; writes `static_summary.json` without overwriting full baselines)**:
  ```bash
  python3 -B "<suite>/rtl_check/scripts/pre_synth_check.py" \
    --static-only --top <top> -f rtl.f --out-dir "${TMPDIR:-/tmp}/rtl_check/<top>"
  ```
- **Full structural elaboration + hardware ledger (accepts `-f rtl.f` or direct source file(s), no budget YAML required)**:
  ```bash
  python3 -B "<suite>/rtl_check/scripts/pre_synth_check.py" \
    --top <top> -f rtl.f --out-dir "${TMPDIR:-/tmp}/rtl_check/<top>" \
    [--budget examples/tiny_alu_pipe/qor_budget.yaml] [--allow-latch "*prim_icg*"]
  # Or audit standalone file(s) directly:
  python3 -B "<suite>/rtl_check/scripts/pre_synth_check.py" \
    --top <top> src/foo.sv --out-dir "${TMPDIR:-/tmp}/rtl_check/<top>"
  ```
  - Automatically **fails** (even without `--budget`) on combinational loops (`comb_loops > 0`),
    Yosys `check` problems (conflicting drivers, constant conflicts, internal undriven nets),
    undriven top outputs, unwaived latches, or missing reports (`NOT_RUN`, never `0`).
  - Prints a **per-instance hardware ledger** (`FF (Reset)`, `Latch`, `MemBits`, `Mul`,
    `Shift`, `MuxBits`) plus **logical memory geometry/ports (`R/W`)**, **black boxes**,
    **widest multiplier/mux hotspots**, **non-clk/rst fanout**, and prioritized high-risk
    warnings (e.g., `Replacing memory ... with list of registers`, `WIDTHTRUNC`).
  - Failed runs never overwrite `last_good_summary.json`, so auto-baseline trends stay valid.
  - Note: Yosys `storage` rules validate *logical* `$mem` inference only; actual Foundry
    SRAM macro binding is verified by `audit_eda.py dc --expect-macro`.
  - Format reference: [`examples/tiny_alu_pipe/qor_budget.yaml`](../examples/tiny_alu_pipe/qor_budget.yaml).
