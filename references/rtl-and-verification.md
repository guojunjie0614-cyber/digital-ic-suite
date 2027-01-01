# RTL design and focused verification

Choose the sections that address the change. Use the project's interface, numerical
format, timing and reset specifications.

## Make the behavior observable

| Allowed change | Check |
| --- | --- |
| Bit-exact implementation | Compare values at the interface, including overflow, ties and maximum magnitude. Exhaust small domains where practical. |
| Scheduling, latency or backpressure | Compare ordered transactions through fill, stall, recovery and drain. Check exact cycles only when specified. |
| Precision, pruning or approximation | Define the permitted error and workload before changing the datapath. Use an independent reference. |
| Storage, interconnect or integration | Check peak concurrent requests, address boundaries, latency, ownership, collision rules and the consuming parent. |

Trace two overlapping requests if ownership is unclear. Partition at state owners,
memory interfaces or independent arithmetic stages. Keep generated tables and CSRs
derived from their authoritative inputs. Comment intent such as priority, scaling,
timing assumptions and why stale data is safe while invalid.

## Design patterns to reuse

- [Two-stage unsigned multiply-add](../examples/tiny_alu_pipe/tiny_alu_pipe.sv)
  delays the addend alongside the product. [Its test](../examples/tiny_alu_pipe/tb_alu.sv)
  changes the addend on adjacent beats and stalls the consumer.
- [Signed four-lane products and reduction](../templates/dot4_mac_pipe.sv)
  accumulate four signed 8 × 8 products in 18 bits. The maximum sum is +65536.
  In general, start from operand ranges. A full product fits in the sum of operand
  widths and `ceil(log2(N))` extra bits suffice for N equal-width terms.
- [Fixed-point conversion](../templates/fixed_rne_sat.sv) rounds at extended width
  before clamping. An arithmetic right shift of a negative signed value rounds down.
  For ties-to-even, increment the floor when the discarded fraction exceeds half or
  equals half with an odd floor. Check +0.5, −0.5, −1.5, both rails and a carry into saturation.
- [The dot-product engine](../examples/dot4_accel/README.md) aligns a synchronous
  1RW weight read with input capture, stalls all live stages together and compares
  enable policies with identical work. Verify enables against mapped ICG counts,
  timing and energy. Additional gating can add fanout, muxes or enable logic.
- [Primitives](../templates/prim_cells.sv) include a two-entry registered skid buffer,
  reset and level synchronizers, an ICG model and a portable one-cycle 1RW store.
  A register array can synthesize to flops and muxes. A physical SRAM requires a
  project wrapper or mapping flow, matching model and library, verified pin polarity
  and depth, and explicit post-link counts. Check write masks, sleep, wake latency
  and read-during-write behavior. Bank or widen the store if the required accesses
  cannot share one port. Avoid resetting every word unless the specification requires it.

## SystemVerilog choices

- Use nonblocking assignments for clocked state and blocking assignments for
  combinational calculations. Keep temporaries local and assign them before use.
  Fully define combinational outputs on every path. A self-assignment can infer storage.
- Choose explicit widths and four-state types for hardware where X matters. Extend
  each operand to the intended signedness and width before arithmetic. Cast part
  selects, concatenations and mixed signed/unsigned comparisons deliberately.
  Assert legal addresses for non-power-of-two depth. Implement hardware handling of
  out-of-range inputs only where the interface defines it.
- A module variable declaration `logic q = expr;` initializes once. A net declaration
  `wire y = expr;` drives continuously. Check the target's power-up support and reset
  externally visible state. Reset-free, valid-qualified data is safe when consumers
  cannot observe it before the first write, including through control logic.
- Pass a helper's changing dependencies as arguments. When a mode is read implicitly
  inside a continuous driver, change only that mode in a test on the target simulator.
  A lexical warning alone cannot predict a tool failure.
- Use exact `case` or explicit masks with the specified priority. `casex` masks X/Z in
  the selector. Use `unique` only for mutually exclusive choices. Handle illegal
  encodings explicitly and check the intended invariant. Avoid synthesis-only
  assumptions such as `full_case` that contradict simulation.

## Flow control, AXI and resets

A conventional ready/valid source keeps valid and payload stable under backpressure.
Define cancellation and flush semantics. Check accepted beats, stalls, sidebands and
duplicate or missing responses. Break long combinational ready chains when necessary.

For AXI, follow [Arm IHI 0022H, A3.1, A3.3 and B1.1](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/IHI0022H_amba_axi_protocol_spec.pdf?hash=6325311012DDADF238C35A6C0FD734E520754F82&la=en&revision=71bd7c57-2ed7-487b-bc3e-68c4ab56fa5f).
A sender cannot wait for READY to assert VALID. A receiver may wait for an incoming
VALID before raising READY. Register that decision or buffer the request so interface
inputs never drive interface outputs through a combinational path. Accept address and
data independently. Exercise AW-first, W-first and simultaneous arrivals. AXI4 write
response requires both the address transfer and the final data transfer with WLAST.
AXI4-Lite has one data beat and no WLAST signal. Wait for both transfers before BVALID.
For CSR W1C, implement the specified priority between hardware set and software clear.

- For a stable single-bit level, register the source where possible and size the
  synchronizer for the target clock and reliability requirement. Check the destination
  sampling interval, setup and hold margins, and possible clock stops.
- A toggle crossing can lose two events between observations. Bound event spacing
  and align resets, or use a handshake or asynchronous FIFO. A multi-bit word needs
  a coherent transfer. Hold bundled data through acknowledgment, or use a verified
  async FIFO with appropriate Gray-pointer skew constraints.
- Use the specified sync or async reset policy. For asynchronous assertion, coordinate
  deassertion per domain and check recovery/removal, clock gating and reconvergence.
  A blanket false path from a reset port can hide release violations. Keep synchronous
  resets timed. Use characterized ICG cells or inference for generated clocks.

## Escalate only for missing evidence

Use the existing self-checking test first. An independent scoreboard should reject
a deliberately corrupted response. Run four-state simulation where initialization,
X propagation or models affect the decision.

For an unresolved control invariant, constrain the actual environment, guard the
first `$past` sample and cover the triggering sequence. Choose bounded depth to include
reset, trigger and response. A bounded check establishes only its explored horizon.
Report an unreachable trigger, timeout or inconclusive proof.

The optional [source scan](../rtl_check/scripts/pre_synth_check.py) is lexical and
can see inactive branches. Review a finding against the real build. For a concrete
structural question, inspect the affected block with the same entry without
`--static-only` and, when needed, a [budget](../examples/tiny_alu_pipe/qor_budget.yaml).

```bash
python3 -B "$SUITE/rtl_check/scripts/pre_synth_check.py" --static-only \
  --top "$TOP" -f rtl.f --out-dir "$RUN/static"
```

Check the reported driver, loop, latch, fanout, memory geometry or mux cost. A
frontend incompatibility leaves that evidence unavailable. Use the supported flow
for the project. Yosys logical memory counts cannot establish physical memory binding.
