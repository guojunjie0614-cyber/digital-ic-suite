# Architecture decisions

Use this guide when an open design choice can change the result. For a local fix,
preserve the surrounding architecture and exercise the changed behavior.

## Find the limiting resource

Start from a representative workload, target clock, precision, throughput, latency
and physical constraints. Use existing traces, reports or a short calculation.
Distinguish peak demand from sustained averages. Account for stalls and tails.

| Observation | Candidate change | Cost to check |
| --- | --- | --- |
| More simultaneous reads than ports | Reuse a word locally, widen it or bank the store | Real memory shapes, conflicts, routing and wasted bits |
| Repeated transfers of the same values | Keep weights or partial sums close to their consumers | Buffer area, lifetime and fanout |
| Arithmetic is on the critical path | Balance reductions, narrow proven ranges or add a stage | Carry, saturation, flush and latency |
| Low lane utilization | Fold operators or sweep the lane count | Input muxes, schedule and worst-case throughput |
| Unnecessary switching | Hold idle operands, qualify writes or infer clock gates | Enable path, gate overhead and workload duty cycle |

## Decide with the smallest useful comparison

Keep workload, numerical contract and constraints fixed. Compare the current design
with feasible alternatives. A lane-count sweep is sufficient when that is the open
question. If a port or clock constraint determines the answer, show the calculation
and proceed. Use a script when results depend on many cases or need to be repeated.

For example, [dot4](../examples/dot4_accel/README.md) reads four signed weights in a
single 32-bit access. One 1RW port can sustain a dot product per unstalled cycle
after loading. A concurrent weight update would consume the same port. Choose a
scheduled bubble, banking or a second port based on the required update rate.

Report the limiting quantity, decision, expected benefit and the test that could
disprove it. Label modeled estimates separately from mapped measurements. For
approximate arithmetic, agree on the accuracy metric and representative data
before trading precision for area. Continue with [RTL design](rtl-and-verification.md).
