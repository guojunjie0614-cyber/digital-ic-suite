# Commercial front-end workflow

Use the existing project targets if they already provide the required evidence.
The [cold runner](../eda_runner/scripts/run_ppa.py) is for a new Linux flow with
Python 3.9+, VCS, DC and a self-checking bench. It runs on the EDA host. It does
not install tools, start remote jobs on its own or replace project signoff.

## Run a new build

Set `SUITE` to this directory's parent. Work in a project run area. Supply absolute,
space-free paths to the real target libraries in `DC_LIB_DB` and the matching
Verilog cell models in `CELL_V`. Both accept space-separated files. For macros,
also set `DC_MACRO_DBS` and add the model files to `CELL_V`. Keep PDKs, licenses
and machine settings outside the repository.

```bash
flow="$SUITE/eda_runner/scripts/run_ppa.py"
cfg="$SUITE/examples/dot4_accel/ppa.json"
python3 -B "$flow" "$cfg" --plan --jobs 2 --dc-cores 8 --power-cores 2
python3 -B "$flow" "$cfg" --out "$RUN" --jobs 2 --dc-cores 8 --power-cores 2
```

Use a **new** `RUN` directory. Choose one stage for the requested deliverable.

| Option | Work in this run |
| --- | --- |
| `--plan` | Short read-only Linux resource sample, no licenses or artifacts. |
| `--stage rtl` | Optional Python stimulus preparation, one VCS build and functional checks. |
| `--stage dc` | RTL regression plus fresh DC synthesis, reports, mapped netlist and DDC. |
| `--stage energy` (default) | RTL, synthesis, one mapped VCS build, native SAIF and a separate DC power session per case. |

On success, check `PPA_PASS` and `results.json`. Inspect `synth/synthesis.json`,
`gls/<case>/energy.json` and the report warnings. Each tool log has adjacent JSON
with the command, exit code and wall time. GNU time adds CPU seconds and peak RSS.
DC's own compile time can exclude library analysis and startup. Diagnose a slow run
by stage and process CPU time before increasing parallelism.

`--jobs` is a license and concurrency ceiling chosen by the operator, default 1.
The runner schedules longer cases first. It samples load, CPU affinity and busy
cores between stages. It bounds synthesis and concurrent power sessions separately.
Set `--job-gib` from measured peak memory and `--min-free-gib` for scratch headroom.
A saturated host reduces the cap to one. The short own/other process sample only
covers visible processes present at both readings. It cannot attribute historical
contention. Check `UIO-231` for reductions and `OPT-1500` for the optimization ceiling.
Neither measures average CPU use. No license count is inferred from spare CPUs.

## Adapt the examples

Start with [a single ALU case](../examples/tiny_alu_pipe/ppa.json) or the
[two-case accelerator](../examples/dot4_accel/ppa.json). Paths in the configuration
are relative to its directory. Resolve the shared `rtl` filelist relative to its own
directory. Preserve source order, include paths and defines. Use the project's
native build for unsupported options, source-specific flags or specialized initialization.

- `top`, `tb`, `tb_sources`, `instance`, `clock` and `period_ns` identify the design,
  bench, mapped scope and free-running reference port. The example uses ns library
  units and 1 ns / 1 ps simulation. Change the stimulus and constraints together.
- `dc` supplies DC settings. Prefer a reviewed `DC_SDC_FILE`. The built-in
  single-clock constraints require explicit load and uncertainty. Set `DC_REFERENCE_CLOCK`
  if the SDC clock name differs from the port. The runner checks its period before
  optimization. `macros` maps
  reference globs to expected counts. Use `expect_icg` when gating is required.
- Optional `prepare` runs one Python script in `inputs/`. Both simulator views get
  `+DATA_DIR` and `+CASE`. The same `defines` and command-line `--define NAME` affect
  RTL and synthesis. DC also sets `SYNTHESIS`. `rtl_flags` and `gate_flags` are VCS
  compile arguments. Use case `args` for both simulations and `gate_args` for GLS only.
  The examples use functional GLS with `+notimingchecks`. They do not establish
  delay-annotated timing or post-route glitch energy.
- Declare each case's unique `name`, `window`, expected `cycles` and completed
  `operations`. Check data with a golden reference and print **one** final
  `PASS case=NAME cycles=N operations=M` with observed counts after drain.
- Include [the native capture tasks](../templates/native_saif.svh) in the GLS
  bench. Instantiate `NATIVE_SAIF(tb.dut)` as a macro at module scope. Bracket
  whole periods with `capture_start()` and `capture_stop()` at the same quiet phase
  after warmup. Match the DUT path and time unit. Keep waveform dumping disabled
  in the project bench. The runner never converts VCD or falls back to waveforms.
- `memory_banks` lists monitored identifiers in both views. [The monitor](../templates/sram_activity.sv)
  emits `SRAMOBS bank awake_ps sleep_ps shutdown_ps reads writes edges idle bad`.
  Compare reads and writes and verify residence time against the SAIF window.
  Inspect the memory group and mapped pins. Count separately modeled memory
  energy only when it is excluded from the library result.

## Acceptance and offline replay

[The synthesis template](../templates/syn_dc.tcl) links and checks timing, clocks
and macro binding before `compile_ultra` in one session. Use `DC_PREFLIGHT_ONLY=1`
directly for a specific setup question. Report setup, hold, electrical violations,
power budgets, clock gates and latches separately. A rounded `VIOLATED` entry still
counts. `--allow-drv` covers only max transition, capacitance and fanout.
A confirmed zero leakage optimization objective with built-in constraints and
no project budget is reported separately. A real budget violation remains a failure.

[The power template](../templates/power_saif_dc.tcl) reads mapped names and the
matching DDC. Use `POWER_ACTIVITY=rtl` explicitly in both standalone scripts only
for an RTL estimate. Keep its annotation and results separate.

```bash
a="$SUITE/eda_runner/scripts/audit_eda.py"
cd "$RUN"
python3 -B "$a" dc --log synth/dc.log --reports-dir synth/reports --expect-icg
cd gls/dense
python3 -B "$a" vcs --log sim.log --case dense --saif activity.saif
python3 -B "$a" saif --activity activity.saif --clock clk_i --instance tb_dot4/dut \
  --case dense --window load_compute_drain --cycles 77 --period-ns 10 --operations 64 \
  --sim-log sim.log --power-log power.log --report reports_power/report_saif_dense.rpt \
  --power-report reports_power/power_dense.rpt --json
```

Use `report_saif -hierarchy` for energy. A bare `report_saif` only covers the
current hierarchy level, even when it reports 100%. The offline SAIF report alone
can establish coverage for the reported scope. Energy also needs the raw
backward file, matched power log, report and timing inputs. The runner records
the activity SHA-256 during the window scan so offline copies can be matched.
DC echoes coverage and power reports to its log for cross-case checks.
Older logs must identify the original activity file. The exact DUT clock
must have 2N transitions, known low and high times covering N complete periods
and no X/Z time. Never substitute a gated clock. Inspect missing names and
`PWR-12`, `PWR-428` or `VICSE`. Direct coverage defaults to 100% for each of
`port`, `pin`, `net` in an energy run. For a validated project policy set individual
`coverage` percentages. Rounded displays can conceal missing objects.

Window energy in pJ equals mW × measured ns. Divide by completed operations for
pJ per result. Per-operation energy requires the matching GLS `--sim-log` and
measured PASS counts. State the energy boundary. For A/B replay add `--compare-json`
with a passing baseline's energy JSON and use the same `--corner` label on both
sides. Check input identity, modeling flags, operating conditions, work, direct
coverage and window meaning. A changed cycle count requires the same completed
work. An incomparable result cannot support a comparison.

## Optional project tools

For required RTL-to-netlist LEC use [Formality](../templates/lec_fm.tcl) with this
build's SVF, approved functional constants and matching black-box boundaries.
Run `audit_eda.py lec --log reports/lec_status.rpt --allow-blackbox 'SRAM_*'`
only with an approved pattern. Require a successful proof, passing points and
no unexpected unverified, aborted, failed or uncompared points.

Use the project's remote connector when configured. Otherwise run
`eda_runner/scripts/eda_setup.py status` and configure a target only on request
with `init --target eda-main --host eda-host` or a trusted `--command` helper.
See [the profile example](../templates/eda_tools.example.yaml).
`eda_preflight.py syn-dc --level probe` and `eda_job.sh` support isolated init,
sync, run and fetch. An infrastructure failure (exit 20) needs a connection,
tool or license fix. Preserve the design and its constraints.
