# Four-lane signed dot product

Each request has one 3-bit address and four packed signed bytes, lane zero in bits
7 through 0. An accepted write loads the 8 × 32 coefficient store. An accepted read
uses the supplied bytes as features. The output is the signed 18-bit dot product
divided by 16, rounded to nearest even and saturated to int8. One operation is one
retired dot product. The window includes loading, one rewrite, computation and drain.

## Timing

| Edge without stalls | Work |
| --- | --- |
| N | Accept a read and capture the feature vector with its synchronous weight read. |
| N + 1 | Register four signed 16-bit products. |
| N + 2 | Register the full sum. Conversion drives the visible result. |
| N + 3 | The sink can accept the result. |

Throughput is one request per cycle. A stalled valid result freezes the entire
pipeline, including the request port. Writes occupy the single port and produce
no output. Synchronous active-low reset clears validity. Initialize each address
before reading it. This local ready chain needs a registered boundary for AXI.

## Test without commercial tools

From the repository root, use Python 3 and Verilator with timing support.

```bash
(
  set -eu
  cd examples/dot4_accel
  project=$PWD
  b=$(mktemp -d "${TMPDIR:-/tmp}/dot4.XXXXXXXX")
  (cd "$b" && python3 -B "$project/golden.py")
  verilator --binary --timing --timescale 1ns/1ps --assert --top-module tb_dot4 \
    -f rtl.f ../../templates/sram_activity.sv tb_dot4.sv --Mdir "$b/obj"
  for c in dense sparse; do
    "$b/obj/Vtb_dot4" "+CASE=$c" "+DATA_DIR=$b"
  done
)
```

[The independent model](golden.py) uses exact fractions and a queue. [The bench](tb_dot4.sv)
checks every cycle, including stalled data and an extra empty cycle. Expect 64
results and 9 writes in both cases, 77 clocks for dense and 206 for sparse. The
second case adds bubbles, changing idle inputs and output stalls. The SRAM monitor
observes logical accesses. [Tests](../../tests/test_dot4.py) also exercise sleep,
shutdown, corrupted reference values and exhaustive 18-bit rounding.

## Compare idle switching

Use [the commercial runner](../../references/commercial-eda.md) with [ppa.json](ppa.json)
for a fresh mapped build. The normal design updates the feature register on reads.
Build again with `--define CAPTURE_IDLE` in a new directory to sample on every
advancing cycle. Use identical models, flags, clock and inputs. Compare direct
coverage, area, slack, ICG and pJ per result for each workload. Additional enables
can cost timing or area. Measure the tradeoff before selecting a variant.

## Replace the portable store

The default [1RW store](../../templates/prim_cells.sv) can map to registers. To use a
physical macro, add a project `project_sram_1rw` module with the [same ports](dot4_accel.sv)
and define `PROJECT_SRAM` in the shared RTL/DC filelist. Preserve read latency, data
hold, address mapping and control polarity. Instantiate the real cell for synthesis.
Provide `DC_MACRO_DBS`, add the model to `CELL_V` and declare the expected reference
count in `macros`. No licensed cell content belongs in this repository.

For physical counts, use `+define+PROJECT_SRAM_PROBE` in `gate_flags` and provide
`sram_probe.svh` beside the configuration. Connect [sram_activity](../../templates/sram_activity.sv)
to the mapped clock and normalized pins with `BANK="weights"`, using the same
`sampling` window. Verify physical transactions against the RTL counts. Include
macro energy once. If the library does not characterize it, state the missing
component and use a validated external model before claiming system energy.
