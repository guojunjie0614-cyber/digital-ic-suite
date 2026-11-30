# Macro-Architecture Design (Anti-Mediocrity DSE)

Use this playbook for **0->1 IP / accelerator architecture** or **major architecture re-design**
before defining module-level pipelines or writing RTL. Skip it for single-module edits,
bug fixes, or local synthesis tweaks.

The default failure mode in AI-assisted chip design is **literal formula translation**:
turning each math step into `Module A -> Big Buffer -> Module B -> Big Buffer`, tuning
only parallelism `P`, and calling the result "balanced." A genuinely distinctive,
high-advantage architecture attacks the dominant physical wall directly.

---

## 1. Quantify the Textbook Baseline First (Expose the Dominant Bottleneck)

Before proposing clever structures, build a **minimal reproducible analytical cost model**
(e.g., a short Python script) for the straightforward textbook baseline and break down
its cost components under the target workload:

- **Physical energy hierarchy (Horowitz first principles)**: moving data across wires
  and large SRAMs/DRAM costs **10x-1000x more energy** than integer add/shift/multiply.
  Count **operand reads/writes and bit-widths per memory level**, not just MAC count.
- **Physical area reality**: wide-shallow SRAMs lose 40-70% of macro area to decoders,
  sense amps, and periphery; check real Foundry SRAM macro options (mux / IO width /
  depth granularity) rather than assuming area scales linearly with bit count.
- **Pin down the bottleneck(s) driving the real trade-off** (whether a single dominant
  wall or a coupled multi-wall budget across area, energy, bandwidth, and latency):
  - *Memory-geometry / area wall* (too many shallow SRAM macros or flop-exploded tables)
  - *Data-movement / bandwidth wall* (re-reading the same inputs/weights/partial sums)
  - *Redundant-work wall* (spending most cycles on zero/dead/low-confidence candidates)
  - *Compute / critical-path wall* (wide general multipliers or deep serial chains)

**Rule:** Every proposed architectural change must directly move the bottleneck(s) shown
by the baseline model. Never polish a minor sub-block while ignoring the real cost drivers.

---

## 2. Scan Five Orthogonal Architecture Levers

Distinctive silicon advantages almost always come from combining 2+ orthogonal levers
against the dominant wall:

1. **Eliminate Unnecessary Work (Algorithm-Hardware Co-Design)**
   - Multi-stage early termination / coarse-to-fine screening (spend tiny energy to reject
     80-95% of hopeless candidates before waking the heavy engine).
   - Sparsity / zero-skipping, low-bit quantization (e.g., 3-bit/4-bit mid-riser),
     symmetry folding, or constant-coefficient MCM shift-add replacing general multipliers.
2. **Eliminate Expensive Data Movement (Dataflow & Stationary Choice)**
   - Identify which tensor/stream is largest and reused most; choose Input-, Weight-,
     Output-, or Row-Stationary flow explicitly.
   - Prefer streaming pass-through, broadcast reuse, or cheap local recomputation over
     spilling intermediate results to large SRAMs and reading them back.
3. **Reshape Physical Storage Geometry (Memory Folding & Banking)**
   - Fold wide-shallow logical arrays into deep-narrow Foundry SRAM macros paired with
     small ping-pong transpose buffers or multi-lane broadcast.
   - Replace expensive dual-port macros with 1RW odd/even banking or 2x wide-word fetch
     whenever microarchitecture can schedule conflict-free access.
4. **Spatial Unrolling vs. Time-Multiplexed Folding**
   - Derive the *minimum* parallelism required by the real throughput/latency target;
     fold surplus spatial lanes into higher-utilization shared engines when idle windows exist.
5. **Specialize the Control/Config Boundary**
   - Hardwire fixed dataflow structure; keep only genuinely variable runtime knobs in
     configuration registers, and partition coarse-grained idle/sleep clock-gating domains.

---

## 3. Compare Structurally Distinct Candidates on One Model

**Never fake DSE by comparing `P=1 / P=4 / P=16` on the same mediocre topology.**
Evaluate the baseline against **structurally distinct, feasible candidates** using the
**same** analytical cost model and workload tuple:

- **Baseline Candidate**: Simplest literal architecture, used strictly as the numerical
  yardstick showing where the bottlenecks sit.
- **Co-Designed High-Edge Candidate**: Attacks the dominant bottleneck(s) with orthogonal
  structural levers. State in one concrete sentence **which mechanism creates the advantage
  and what trade-off it pays**.
- **Additional Pareto Corner (when physically viable)**: Explore a second distinct extreme
  (e.g., minimum area vs. minimum energy-per-op or latency) whenever another meaningful
  topology exists. If constraints leave only two genuinely feasible topologies, do not
  invent a filler third option — state the constraints and excluded routes explicitly.

Keep the real hard bars: **same-tuple modeled numbers, explicit winning structural
mechanism, hidden-tax accounting, physical feasibility, and bit-exact accuracy proof**.
Eliminate dominated options; never substitute vague claims ("significantly lower power")
for model numbers.

---

## 4. Red-Team the Winner Before Touching RTL

Force the winning architecture through three adversarial challenges:

1. **Hidden-Tax Audit**: Did folding, sparsity, or broadcast add mux trees, transpose
   buffers, or arbitration complexity that eats back the headline savings?
2. **Bit-Exact Algorithm Gate**: Any quantization, pruning, approximation, or early-exit
   change MUST pass target accuracy/detection metrics on a **bit-exact Python/C integer
   golden model** across blind and extreme corner cases before any RTL is written.
3. **Physical-Cliff Check**: Does the foundry SRAM compiler actually support the chosen
   width/depth/mux shape? Will cross-bank broadcast or wide fanout blow up routing/timing?

---

## 5. Three Concrete Handoff Deliverables to Microarchitecture & RTL

Do not write a 20-page slide deck. Hand off exactly three executable/concise artifacts:

1. **One-Page Architecture Decision Record (ADR)**: Bottleneck breakdown, same-tuple
   candidate comparison table (plus key excluded routes when only two topologies are
   viable), why the winner wins, and explicit **Change Contract** (what is invariant vs.
   allowed to change).
2. **Analytical DSE Model + Bit-Exact Specification Golden Model**: Reproducible scripts
   kept in-repo. DSE and downstream DV share this **spec-derived golden model** (which
   is independent of the RTL implementation); for high-risk rounding, saturation, or
   approximate rules, cross-check the golden model itself with closed-form math,
   hand-verified directed vectors, or a second reference implementation.
3. **System Boundary Sheet**: Top-level subsystem split, inter-block interface types
   (streaming / handshake / shared SRAM), candidate Foundry SRAM macro table, and
   coarse clock/mode domains — ready to enter [`rtl-and-verification.md`](rtl-and-verification.md).
