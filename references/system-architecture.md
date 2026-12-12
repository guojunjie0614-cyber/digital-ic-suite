# Macro-Architecture Design (Anti-Mediocrity DSE)

Use this playbook for **0->1 IP / accelerator architecture** or **major architecture re-design**
before writing RTL. Skip it for single-module edits, local bug fixes, or routine RTL audits.

The default failure mode in AI-assisted chip design is **literal formula translation**:
turning each math step into `Module A -> Big Buffer -> Module B -> Big Buffer`, tuning
only parallelism `P`, and calling the result "balanced." A genuinely strong architecture
attacks the dominant physical wall directly.

---

## 1. Quantify the Textbook Baseline First (Expose the Dominant Bottleneck)

Before proposing clever structures, build a **minimal reproducible analytical cost model**
(e.g., a short Python script) for the straightforward textbook baseline under the target workload:

- **Physical energy hierarchy (order-of-magnitude heuristic; ground in target tech when available)**:
  moving data across long wires and large SRAMs/DRAM typically costs **1–3 orders of magnitude
  more energy** than integer add/shift/multiply. Count **operand reads/writes and bit-widths
  per memory level**, not just MAC count.
- **Physical area reality**: wide-shallow SRAMs often lose a large share of macro area to
  decoders, sense amps, and periphery; check real Foundry SRAM macro options (mux / IO width /
  depth granularity) rather than assuming area scales linearly with bit count.
- **Pin down the real bottleneck(s)** across area, energy, bandwidth, and latency:
  - *Memory-geometry / area wall* (too many shallow SRAM macros or flop-exploded tables)
  - *Data-movement / bandwidth wall* (re-reading the same inputs/weights/partial sums)
  - *Redundant-work wall* (spending most cycles on zero/dead/low-confidence work)
  - *Compute / critical-path wall* (wide general multipliers or deep serial chains)

**Rule:** Every proposed architectural change must directly move the bottleneck(s) exposed
by the baseline model. Never polish a minor sub-block while ignoring the real cost drivers.

---

## 2. Scan Five Orthogonal Architecture Levers

Distinctive silicon advantages usually combine 2+ orthogonal levers against the dominant wall:

1. **Eliminate Unnecessary Work (Algorithm-Hardware Co-Design)**
   - Multi-stage early termination / coarse-to-fine screening to reject hopeless candidates
     cheaply before waking the heavy engine.
   - Sparsity / zero-skipping, tight fixed-point quantization, symmetry folding, or
     constant-coefficient MCM shift-add replacing general multipliers.
2. **Eliminate Expensive Data Movement (Dataflow & Stationary Choice)**
   - Identify which tensor/stream is largest and reused most; choose Input-, Weight-,
     Output-, or Row-Stationary flow explicitly.
   - Prefer streaming pass-through, broadcast reuse, or cheap local recomputation over
     spilling intermediate results to large SRAMs and reading them back.
3. **Reshape Physical Storage Geometry (Memory Folding & Banking)**
   - Fold wide-shallow logical arrays into deeper, narrower Foundry SRAM macros paired with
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

- State for each candidate **which structural mechanism creates its advantage and what
  trade-off it pays** (muxing, transpose buffer, latency, accuracy, or scheduling complexity).
- Compare on **same-tuple modeled numbers** (effective throughput/II, bit movement per useful
  result, storage count/shape, compute operators). Eliminate dominated options; if constraints
  leave only two genuinely viable topologies, state the excluded routes explicitly instead of
  inventing filler options.

---

## 4. Red-Team the Winner Before Touching RTL

Force the chosen architecture through three quick adversarial checks:

1. **Hidden-Tax & Schedule Feasibility**: Did folding, sparsity, or banking add mux trees,
   transpose buffers, peak same-cycle port conflicts, or worst-case stall/tail penalties
   that eat back the headline savings?
2. **Bit-Exact Algorithm Gate**: Any quantization, pruning, approximation, or early-exit
   change MUST pass target accuracy metrics on a **spec-derived bit-exact integer golden
   model** across blind and corner cases before writing RTL.
3. **Physical-Cliff Check**: Does the target SRAM compiler support the chosen width/depth/mux
   shape? Will wide fanout or cross-bank broadcast blow up routing/timing?

---

## 5. Concise Handoff to Microarchitecture & RTL

Keep the handoff concise and executable (no slide-deck prose):
- **Architecture note**: bottleneck breakdown, same-tuple comparison, why the winner wins,
  top-level boundary/SRAM/clock split, and explicit **Change Contract**.
- **Reproducible scripts**: the analytical DSE model and the **spec-derived bit-exact golden
  model** (cross-checked on high-risk rounding/saturation/approximation rules) so downstream
  DV reuses the same reference when entering [`rtl-and-verification.md`](rtl-and-verification.md).
