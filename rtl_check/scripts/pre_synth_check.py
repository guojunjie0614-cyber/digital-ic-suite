#!/usr/bin/env python3
"""Adaptive pre-synthesis RTL lint, elaboration, QoR extraction, dead-logic guard, and trend tracker."""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.dont_write_bytecode = True

from flist_parser import Filelist, parse_filelist, resolve_library_files  # noqa: E402
from netlist_qor import analyze_mapped_netlist, summarize_netlist  # noqa: E402
from qor_budget import check_budget, compare_baseline, load_yaml  # noqa: E402
from sv_static_guards import run_static_guards  # noqa: E402

FORMAT_VERSION = 4
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
PARAM_VALUE = re.compile(r"[A-Za-z0-9_.$'+:/?\-]+")
LTP_RE = re.compile(r"Longest topological path .*?\(length=(\d+)\)")
SCC_RE = re.compile(r"Found (\d+) SCCs\.")
CHECK_FOUND_RE = re.compile(r"Found and reported\s+(\d+)\s+problems\.", re.IGNORECASE)
MULTI_DRIVER_RE = re.compile(r"multiple conflicting drivers for\b", re.IGNORECASE)
HIGH_RISK_RE = re.compile(
    r"Replacing memory .* with list of registers|WIDTHTRUNC|UNDRIVEN|LATCH|BLKSEQ|"
    r"MULTIDRIVEN|UNOPTFLAT|COMBDLY|IMPLICIT|has no driver|conflicting drivers", re.I
)

FATAL_VERILATOR_WARNINGS = (
    "-Werror-LATCH",
    "-Werror-BLKSEQ",
    "-Werror-COMBDLY",
    "-Werror-MULTIDRIVEN",
    "-Werror-UNOPTFLAT",
    "-Werror-IMPLICIT",
)

VERIBLE_RELAXED_RULES = (
    "-line-length,-no-trailing-spaces,-explicit-parameter-storage-type,-parameter-name-style"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run adaptive local RTL lint + pre-synthesis QoR check with live trend delta."
    )
    parser.add_argument("--top", required=True, help="top module name")
    parser.add_argument("--filelist", "-f", help="RTL filelist (.f)")
    parser.add_argument("files", nargs="*", help="RTL source files")
    parser.add_argument("--base-dir", help="base directory for resolving relative paths inside -f (defaults to filelist dir or cwd)")
    parser.add_argument("--out-dir", default="build/rtl_check", help="artifact/history directory")
    parser.add_argument("--param", "-G", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--budget", help="optional qor_budget.yaml for structural & QoR limits")
    parser.add_argument("--baseline", help="explicit QoR baseline (defaults to last passing run in --out-dir)")
    parser.add_argument("--no-auto-baseline", action="store_true", help="disable auto-diff against last passing run")
    parser.add_argument("--strict-lint", action="store_true", help="treat all Verilator lint warnings as fatal")
    parser.add_argument("--skip-lint", action="store_true", help="skip RTL lint")
    parser.add_argument("--skip-static-guards", action="store_true",
                        help="skip cross-tool SV static guards (impure continuous-assign functions, RTL inline init, casex/full_case)")
    parser.add_argument("--static-only", action="store_true",
                        help="fast <=1s source-only static guard pass (skips Verilator/Yosys elaboration)")
    parser.add_argument("--allow-latch", action="append", default=[], metavar="GLOB",
                        help="allow intentional latch matching path/instance/module glob (repeatable)")
    parser.add_argument("--sv2v", choices=("auto", "on", "off"), default="auto",
                        help="sv2v bridge mode for complex SV (default: auto fallback if installed)")
    parser.add_argument("--style", choices=("auto", "on", "off"), default="auto",
                        help="verible-verilog-lint advisory style pass (default: auto if installed)")
    parser.add_argument("--json", action="store_true", help="emit JSON summary to stdout instead of table")
    args = parser.parse_args()
    if not args.filelist and not args.files:
        parser.error("provide -f/--filelist or RTL source files")
    return args


def parse_params(values: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in values:
        if "=" not in item:
            raise SystemExit(f"Invalid --param {item!r}; expected NAME=VALUE")
        name, value = (part.strip() for part in item.split("=", 1))
        if not IDENTIFIER.fullmatch(name) or not PARAM_VALUE.fullmatch(value):
            raise SystemExit(f"Invalid --param {item!r}")
        result[name] = value
    return result


def run_cmd(cmd: list[str], log: Path, *, cwd: Path | None = None) -> int:
    proc = subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log.write_text(proc.stdout)
    return proc.returncode


def tool_version(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = proc.stdout.strip().splitlines()
    return lines[0] if lines else None


def digest(value) -> str:
    if isinstance(value, Path):
        payload = value.read_bytes()
    else:
        payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()
    return hashlib.sha256(payload).hexdigest()


def relative(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(path.resolve())


def unique_paths(paths: list[Path]) -> list[Path]:
    return list(dict.fromkeys(p.resolve() for p in paths))


def parse_depfiles(directory: Path, project: Path, executable: str, explicit: list[Path]) -> list[Path]:
    depfiles = sorted(directory.glob("*.d"))
    found: list[Path] = []
    for depfile in depfiles:
        first, _, rules = depfile.read_text(errors="replace").partition("\n\n")
        first = first.replace("\\\n", " ")
        rhs = first.split(" : ", 1)[1] if " : " in first else first.split(":", 1)[1] if ":" in first else ""
        # Verilator -MP emits one target per dependency, even for unescaped spaces.
        targets = [line[:-1].replace("\\ ", " ") for line in rules.splitlines() if line.endswith(":")]
        for tok in targets or shlex.split(rhs):
            p = Path(tok)
            found.append((p if p.is_absolute() else project / p).resolve())
    tool_path = Path(executable).resolve()
    return [
        p for p in unique_paths(explicit + found)
        if p != tool_path and p.name != "verilator_bin" and "/share/verilator/" not in str(p) and p.is_file()
    ]


def run_lint(inputs: Filelist, fallback_sources: list[Path], top: str, params: dict[str, str], out: Path,
             project: Path, skip: bool, strict: bool) -> tuple[dict, list[Path]]:
    if skip:
        return {"tool": "none", "status": "skipped", "warnings": 0}, fallback_sources

    verilator = shutil.which("verilator")
    if verilator:
        deps = out / "deps"
        shutil.rmtree(deps, ignore_errors=True)
        deps.mkdir(parents=True)
        cmd = [verilator, "--lint-only", "--timing", "--MMD", "--MP", "--Mdir", str(deps), "-Wall"]
        if not strict:
            cmd.append("-Wno-fatal")
            cmd.extend(FATAL_VERILATOR_WARNINGS)
        cmd += ["--top-module", top]
        cmd += [f"-I{p}" for p in inputs.include_dirs]
        for libdir in inputs.library_dirs:
            cmd += ["-y", str(libdir)]
        if inputs.library_dirs and inputs.libexts:
            cmd.append("+libext+" + "+".join(inputs.libexts))
        cmd += [f"-D{d}" for d in inputs.defines]
        cmd += [f"-G{k}={v}" for k, v in params.items()]
        cmd += [str(p) for p in inputs.files]

        log_path = out / "verilator.log"
        rc = run_cmd(cmd, log_path, cwd=project)
        log_lines = log_path.read_text(errors="replace").splitlines() if log_path.exists() else []
        warn_count = sum(1 for line in log_lines if "%Warning" in line)
        status = "pass" if rc == 0 else "fail"
        sources = parse_depfiles(deps, project, verilator, fallback_sources) if rc == 0 else fallback_sources
        return {
            "tool": "verilator",
            "status": status,
            "returncode": rc,
            "warnings": warn_count,
            "version": tool_version([verilator, "--version"]),
        }, sources

    iverilog = shutil.which("iverilog")
    if iverilog:
        cmd = [iverilog, "-g2012", "-Wall", "-tnull", "-s", top]
        cmd += [f"-I{p}" for p in inputs.include_dirs]
        for libdir in inputs.library_dirs:
            cmd += ["-y", str(libdir)]
        cmd += [f"-D{d}" for d in inputs.defines]
        cmd += [f"-P{top}.{k}={v}" for k, v in params.items()]
        cmd += [str(p) for p in fallback_sources]
        log_path = out / "iverilog_lint.log"
        rc = run_cmd(cmd, log_path, cwd=project)
        lines = log_path.read_text(errors="replace").splitlines() if log_path.exists() else []
        warn_count = sum(1 for ln in lines if "warning:" in ln.lower())
        return {
            "tool": "iverilog",
            "status": "pass" if rc == 0 else "fail",
            "returncode": rc,
            "warnings": warn_count,
            "version": tool_version([iverilog, "-V"]),
        }, fallback_sources

    return {"tool": "none", "status": "missing", "warnings": 0}, fallback_sources


def run_verible_style(sources: list[Path], out: Path, project: Path, mode: str) -> dict:
    if mode == "off":
        return {"status": "skipped", "findings": 0}
    verible = shutil.which("verible-verilog-lint")
    if not verible:
        return {"status": "missing" if mode == "on" else "skipped", "findings": 0}
    sv_files = [str(p) for p in sources if p.suffix.lower() in {".v", ".sv"}]
    if not sv_files:
        return {"status": "skipped", "findings": 0}

    log_path = out / "verible.log"
    cmd = [verible, f"--rules={VERIBLE_RELAXED_RULES}", *sv_files]
    proc = subprocess.run(cmd, cwd=project, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode == 2:
        proc = subprocess.run([verible, *sv_files], cwd=project, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log_path.write_text(proc.stdout)
    findings = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip() and ":" in ln]
    return {
        "status": "advisory",
        "findings": len(findings),
        "sample": findings[:5],
        "version": tool_version([verible, "--version"]),
    }


def _ys_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _run_sv2v(sv2v_exe: str, inputs: Filelist, sources: list[Path], out: Path, project: Path) -> tuple[bool, Path]:
    lowered = out / "sv2v_lowered.v"
    cmd = [sv2v_exe]
    cmd += [f"-I{p}" for p in inputs.include_dirs]
    cmd += [f"-D{d}" for d in inputs.defines]
    if not any(d.partition("=")[0] == "SYNTHESIS" for d in inputs.defines):
        cmd.append("-DSYNTHESIS")
    cmd += [str(p) for p in sources]
    proc = subprocess.run(cmd, cwd=project, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        (out / "sv2v.log").write_text(proc.stderr + "\n" + proc.stdout)
        return False, lowered
    lowered.write_text(proc.stdout)
    return True, lowered


def collect_yosys_metrics(netlist: Path, pre_netlist: Path, mapped_netlist: Path,
                          word_ltp: Path, gate_ltp: Path, scc_rpt: Path, top: str,
                          check_rpt: Path | None = None) -> dict:
    qor = summarize_netlist(netlist, top)
    missing_reports: list[str] = []

    pre_ff_bits: int | None = None
    if pre_netlist.is_file():
        try:
            pre_ff_bits = summarize_netlist(pre_netlist, top)["ff_bits"]
        except (OSError, ValueError, KeyError, TypeError):
            missing_reports.append("pre_opt_netlist")
    else:
        missing_reports.append("pre_opt_netlist")

    if mapped_netlist.is_file():
        try:
            flat_info = analyze_mapped_netlist(mapped_netlist, top)
        except (OSError, ValueError, KeyError, TypeError):
            missing_reports.append("mapped_netlist")
            flat_info = {
                "stuck_output_bits": None,
                "undriven_output_bits": None,
                "stuck_outputs": None,
                "max_fanout": None,
                "fanout_top": None,
            }
    else:
        missing_reports.append("mapped_netlist")
        flat_info = {
            "stuck_output_bits": None,
            "undriven_output_bits": None,
            "stuck_outputs": None,
            "max_fanout": None,
            "fanout_top": None,
        }

    w_matches = LTP_RE.findall(word_ltp.read_text(errors="replace")) if word_ltp.is_file() else []
    g_matches = LTP_RE.findall(gate_ltp.read_text(errors="replace")) if gate_ltp.is_file() else []
    scc_matches = SCC_RE.findall(scc_rpt.read_text(errors="replace")) if scc_rpt.is_file() else []

    if w_matches:
        word_depth: int | None = max(int(x) for x in w_matches)
    else:
        word_depth = None
        missing_reports.append("word_ltp")

    if g_matches:
        gate_depth: int | None = max(int(x) for x in g_matches)
    else:
        gate_depth = None
        missing_reports.append("gate_ltp")

    if scc_matches:
        comb_loops: int | None = sum(int(x) for x in scc_matches)
    else:
        comb_loops = None
        missing_reports.append("scc_loops")

    check_problems = multi_driver_nets = None
    check_issues = []
    if check_rpt is not None:
        chk_text = check_rpt.read_text(errors="replace") if check_rpt.is_file() else ""
        if counts := CHECK_FOUND_RE.findall(chk_text):
            check_problems = sum(map(int, counts))
            multi_driver_nets = len(MULTI_DRIVER_RE.findall(chk_text))
            if issue := re.search(r"(?im)^[ \t]*(?:Warning|Error):.*(?:\n[ \t]+[^\n]+)*", chk_text):
                check_issues.append(issue[0].strip())
        else:
            missing_reports.append("check_rpt")

    if pre_ff_bits is None:
        pruned_ff_bits: int | None = None
        pruned_ff_pct: float | None = None
    else:
        pruned_ff_bits = max(0, pre_ff_bits - qor["ff_bits"])
        pruned_ff_pct = round((pruned_ff_bits / pre_ff_bits * 100.0) if pre_ff_bits > 0 else 0.0, 1)

    qor.update({
        "word_depth": word_depth,
        "gate_depth": gate_depth,
        "comb_loops": comb_loops,
        "multi_driver_nets": multi_driver_nets,
        "check_problems": check_problems,
        "check_issues": check_issues,
        "pre_opt_ff_bits": pre_ff_bits,
        "pruned_ff_bits": pruned_ff_bits,
        "pruned_ff_pct": pruned_ff_pct,
        "missing_reports": missing_reports,
        **flat_info,
    })
    qor["logic_depth"] = qor["word_depth"]
    return qor


def _execute_yosys(yosys: str, read_cmd: list[str], hier_cmd: list[str], top: str,
                   params: dict[str, str], out: Path, project: Path,
                   log_path: Path, apply_params: bool) -> tuple[int, dict | None]:
    script = out / "pre_synth.ys"
    pre_netlist = out / "pre_opt_netlist.json"
    netlist = out / "elaborated.json"
    mapped_netlist = out / "mapped_flat.json"
    check_rpt = out / "check.rpt"
    word_ltp = out / "word_ltp.rpt"
    gate_ltp = out / "gate_ltp.rpt"
    scc_rpt = out / "scc_loops.rpt"

    for stale in (pre_netlist, netlist, mapped_netlist, check_rpt, word_ltp, gate_ltp, scc_rpt):
        if stale.exists():
            stale.unlink()

    # Yosys runs inside `out` and writes outputs by bare file name. Older Yosys
    # releases (e.g. 0.52) keep the quotes of `tee -o "path"` as part of the
    # file name, so quoted absolute paths break there; bare names also stay
    # safe when the output directory contains spaces. Inputs are absolute.
    lines = [" ".join(read_cmd)]
    if apply_params:
        lines.extend(f"chparam -set {k} {v} {top}" for k, v in params.items())
    lines.extend([
        " ".join(hier_cmd),
        "proc",
        f"write_json {pre_netlist.name}",
        "opt; memory -nomap; opt",
        f"tee -o {check_rpt.name} check",
        f"write_json {netlist.name}",
        "flatten; opt",
        f"tee -o {scc_rpt.name} scc",
        f"tee -o {word_ltp.name} ltp -noff",
        "techmap; opt -fast",
        f"write_json {mapped_netlist.name}",
        f"tee -o {gate_ltp.name} ltp -noff",
    ])
    # The .ys parser treats quoted options as filenames. Tcl passes each flag
    # unchanged as one argument, including paths with spaces.
    use_tcl = any(arg.startswith(('"-I', '"-D')) for arg in read_cmd)
    if use_tcl:
        lines[0] = "yosys " + lines[0].replace("$", r"\$").replace("[", r"\[")
        lines[1:] = ["yosys {" + line + "}" for line in lines[1:]]
    script.write_text("\n".join(lines) + "\n")

    rc = run_cmd([yosys, "-c" if use_tcl else "-s", str(script)], log_path, cwd=out)
    if rc != 0 or not netlist.is_file():
        return rc, None

    qor = collect_yosys_metrics(
        netlist, pre_netlist, mapped_netlist, word_ltp, gate_ltp, scc_rpt, top, check_rpt=check_rpt
    )
    return rc, qor


def run_yosys(inputs: Filelist, sv_sources: list[Path], top: str, params: dict[str, str],
              out: Path, project: Path, sv2v_mode: str) -> tuple[dict, dict | None]:
    yosys = shutil.which("yosys")
    if not yosys:
        return {"status": "missing", "mode": "none"}, None

    sv2v_exe = shutil.which("sv2v")
    ys_ver = tool_version([yosys, "-V"])

    def build_native_cmds() -> tuple[list[str], list[str]]:
        rcmd = ["read_verilog", "-sv"]
        rcmd += [_ys_quote(f"-I{p}") for p in inputs.include_dirs]
        rcmd += [_ys_quote(f"-D{d}") for d in inputs.defines]
        rcmd += [_ys_quote(str(p)) for p in sv_sources]
        hcmd = [f"hierarchy -check -top {top}"]
        for libdir in inputs.library_dirs:
            hcmd.append(f"-libdir {_ys_quote(str(libdir))}")
        return rcmd, hcmd

    def run_with_sv2v(reason: str) -> tuple[dict, dict | None]:
        assert sv2v_exe is not None
        ok, lowered = _run_sv2v(sv2v_exe, inputs, sv_sources, out, project)
        if not ok:
            return {"status": "fail", "mode": reason, "returncode": 1, "version": ys_ver}, None
        rcmd = ["read_verilog", _ys_quote(str(lowered))]
        hcmd = [f"hierarchy -check -top {top}"]
        try:
            rc, qor = _execute_yosys(yosys, rcmd, hcmd, top, params, out, project,
                                     out / "yosys.log", apply_params=True)
            return {"status": "pass" if rc == 0 else "fail", "mode": reason, "returncode": rc, "version": ys_ver}, qor
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"status": "fail", "mode": reason, "returncode": 1, "analysis_error": str(exc), "version": ys_ver}, None

    if sv2v_mode == "on":
        if not sv2v_exe:
            return {"status": "fail", "mode": "sv2v-missing", "returncode": 1,
                    "analysis_error": "--sv2v=on requested but sv2v is not installed", "version": ys_ver}, None
        return run_with_sv2v("sv2v")

    rcmd, hcmd = build_native_cmds()
    try:
        rc, qor = _execute_yosys(yosys, rcmd, hcmd, top, params, out, project,
                                 out / "yosys.log", apply_params=True)
        if rc == 0 and qor is not None:
            return {"status": "pass", "mode": "native", "returncode": 0, "version": ys_ver}, qor
    except (OSError, ValueError, KeyError, TypeError) as exc:
        rc = 1
        err_msg = str(exc)
    else:
        err_msg = ""

    if sv2v_mode == "auto" and sv2v_exe:
        (out / "yosys_native_fail.log").write_text((out / "yosys.log").read_text(errors="replace")
                                                  if (out / "yosys.log").exists() else err_msg)
        return run_with_sv2v("sv2v-fallback")

    res = {"status": "fail", "mode": "native", "returncode": rc, "version": ys_ver}
    yosys_error = first_yosys_error(out / "yosys.log")
    if yosys_error:
        res["error"] = yosys_error
    if err_msg:
        res["analysis_error"] = err_msg
    elif sv2v_mode == "auto" and not sv2v_exe and is_parse_error(yosys_error):
        res["hint"] = "native Yosys SV parse failed; installing sv2v enables automatic SV lowering fallback"
    return res, None


def first_yosys_error(log_path: Path) -> str | None:
    """Return the first Yosys ERROR line (plus its continuation) so failures explain themselves."""
    if not log_path.is_file():
        return None
    lines = log_path.read_text(errors="replace").splitlines()
    for idx, line in enumerate(lines):
        if "ERROR:" in line:
            extra = [ln.strip() for ln in lines[idx + 1: idx + 3] if ln.strip() and not ln.startswith("End of script")]
            return " ".join([line.strip(), *extra])[:400]
    return None


def is_parse_error(message: str | None) -> bool:
    text = (message or "").lower()
    return any(key in text for key in ("syntax error", "parse", "unexpected", "not supported"))


def config_diff_notes(prev_summary: dict, cur_config: dict) -> list[str]:
    old_cfg = (prev_summary.get("build") or {}).get("config") or {}
    notes: list[str] = []
    for key in ("top", "parameters", "defines"):
        if key in old_cfg and old_cfg.get(key) != cur_config.get(key):
            notes.append(f"{key}: {old_cfg.get(key)} -> {cur_config.get(key)}")
    return notes


def format_delta(row: dict) -> str:
    delta = row.get("delta")
    if delta is None:
        return "n/a"
    if delta == 0:
        return "0 (0.0%)"
    sign = "+" if delta > 0 else ""
    pct = row.get("delta_pct")
    pct_str = "new" if pct is None else f"{sign}{pct:.1f}%"
    return f"{sign}{delta} ({pct_str})"


def _has_valid_int_limit(limits: dict, key: str) -> bool:
    val = limits.get(key)
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def evaluate_structural_gate(qor: dict, budget: dict | None, allow_latches: list[str]) -> list[str]:
    """Enforce default silicon-safety structural gates even when --budget is omitted."""
    failures: list[str] = []
    missing = list(qor.get("missing_reports") or [])
    if missing:
        failures.append(f"missing required Yosys report(s): {', '.join(missing)} (NOT_RUN)")

    waived_bits = 0
    unwaived_bits = 0
    for item in qor.get("latch_inventory") or []:
        width = int(item.get("width", 0))
        fields = (str(item.get("path", "")), str(item.get("instance", "")), str(item.get("module", "")))
        if allow_latches and any(fnmatch.fnmatchcase(val, pat) for pat in allow_latches for val in fields):
            waived_bits += width
        else:
            unwaived_bits += width
    if not qor.get("latch_inventory") and (qor.get("latch_bits") or 0) > 0:
        unwaived_bits = int(qor["latch_bits"])
    qor["waived_latch_bits"] = waived_bits
    qor["unwaived_latch_bits"] = unwaived_bits

    limits = (budget.get("limits") or budget.get("audit") or {}) if isinstance(budget, dict) else {}
    if not isinstance(limits, dict):
        limits = {}

    if unwaived_bits > 0 and not _has_valid_int_limit(limits, "latch_bits_max"):
        failures.append(f"unwaived inferred latch bits detected ({unwaived_bits} bits)")
    comb_loops = qor.get("comb_loops")
    if comb_loops is not None and comb_loops > 0 and not _has_valid_int_limit(limits, "comb_loops_max"):
        failures.append(f"combinational loop(s) detected (comb_loops={comb_loops})")
    if qor.get("check_problems"):
        detail = " ".join(qor.get("check_issues", []))
        failures.append(f"Yosys check reported {qor['check_problems']} problem(s). {detail}".rstrip())
    elif qor.get("multi_driver_nets"):
        failures.append(f"multiple conflicting driver(s) detected by Yosys check ({qor['multi_driver_nets']})")
    undriven = qor.get("undriven_output_bits")
    if undriven is not None and undriven > 0 and not _has_valid_int_limit(limits, "undriven_output_bits_max"):
        failures.append(f"undriven top output bit(s) detected (undriven_output_bits={undriven})")
    return failures


def collect_warnings(out: Path, lint_res: dict, yosys_res: dict) -> list[str]:
    warnings: list[str] = []
    logs = {"verilator": ["verilator.log"], "iverilog": ["iverilog_lint.log"]}.get(lint_res["tool"], [])
    if yosys_res["status"] in ("pass", "fail"):
        logs.append("yosys.log")
    for log_name in logs:
        lp = out / log_name
        if lp.is_file():
            for line in lp.read_text(errors="replace").splitlines():
                if re.search(r"%Warning-|\bwarning:|%Error-", line, re.I):
                    warnings.append(f"{log_name}: {line.strip()}")
    warnings.sort(key=lambda line: not HIGH_RISK_RE.search(line))
    return warnings[:80]


def print_human_report(summary: dict, out_dir: Path) -> None:
    top = summary["top"]
    mode = summary.get("mode", "full")
    gate_status = summary["gate"]["status"].upper()
    l_info = summary["tools"]["lint"]
    g_info = summary["tools"].get("static_guards") or {}
    y_info = summary["tools"]["yosys"]
    s_info = summary["tools"].get("verible") or {}
    lint_label = l_info.get("tool", "lint").capitalize()
    guard_str = (
        f" | Static Guards: {g_info['status'].upper()}"
        + (f" ({len(g_info.get('findings', []))} findings)" if g_info.get("findings") else "")
        if g_info.get("status")
        else ""
    )
    style_str = (
        f" | Style (Verible): {s_info.get('findings', 0)} notes"
        if s_info.get("status") == "advisory"
        else ""
    )
    mode_tag = " [STATIC-ONLY]" if mode == "static-only" else ""
    print(f"=== Pre-Synthesis RTL Check: {top}{mode_tag} [{gate_status}] ===")
    if mode == "static-only":
        print(
            f"Static Guards: {g_info.get('status', 'not_run').upper()} "
            f"({g_info.get('files_checked', 0)} files, {len(g_info.get('findings', []))} findings; "
            f"raw source scan, no macro/ifdef expansion) | Lint: NOT_RUN | Yosys: NOT_RUN"
        )
    else:
        print(
            f"Lint ({lint_label}): {l_info['status'].upper()}"
            + (f" ({l_info.get('warnings', 0)} warnings)" if l_info.get("warnings") is not None else "")
            + guard_str
            + f" | Elab/Synth (Yosys/{y_info.get('mode', 'native')}): {y_info['status'].upper()}"
            + style_str
        )

    if g_info.get("findings"):
        print("\nCross-Tool Static Guard Failures:")
        for item in g_info["findings"][:10]:
            print(f"  STATIC FAIL [{item['rule']}] {item['file']}:{item['line']}: {item['message']}")

    qor = summary.get("qor")
    trend = summary.get("baseline")
    if qor is None:
        for reason in summary["gate"]["failures"]:
            print(f"  FAIL: {reason}")
        if y_info.get("error"):
            print(f"  YOSYS ({y_info.get('version') or 'unknown version'}): {y_info['error']}")
        if y_info.get("hint"):
            print(f"  HINT: {y_info['hint']}")
        filename = "static_summary.json" if mode == "static-only" else "qor_summary.json"
        print(f"Artifacts: {out_dir / filename}")
        return

    if qor.get("missing_reports"):
        print(f"  CRITICAL: Missing required Yosys report(s): {', '.join(qor['missing_reports'])} (NOT_RUN)")
    if (qor.get("unwaived_latch_bits", qor.get("latch_bits") or 0)) > 0:
        latch_paths = ", ".join(item["path"] for item in (qor.get("latch_inventory") or [])[:5])
        print(f"  FAIL: {qor['unwaived_latch_bits']} unwaived latch bit(s) inferred! ({latch_paths})")
    if (qor.get("comb_loops") or 0) > 0:
        print(f"  FAIL: {qor['comb_loops']} combinational loop(s) (SCC) detected!")
    if (qor.get("undriven_output_bits") or 0) > 0:
        ports = ", ".join(f"{item['port']}={item['sample']}" for item in (qor.get("stuck_outputs") or [])[:5])
        print(f"  FAIL: {qor['undriven_output_bits']} undriven top output bit(s) (x/z)! ({ports})")
    if (qor.get("stuck_output_bits") or 0) > 0:
        ports = ", ".join(f"{item['port']}={item['sample']}" for item in (qor.get("stuck_outputs") or [])[:5])
        print(f"  CRITICAL (Dead-Logic Guard): {qor['stuck_output_bits']} constant-tied top output bit(s)! ({ports})")
    if ((qor.get("pre_opt_ff_bits") or 0) >= 8 and (qor.get("pruned_ff_pct") or 0.0) >= 50.0
            and qor["pruned_ff_bits"] > (qor.get("memory_bits") or 0)):
        print(
            f"  CRITICAL (Pruned-FF Guard): {qor['pruned_ff_bits']}/{qor['pre_opt_ff_bits']} FF bits "
            f"({qor['pruned_ff_pct']}%) folded away during opt — check enable/valid polarity!"
        )

    labels = [
        ("ff_bits", "FF bits"),
        ("reset_ff_bits", "Reset FF bits"),
        ("latch_bits", "Latch bits"),
        ("comb_loops", "Comb loops (SCC)"),
        ("undriven_output_bits", "Undriven output bits"),
        ("stuck_output_bits", "Stuck output bits"),
        ("max_fanout", "Max non-clk/rst fanout"),
        ("memory_bits", "Memory bits"),
        ("memory_objects", "Memory banks/objs"),
        ("gate_depth", "Gate depth (techmap)"),
        ("word_depth", "Word depth (RTL ops)"),
        ("mux_data_bits", "Mux data bits"),
        ("multiply", "Op: multiply"),
        ("add_sub", "Op: add/sub"),
        ("compare", "Op: compare"),
        ("shift", "Op: shift"),
        ("divide_mod", "Op: div/mod"),
    ]
    hide_zero = {
        "multiply", "compare", "shift", "divide_mod", "memory_bits", "memory_objects",
        "latch_bits", "comb_loops", "stuck_output_bits", "undriven_output_bits",
    }

    if trend and trend.get("metrics"):
        by_name = {r["metric"]: r for r in trend["metrics"]}
        if trend.get("config_notes"):
            print("  Note (config changed vs baseline): " + "; ".join(trend["config_notes"]))
        print(f"\n  {'Metric':<22} {'Prev':>10} {'Current':>10} {'Delta':>18}")
        print(f"  {'-'*22} {'-'*10} {'-'*10} {'-'*18}")
        for key, title in labels:
            r = by_name.get(key)
            if not r:
                continue
            cur = r["current"]
            prev = r["baseline"]
            if key in hide_zero and cur == 0 and (prev in (None, 0)):
                continue
            prev_s = "NOT_RUN" if prev is None else str(prev)
            cur_s = "NOT_RUN" if cur is None else str(cur)
            print(f"  {title:<22} {prev_s:>10} {cur_s:>10} {format_delta(r):>18}")
    else:
        ops = qor.get("operator_groups", {})
        print(f"\n  {'Metric':<22} {'Value':>10}")
        print(f"  {'-'*22} {'-'*10}")
        for key, title in labels:
            val = qor[key] if key in qor else ops.get(key)
            if key in hide_zero and val == 0:
                continue
            val_s = "NOT_RUN" if val is None else str(val)
            print(f"  {title:<22} {val_s:>10}")

    ledger = qor.get("instance_ledger") or []
    if ledger:
        print("\nInstance Hardware Ledger (top 10 by FF/Mem):")
        print(f"  {'Instance':<32} {'Module':<20} {'FF(Rst)':>11} {'Latch':>5} {'MemBits':>8} {'Mul':>4} {'Shf':>4} {'MuxBits':>8}")
        print(f"  {'-'*32} {'-'*20} {'-'*11} {'-'*5} {'-'*8} {'-'*4} {'-'*4} {'-'*8}")
        for row in ledger[:10]:
            inst_s = row["instance"][-32:]
            mod_s = row["module"][:20]
            ff_s = f"{row['ff_bits']}({row['reset_ff_bits']})"
            ops_r = row.get("operators") or {}
            print(
                f"  {inst_s:<32} {mod_s:<20} {ff_s:>11} {row['latch_bits']:>5} "
                f"{row['memory_bits']:>8} {ops_r.get('multiply', 0):>4} "
                f"{ops_r.get('shift', 0):>4} {row['mux_data_bits']:>8}"
            )

    for mem in qor.get("memory_inventory", [])[:5]:
        rd, wr = mem["read_ports"], mem["write_ports"]
        ports = f"{rd}R/{wr}W" if rd is not None and wr is not None else "ports unknown"
        print(f"  Memory {mem['path']}: {mem['depth']} x {mem['width']} ({ports})")
    if boxes := qor.get("blackbox_inventory"):
        print("  Black boxes: " + ", ".join(f"{b['path']} ({b['cell_type']})" for b in boxes[:5]))
    for kind, threshold in (("multiply", 16), ("mux", 32)):
        ops = (op for op in qor.get("operator_inventory", []) if op["operation"] == kind)
        widest = max(ops, key=lambda op: max(op["a_width"], op["b_width"]), default=None)
        if widest and max(widest["a_width"], widest["b_width"]) >= threshold:
            size = (f"{widest['a_width']} x {widest['b_width']} -> {widest['y_width']}"
                    if kind == "multiply" else str(widest["y_width"]))
            print(f"  Widest {kind}: {widest['instance']} ({size} bits)")

    if qor.get("fanout_top") and (qor.get("max_fanout") or 0) >= 32:
        top_nets = ", ".join(f"{item['net']}({item['fanout']})" for item in qor["fanout_top"][:3])
        print(f"\nTop Fanout Nets: {top_nets}")

    if summary.get("budget"):
        b_res = summary["budget"]
        print(f"\nQoR Budget Check: {b_res['status'].upper()} ({len(b_res['checks'])} rules)")
        for fail in b_res.get("failures", []):
            print(f"  BUDGET FAIL: {fail['name']} (actual={fail.get('actual')}, {fail.get('rule')}={fail.get('limit')} {fail.get('reason', '')})")

    if summary["gate"]["failures"]:
        print("\nGate Failures:")
        for reason in summary["gate"]["failures"]:
            print(f"  - {reason}")

    if summary["warnings"]:
        print(f"\nTop Warnings ({len(summary['warnings'])}):")
        for w in summary["warnings"][:6]:
            print(f"  - {w}")

    if s_info.get("sample"):
        print(f"\nStyle Advisories (Verible, {s_info['findings']} total):")
        for sline in s_info["sample"][:4]:
            print(f"  - {sline}")

    print(f"\nArtifacts: {out_dir / 'qor_summary.json'} | History: {out_dir / 'qor_history.jsonl'}")


def append_history(out_dir: Path, summary: dict) -> None:
    qor = summary.get("qor")
    if not qor:
        return
    ops = qor.get("operator_groups") or {}
    entry = {
        "timestamp": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "top": summary["top"],
        "source_key": summary["build"]["source_key"][:12],
        "parameters": summary["build"]["config"]["parameters"],
        "lint_warnings": summary["tools"]["lint"].get("warnings", 0),
        "ff_bits": qor["ff_bits"],
        "reset_ff_bits": qor.get("reset_ff_bits"),
        "latch_bits": qor["latch_bits"],
        "comb_loops": qor.get("comb_loops"),
        "undriven_output_bits": qor.get("undriven_output_bits"),
        "stuck_output_bits": qor.get("stuck_output_bits"),
        "max_fanout": qor.get("max_fanout"),
        "memory_bits": qor["memory_bits"],
        "gate_depth": qor["gate_depth"],
        "word_depth": qor["word_depth"],
        "mux_data_bits": qor["mux_data_bits"],
        "multiply": ops.get("multiply", 0),
        "add_sub": ops.get("add_sub", 0),
    }
    with (out_dir / "qor_history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def main() -> int:
    args = parse_args()
    if not IDENTIFIER.fullmatch(args.top):
        raise SystemExit(f"Invalid --top {args.top!r}")

    explicit_base = Path(args.base_dir).expanduser().resolve() if args.base_dir else None
    inputs = (parse_filelist(Path(args.filelist).expanduser().resolve(), base_dir=explicit_base)
              if args.filelist else Filelist([], [], [], [], [], [], base_dir=explicit_base))
    project = inputs.base_dir or Path.cwd()
    for name in args.files:
        src = Path(name).expanduser().resolve()
        if not src.is_file():
            raise SystemExit(f"Missing RTL file: {src}")
        if src not in inputs.files:
            inputs.files.append(src)
    params = parse_params(args.param)
    out = Path(args.out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    summary_file = out / ("static_summary.json" if args.static_only else "qor_summary.json")
    last_good = out / "last_good_summary.json"
    prev_summary = None
    if not args.static_only:
        if args.baseline:
            bpath = Path(args.baseline).expanduser().resolve()
            if not bpath.is_file():
                raise SystemExit(f"Missing baseline file: {bpath}")
            prev_summary = json.loads(bpath.read_text())
            if prev_summary.get("gate", {}).get("status", "pass") != "pass":
                raise SystemExit(f"Baseline did not pass: {bpath}")
        elif not args.no_auto_baseline:
            bpath = last_good if last_good.is_file() else summary_file
            if bpath.is_file():
                try:
                    prior = json.loads(bpath.read_text())
                except (OSError, json.JSONDecodeError):
                    prior = {}
                if prior.get("gate", {}).get("status") == "pass" and prior.get("qor"):
                    prev_summary = prior
                    if bpath == summary_file:
                        shutil.copyfile(summary_file, last_good)

    # Depfiles may contain included RTL fragments, never compile those separately.
    units = resolve_library_files(inputs.files, inputs.library_dirs, inputs.libexts)
    if args.static_only:
        sources = units
        lint_res = {"tool": "none", "status": "not_run", "warnings": None}
        verible_res = {"status": "not_run", "findings": None}
        yosys_res, qor = {"status": "not_run", "mode": "none"}, None
        budget = None
    else:
        budget = load_yaml(Path(args.budget).expanduser().resolve()) if args.budget else None
        lint_res, sources = run_lint(inputs, units, args.top, params, out, project, args.skip_lint, args.strict_lint)
        verible_res = run_verible_style(units, out, project, args.style)
        yosys_res, qor = run_yosys(inputs, units, args.top, params, out, project, args.sv2v)

    guard_res = (
        {"status": "skipped", "files_checked": 0, "findings": []}
        if args.skip_static_guards else run_static_guards(sources, project)
    )
    structural_failures = evaluate_structural_gate(qor, budget, args.allow_latch) if qor is not None else []

    source_rows = [{"path": relative(p, project), "digest": digest(p)} for p in sources if p.is_file()]
    cur_config = {
        "top": args.top,
        "parameters": params,
        "defines": inputs.defines,
        "ignored_options": inputs.ignored_options,
        "sources": [relative(p, project) for p in inputs.files],
        "include_dirs": [relative(p, project) for p in inputs.include_dirs],
        "library_dirs": [relative(p, project) for p in inputs.library_dirs],
    }

    tools_block = {
        "lint": lint_res,
        "static_guards": guard_res,
        "verilator": lint_res if args.static_only or lint_res.get("tool") == "verilator" else {"status": "missing", "warnings": 0},
        "verible": verible_res,
        "yosys": yosys_res,
    }

    summary = {
        "format": FORMAT_VERSION,
        "mode": "static-only" if args.static_only else "full",
        "top": args.top,
        "tools": tools_block,
        "qor": qor,
        "build": {
            "source_key": digest(source_rows),
            "config": cur_config,
            "source_files": source_rows,
        },
        "budget": check_budget(budget, qor) if (budget is not None and qor is not None) else None,
        "baseline": None,
    }

    if args.static_only:
        summary["scope"] = "raw source scan (no macro/ifdef expansion)"

    if prev_summary and (isinstance(prev_summary.get("qor"), dict) or isinstance(prev_summary.get("hardware"), dict)) and qor is not None:
        trend = compare_baseline(prev_summary, qor, budget)
        trend["config_notes"] = config_diff_notes(prev_summary, cur_config)
        summary["baseline"] = trend

    b_limits = (budget.get("limits") or budget.get("audit") or {}) if isinstance(budget, dict) else {}
    has_reg_limits = isinstance(b_limits, dict) and bool(b_limits.get("regression_pct_max"))

    summary["warnings"] = collect_warnings(out, lint_res, yosys_res)

    failures = []
    if lint_res["status"] == "fail":
        failures.append(f"{lint_res.get('tool', 'lint')} lint/elaboration failed")
    if guard_res["status"] == "not_run":
        failures.append("cross-tool static guards NOT_RUN (no RTL files scanned)")
    elif guard_res["status"] == "fail":
        failures.append(f"cross-tool static guards failed ({len(guard_res['findings'])} finding(s))")
    if yosys_res["status"] == "fail":
        failures.append("yosys elaboration/synthesis failed")
    if yosys_res["status"] == "missing":
        failures.append("yosys not installed in PATH")
    failures.extend(structural_failures)
    if summary.get("budget") and summary["budget"]["status"] == "fail":
        failures.append("QoR budget violated")
    if has_reg_limits and summary.get("baseline") is None:
        failures.append("regression_pct_max configured but no baseline available (NOT_RUN)")
    if summary.get("baseline") and summary["baseline"]["status"] == "fail":
        failures.append("baseline regression limit exceeded")

    summary["gate"] = {"status": "fail" if failures else "pass", "failures": failures}
    payload = json.dumps(summary, indent=2) + "\n"
    summary_file.write_text(payload)
    if not args.static_only:
        if summary["gate"]["status"] == "pass":
            last_good.write_text(payload)
        append_history(out, summary)

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print_human_report(summary, out)

    if yosys_res["status"] == "missing":
        return 2
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
