#!/usr/bin/env python3
"""Cold RTL regression -> DC -> native VCS GLS-SAIF -> mapped energy.

Run on the EDA host. One configuration, one fresh directory, one simulator per view.
The project supplies libraries, workload checks and measured work counters.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import audit_eda as audit
from host_capacity import sample_host, schedule

SUITE = Path(__file__).resolve().parents[2]
TEMPLATES = SUITE / "templates"
sys.path.insert(0, str(SUITE / "rtl_check" / "scripts"))
from flist_parser import parse_filelist


def validate(cfg: dict) -> None:
    if not cfg["instance"].startswith(cfg["tb"] + "/"):
        raise ValueError("instance must start with the testbench top followed by /")
    if not math.isfinite(cfg["period_ns"]) or cfg["period_ns"] <= 0:
        raise ValueError("period_ns must be positive")
    names = [case["name"] for case in cfg["cases"]]
    if not names or len(set(names)) != len(names):
        raise ValueError("supply a nonempty set of distinct workload names")
    for case in cfg["cases"]:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", case["name"]) or not case["window"]:
            raise ValueError("each workload needs a safe name and a capture window label")
        for key in ("cycles", "operations"):
            if type(case[key]) is not int or case[key] <= 0:
                raise ValueError(f"{case['name']}: {key} must be a positive integer")
    levels = cfg.get("coverage", {})
    if set(levels) - {"pin", "net", "port"} or any(not 0 < x <= 100 for x in levels.values()):
        raise ValueError("coverage uses pin, net, port thresholds in (0, 100]")
    if any(not key.startswith("DC_") for key in cfg["dc"]):
        raise ValueError("only DC_* settings belong in dc")


def filelists(project: Path, out: Path, cfg: dict) -> None:
    flist = (project / cfg["rtl"]).resolve()
    src = parse_filelist(flist, base_dir=flist.parent)
    if src.ignored_options:
        raise ValueError(f"unsupported shared filelist flags: {src.ignored_options}")
    flags = [f"+incdir+{d}" for d in src.include_dirs]
    flags += [f"+define+{k}" for k in src.defines + cfg.get("defines", [])]
    if src.library_dirs:
        flags += ["+libext+" + "+".join(src.libexts)] + [f"-y {d}" for d in src.library_dirs]
    body = "\n".join(flags + list(map(str, src.files))) + "\n"
    (out / "rtl.f").write_text(body)
    (out / "dc.f").write_text("+define+SYNTHESIS\n" + body)


def run(cmd: list, cwd: Path, env: dict, log: str) -> None:
    start = time.monotonic()
    path = cwd / log
    print(f"START {path}", flush=True)
    timer = Path("/usr/bin/time")
    timed = [timer, "-f", "%U %S %M", "-o", path.with_suffix(".time"), *cmd] if timer.is_file() else cmd
    with path.open("w") as stream:
        proc = subprocess.run(timed, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=stream, stderr=subprocess.STDOUT)
    seconds = round(time.monotonic() - start, 3)
    record = {"command": list(map(str, cmd)), "exit_code": proc.returncode, "wall_s": seconds}
    if timer.is_file() and proc.returncode == 0:
        user, system, rss = path.with_suffix(".time").read_text().split()
        record.update(cpu_s=float(user) + float(system), peak_rss_kib=int(rss))
    path.with_suffix(".json").write_text(json.dumps(record, indent=2) + "\n")
    if proc.returncode:
        raise RuntimeError(f"{path}: exit {proc.returncode}")
    print(f"END {path} {seconds}s", flush=True)


def require_pass(result: dict, output: Path) -> dict:
    output.write_text(json.dumps(result, indent=2) + "\n")
    if result["status"] != "pass":
        raise RuntimeError(f"{output}: {result['status']}: " + " | ".join(result["failures"]))
    for warning in result.get("warnings", []):
        print(f"WARN {output}: {warning}", flush=True)
    return result["metrics"]


def compile_view(view: Path, cfg: dict, project: Path, env: dict, mapped: Path | None = None) -> None:
    view.mkdir()
    cmd = ["vcs", "-full64", "-sverilog", "-timescale=1ns/1ps", f"+incdir+{TEMPLATES}", f"+incdir+{project}"]
    if mapped:
        cmd += ["+define+GLS_SAIF", "-debug_access+line", "-debug_region=cell+lib"]
        cmd += cfg.get("gate_flags", [])
        for model in shlex.split(env["CELL_V"]):
            cmd += ["-v", model]
        cmd += [mapped]
    else:
        cmd += cfg.get("rtl_flags", []) + ["-f", view.parent / "rtl.f"]
    cmd += [project / f for f in cfg["tb_sources"]]
    run(cmd + ["-top", cfg["tb"], "-o", "simv"], view, env, "compile.log")
    log = (view / "compile.log").read_text(errors="replace")
    if not (view / "simv").is_file() or any(p.search(log) for _, p in audit.VCS_FATAL_PATTERNS):
        raise RuntimeError(f"missing simulator or compiler diagnostic in {view}/compile.log")


def simulate(view: Path, case: dict, env: dict, gate: bool) -> tuple[Path, dict]:
    name = case["name"]
    wd = view / name
    wd.mkdir()
    cmd = [view / "simv", f"+CASE={name}", f"+DATA_DIR={view.parent / 'inputs'}", *case.get("args", [])]
    activity = wd / "activity.saif"
    if gate:
        cmd += [f"+SAIF_OUT={activity}", *case.get("gate_args", [])]
    run(cmd, wd, env, "sim.log")
    log = wd / "sim.log"
    args = ["vcs", "--log", str(log), "--case", name, "--exit-code", "0",
            "--cycles", str(case["cycles"]), "--operations", str(case["operations"])]
    if gate:
        args += ["--saif", str(activity)]
    result = audit.audit_vcs(audit.build_parser().parse_args(args))
    require_pass(result, wd / "simulation.json")
    return wd, result


def synthesize(root: Path, cfg: dict, env: dict) -> tuple[Path, dict]:
    wd = root / "synth"
    wd.mkdir()
    top = cfg["top"]
    run(["dc_shell", "-f", TEMPLATES / "syn_dc.tcl"], wd, env, "dc.log")
    log = wd / "dc.log"
    args = ["dc", "--log", str(log), "--reports-dir", str(wd / "reports"), "--exit-code", "0"]
    if cfg.get("expect_icg"):
        args.append("--expect-icg")
    for glob, count in cfg.get("macros", {}).items():
        args.extend(["--expect-macro", f"{glob}={count}"])
    result = audit.audit_dc(audit.build_parser().parse_args(args))
    metrics = require_pass(result, wd / "synthesis.json")
    netlist = wd / "out" / f"{top}_syn.v"
    if f"DC_COMPILE_DONE {top}" not in log.read_text(errors="replace").splitlines():
        raise RuntimeError(f"DC did not complete {top}, see {log}")
    if any(not f.is_file() or not f.stat().st_size for f in (netlist, netlist.with_suffix(".ddc"))):
        raise RuntimeError(f"missing mapped netlist or DDC in {wd}/out")
    return netlist, metrics

def memory_activity(log: Path, banks: list[str], duration_ns: float) -> dict:
    # C-style, in-window macro observations. Sleep/shutdown include clock-gated time.
    records = {}
    for line in log.read_text(errors="replace").splitlines():
        if not line.startswith("SRAMOBS "):
            continue
        _, bank, *values = line.split()
        awake, sleep, shut, reads, writes, edges, idle, bad = map(int, values)
        if bank in records or bad or min(map(int, values)) < 0 or reads + writes + idle > edges:
            raise ValueError(f"invalid or duplicate memory activity: {line}")
        if awake + sleep + shut != round(duration_ns * 1000):
            raise ValueError(f"SRAMOBS window mismatch for {bank}")
        records[bank] = dict(awake_ps=awake, sleep_ps=sleep, shutdown_ps=shut,
                             reads=reads, writes=writes, edges=edges, idle=idle)
    if sorted(records) != sorted(banks):
        raise ValueError(f"{log}: expected SRAMOBS {banks}, got {list(records)}")
    return records


def measure(view: Path, case: dict, cfg: dict, ddc: Path, env: dict) -> dict:
    name = case["name"]
    wd, simulation = simulate(view, case, env, gate=True)
    raw = wd / "activity.saif"
    checked = audit.read_saif_window(raw, cfg["instance"], cfg["clock"], case["cycles"], cfg["period_ns"])
    memory = memory_activity(wd / "sim.log", cfg.get("memory_banks", []), checked["duration_ns"])
    if memory:
        rtl = memory_activity(view.parent / "rtl" / name / "sim.log", cfg["memory_banks"],
                              checked["duration_ns"])
        for bank, counts in memory.items():
            if any(counts[key] != rtl[bank][key] for key in ("reads", "writes")):
                raise ValueError(f"{name}: SRAM transaction mismatch for {bank}")
    power_env = dict(env, POWER_CASE=name, DC_DDC=str(ddc), POWER_SAIF=str(raw),
                     POWER_SAIF_SHA256=checked["activity_sha256"],
                     SAIF_INSTANCE=cfg["instance"], POWER_RPT_DIR="reports_power")
    # The just-written DDC already carries this run's clock and SDC.
    power_env.pop("DC_SDC_FILE", None)
    run(["dc_shell", "-f", TEMPLATES / "power_saif_dc.tcl"], wd, power_env, "power.log")
    rpt = wd / "reports_power"
    args = ["saif", "--report", str(rpt / f"report_saif_{name}.rpt"),
            "--power-report", str(rpt / f"power_{name}.rpt"), "--power-log", str(wd / "power.log"),
            "--activity", str(raw), "--clock", cfg["clock"], "--case", name,
            "--instance", cfg["instance"], "--window", case["window"],
            "--cycles", str(case["cycles"]), "--period-ns", str(cfg["period_ns"]),
            "--operations", str(case["operations"]), "--corner",
            cfg.get("corner", (env["DC_LIB_DB"] + " " + env.get("DC_MACRO_DBS", "")).strip())]
    for key in ("port", "pin", "net"):
        args += [f"--min-{key}-pct", str(cfg.get("coverage", {}).get(key, 100))]
    result = audit.audit_saif(audit.build_parser().parse_args(args), checked_window=checked, simulation=simulation)
    result["metrics"]["memory"] = memory
    return require_pass(result, wd / "energy.json")


def execute(project: Path, cfg: dict, options: argparse.Namespace) -> None:
    start = time.monotonic()
    if options.define:
        cfg["defines"] = cfg.get("defines", []) + options.define
    validate(cfg)
    root = options.out.resolve() if options.out else Path.cwd()
    env = dict(os.environ)
    env.update({k: os.path.expandvars(str(v)) for k, v in cfg["dc"].items()})
    env.setdefault("DC_REFERENCE_CLOCK", cfg["clock"])

    def plan(directory):
        return schedule(sample_host(directory), jobs=min(options.jobs, len(cfg["cases"])),
                        dc_cores=options.dc_cores if options.dc_cores is not None else int(env.get("DC_CORES", 8)),
                        power_cores=options.power_cores, job_gib=options.job_gib, min_free_gib=options.min_free_gib)

    if options.plan:
        where = root if root.exists() else next(p for p in root.parents if p.exists())
        print(json.dumps(plan(where), indent=2))
        return
    env.update(DC_TOP=cfg["top"], DC_CLK_PERIOD=str(cfg["period_ns"]), DC_CLK_PORT=cfg["clock"],
               DC_FILELIST=str(root / "dc.f"), DC_PREFLIGHT_ONLY="0", POWER_ACTIVITY="gls",
               DC_EXPECT_MACROS=" ".join(f"{g} {n}" for g, n in cfg.get("macros", {}).items()),
               TMPDIR=str(root / "tmp"))
    if options.stage != "rtl":
        for key in ("DC_LIB_DB", "DC_MACRO_DBS", "DC_SDC_FILE", "CELL_V"):
            if key == "CELL_V" and options.stage != "energy":
                continue
            if key in ("DC_LIB_DB", "CELL_V") and not env.get(key):
                raise ValueError(f"missing {key}")
            if env.get(key):
                paths = [(project / p).resolve(strict=True) for p in shlex.split(env[key])]
                env[key] = " ".join(map(str, paths))
        if not env.get("DC_SDC_FILE") and not all(env.get(k) for k in ("DC_UNCERTAINTY", "DC_OUT_LOAD")):
            raise ValueError("provide DC_SDC_FILE or DC_UNCERTAINTY and DC_OUT_LOAD")
    root.mkdir(parents=True)
    start_plan = plan(root)
    (root / "resources.json").write_text(json.dumps(start_plan, indent=2) + "\n")
    (root / "tmp").mkdir()
    (root / "inputs").mkdir()
    (root / "project.json").write_text(json.dumps(cfg, indent=2) + "\n")
    filelists(project, root, cfg)
    if cfg.get("prepare"):
        run([sys.executable, "-B", project / cfg["prepare"]], root / "inputs", env, "prepare.log")
    cases = sorted(cfg["cases"], key=lambda c: -c["cycles"])
    compile_view(root / "rtl", cfg, project, env)
    with concurrent.futures.ThreadPoolExecutor(max_workers=start_plan["jobs"]) as pool:
        list(pool.map(lambda case: simulate(root / "rtl", case, env, gate=False), cases))
    result = {"stage": options.stage, "rtl_pass": [c["name"] for c in cases]}
    after_rtl = time.monotonic()
    result["stage_wall_s"] = {"setup_and_rtl": round(after_rtl - start, 3)}
    if options.stage != "rtl":
        result["dc_plan"] = plan(root)
        env["DC_CORES"] = str(result["dc_plan"]["dc_cores"])
        netlist, result["synthesis"] = synthesize(root, cfg, env)
        after_dc = time.monotonic()
        result["stage_wall_s"]["synthesis"] = round(after_dc - after_rtl, 3)
    if options.stage == "energy":
        view = root / "gls"
        compile_view(view, cfg, project, env, netlist)
        result["energy"] = {}
        result["case_plan"] = plan(root)
        env["DC_CORES"] = str(result["case_plan"]["power_cores"])
        with concurrent.futures.ThreadPoolExecutor(max_workers=result["case_plan"]["jobs"]) as pool:
            tasks = {pool.submit(measure, view, c, cfg, netlist.with_suffix(".ddc"), env): c for c in cases}
            try:
                for job in concurrent.futures.as_completed(tasks):
                    name = tasks[job]["name"]
                    metrics = job.result()
                    result["energy"][name] = metrics
                    print(f"ENERGY {name} {metrics['energy_per_op_pj']:.6g} pJ/op", flush=True)
            finally:
                for job in tasks:
                    job.cancel()  # do not launch queued work after a failed case
        result["stage_wall_s"]["gls_and_power"] = round(time.monotonic() - after_dc, 3)
    result.update(status="pass", wall_s=round(time.monotonic() - start, 3))
    (root / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"PPA_PASS stage={options.stage} results={root}/results.json")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="new, isolated run directory")
    parser.add_argument("--plan", action="store_true", help="sample Linux host resources only, no EDA jobs")
    parser.add_argument("--stage", choices=["rtl", "dc", "energy"], default="energy")
    parser.add_argument("--define", action="append", help="extra RTL and DC define for a design variant")
    parser.add_argument("--jobs", type=int, default=1, help="maximum parallel licensed GLS/power cases")
    parser.add_argument("--dc-cores", type=int, help="synthesis cap (default DC_CORES or 8)")
    parser.add_argument("--power-cores", type=int, default=1, help="maximum cores per DC power session")
    parser.add_argument("--job-gib", type=float, default=0, help="memory estimate per job for admission")
    parser.add_argument("--min-free-gib", type=float, default=0, help="minimum free workspace capacity")
    args = parser.parse_args()
    if not args.plan and not args.out:
        parser.error("--out is required for a run")
    try:
        execute(args.config.resolve().parent, json.loads(args.config.read_text()), args)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"PPA_FAIL {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
