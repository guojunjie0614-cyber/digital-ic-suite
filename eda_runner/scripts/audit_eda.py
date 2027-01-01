#!/usr/bin/env python3
"""Offline deterministic auditor for front-end commercial EDA runs (DC, VCS, SAIF, Formality LEC).

Verdict precedence: FAIL (1) > NOT_RUN (2) > INCOMPARABLE (2) > PASS (0).
Never treats process exit code 0 or missing evidence as a passing hardware run.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.dont_write_bytecode = True

STATUS_EXIT = {
    "pass": 0,
    "fail": 1,
    "not_run": 2,
    "incomparable": 2,
}

# --- DC regexes ---
DC_ERROR_RE = re.compile(r"^\s*Error\s*:", re.IGNORECASE | re.MULTILINE)
DC_CODE_RE = re.compile(r"\((PWR-191|PWR-132|TIM-134|TIM-050|OPT-1206|LINK-\d+|ELAB-\d+)\)")
DC_PREFLIGHT_DONE_RE = re.compile(
    r"DC PREFLIGHT COMPLETE|Link\s+succeeded|Linking\s+design",
    re.IGNORECASE,
)
DC_CHECK_TIMING_RAN_RE = re.compile(
    r"Information:\s*Checking\s+'?(?:no_clock|unconstrained_endpoints|loops|generated_clocks)\b",
    re.IGNORECASE,
)
DC_WNS_SLACK_RE = re.compile(r"Critical Path Slack\s*:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
DC_VIOL_PATHS_RE = re.compile(r"(?:Number|No\.) of Violating Paths\s*:\s*(\d+)", re.IGNORECASE)
DC_DESIGN_WNS_RE = re.compile(r"Design\s+WNS\s*:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)
DC_TOTAL_AREA_RE = re.compile(r"^[ \t]*(?:Total )?Cell Area\s*:\s*(\d+(?:\.\d+)?)", re.I | re.M)
DC_MACRO_AREA_RE = re.compile(r"Macro/Black Box area\s*:\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
DC_ICG_PCT_RE = re.compile(r"Percent of Gated registers\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*%", re.IGNORECASE)
DC_ICG_GATED_RE = re.compile(r"Number of Gated registers\s*[:|]\s*(\d+)(?:\s*\(([\d.]+)%\))?", re.I)
DC_ICG_ELEM_RE = re.compile(r"Number of Clock gating elements\s*[:|]\s*(\d+)", re.I)
DC_CHECK_TIMING_COUNT_RE = re.compile(
    r"There (?:are|is)\s+(\d+)\s+(register/latch pins? with no clock|endpoints? which (?:are|is) not constrained|"
    r"unconstrained endpoints?|combinational loops?)",
    re.IGNORECASE,
)
DC_NO_VIOLATIONS_RE = re.compile(r"no violations found|no violated constraints|no violators found", re.I)
DC_VIOLATED_RE = re.compile(r"\(VIOLATED(?:\s*:[^)]*)?\)", re.I)
DC_LATCH_COUNT_RE = re.compile(r"Number of level-sensitive(?: registers| latches)?\s*:\s*(\d+)", re.I)
DC_LATCH_HEADER_RE = re.compile(
    r"^(?:#|[-=*\s]+$|(?:Report|Design|Version|Date|Library)\s*:|(?:(?:Warning|Information):\s*)?No objects matched\b|"
    r"all_registers\s+-level_sensitive|(?:Latch|Cell)(?: Name)?\s*$)",
    re.IGNORECASE,
)
DC_REF_ROW_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_$]*)\s+([A-Za-z0-9_.\-/]+)\s+([0-9]+(?:\.[0-9]+)?)\s+(\d+)\s+([0-9]+(?:\.[0-9]+)?)\b"
)
MACRO_SPEC_RE = re.compile(r"^(.+?)(>=|<=|=)(\d+)$")

# --- VCS regexes ---
DEFAULT_VCS_PASS_PATTERN = r"(?m)^\s*(?:\[[^\]]+\]\s*)?(?:(?:TEST|SIM(?:ULATION)?|CASE\s+\S+)\s+)?PASS(?:ED)?(?:\b|[:!\s])"
VCS_FATAL_PATTERNS = (
    ("initreg", re.compile(r"Warning-\[VICSE\]")),
    ("mismatches", re.compile(r"\bmismatches\s*[:=]\s*[1-9]\d*\b", re.I)),
    ("fatal", re.compile(r"\$fatal\b|\bFatal\s*[-:]|\bUVM_FATAL\s*:\s*[1-9]\d*", re.IGNORECASE)),
    ("error", re.compile(r"^[ \t]*Error-\[|\bError\s*:|\bUVM_ERROR\b(?![ \t]*:[ \t]*0+[ \t]*$)", re.I | re.M)),
    ("assert", re.compile(r"\bASSERT(?:ION)?\s+FAILED\b|Assertion\s+\S+\s+failed", re.IGNORECASE)),
    (
        "timeout",
        re.compile(
            r"\b(?:SIM(?:ULATION)?\s+TIMEOUT|"
            r"TIMEOUT\s*(?:ERROR|EXCEEDED|REACHED|OCCURRED|AT\b|:)|"
            r"WATCHDOG\s*(?:TIMEOUT|EXPIRED|FIRED|TRIGGERED|ERROR|FAIL(?:ED)?)|"
            r"(?<!\b0\s)DEADLOCK\b)",
            re.IGNORECASE,
        ),
    ),
    ("sim_fail", re.compile(r"\bFAIL\s*:|\bSIMULATION\s+FAILED\b|(?<!\b0\s)\bTEST\s+FAILED\b", re.IGNORECASE)),
)

# --- SAIF / Power regexes ---
SAIF_RATIO_RE = re.compile(
    r"^[ \t|]*(?:(?:Total|Annotated)\s+)?(Primary Inputs|Input Ports|Ports|Pins|Nets)"
    r"\s*[:|]?\s*(\d+)\s*/\s*(\d+)\s*\([\d.]+\s*%\)", re.I | re.M
)
SAIF_ANNOT_RE = re.compile(
    r"\bAnnotated\s+(\d+)\s+out\s+of\s+(\d+)\s+(ports?|pins?|nets?)\b", re.I
)
# DC report_saif columns: directly annotated, default, propagated, total.
SAIF_DC_RE = re.compile(
    r"^[ \t]*(Ports|Pins|Nets)[ \t]+(\d+)\s*\([\d.]+%\)"
    r"(?:[ \t]+\d+\s*\([\d.]+%\)){2}[ \t]+(\d+)[ \t]*$", re.I | re.M
)
SAIF_PCT_KV_RE = re.compile(
    r"\b(ports?|pins?|nets?)\s+(?:annotation|coverage)\s*[:=]\s*(\d+(?:\.\d+)?)\s*%", re.I
)
POWER_TOTAL_ONLY_RE = re.compile(
    r"\bTotal\s+Power\s*=\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\b",
    re.IGNORECASE,
)
POWER_DYNAMIC_RE = re.compile(
    r"\bTotal\s+Dynamic\s+Power\s*=\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\b",
    re.IGNORECASE,
)
POWER_LEAKAGE_RE = re.compile(
    r"\bCell\s+Leakage\s+Power\s*=\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\b",
    re.IGNORECASE,
)
POWER_TABLE_TOTAL_RE = re.compile(
    r"^\s*Total\s+([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\s+"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\s+"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)\s+"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?\d+)?)\s*(pW|nW|uW|mW|W)",
    re.IGNORECASE | re.MULTILINE,
)

# --- Formality LEC regexes ---
LEC_SUCCEEDED_RE = re.compile(r"Verification\s+SUCCEEDED", re.IGNORECASE)
LEC_FAILED_RE = re.compile(r"Verification\s+(FAILED|INCONCLUSIVE)", re.IGNORECASE)
LEC_POINT_COUNT_RE = re.compile(
    r"^\s*(\d+)\s+(Passing|Failing|Aborted|Unverified|Uncompared)\s+compare\s+points",
    re.IGNORECASE | re.MULTILINE,
)
LEC_KV_COUNT_RE = re.compile(
    r"\b(Passing|Failing|Aborted|Unverified|Uncompared)(?:\s+compare\s+points)?\s*:\s*(\d+)",
    re.IGNORECASE,
)
LEC_BLACKBOX_RE = re.compile(
    r"Black[-\s]*box(?:ing)?\s+(?:module|design)\s+['\"]?(?:[^\s'\"]+/)?([A-Za-z_][A-Za-z0-9_$]*)",
    re.IGNORECASE,
)


def _verdict(failures: list[str], not_run: list[str], incomparable: list[str] | None = None) -> str:
    if failures:
        return "fail"
    if not_run:
        return "not_run"
    if incomparable:
        return "incomparable"
    return "pass"


def _read_optional(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    text = path.read_text(errors="replace")
    return text if text.strip() else None


def _power_to_mw(value: float, unit: str) -> float:
    scale = {
        "pw": 1e-9,
        "nw": 1e-6,
        "uw": 1e-3,
        "mw": 1.0,
        "w": 1e3,
    }
    return value * scale[unit.lower()]


def _parse_macro_spec(spec: str) -> tuple[str, str, int]:
    match = MACRO_SPEC_RE.match(spec.strip())
    if not match:
        raise SystemExit(f"Invalid --expect-macro {spec!r}; expected GLOB=N, GLOB>=N, or GLOB<=N")
    return match.group(1).strip(), match.group(2), int(match.group(3))


def _parse_dc_references(text: str) -> list[dict]:
    rows: list[dict] = []
    for line in text.splitlines():
        m = DC_REF_ROW_RE.match(line)
        if m:
            rows.append({
                "reference": m.group(1),
                "library": m.group(2),
                "unit_area": float(m.group(3)),
                "count": int(m.group(4)),
                "total_area": float(m.group(5)),
            })
    return rows


def dc_resources(text: str) -> dict:
    """Separate requested cap, explicit DC throttling and optimization ceiling."""
    asks = re.findall(r"^DC_REQUESTED_CORES (\d+)\s*$", text, re.M)
    limits = re.findall(r"requested (\d+) cores?\..*?use (\d+) cores?\. \(UIO-231\)", text, re.I)
    maxima = re.findall(r"maximum of (\d+) cores?\. \(OPT-1500\)", text, re.I)
    return {"requested_cores": int(asks[-1]) if asks else int(limits[-1][0]) if limits else None,
            "uio_231_count": text.count("(UIO-231)"),
            "reduced_to_cores": int(limits[-1][1]) if limits else None,
            "optimization_max_cores": max(map(int, maxima), default=None)}


def constraint_counts(text: str, *, minimize_leakage: bool = False) -> dict:
    """Classify report_constraint rows by section, including rounded-to-zero violations."""
    counts = {"drv": 0, "setup": 0, "hold": 0, "power": 0, "other": 0}
    section = "other"
    name = ""
    for row in text.splitlines():
        label = re.match(r"^\s*((?:min|max)_\w+(?:/\w+)?|recovery|removal|clock_gating_\w+)\b", row, re.I)
        if label:
            name = label[1].lower()
            if name in {"max_transition", "max_capacitance", "max_fanout"}:
                section = "drv"
            elif name in {"max_delay/setup", "max_delay"}:
                section = "setup"
            elif name in {"min_delay/hold", "min_delay"}:
                section = "hold"
            elif name in {"max_leakage_power", "max_dynamic_power", "max_total_power"}:
                section = "power"
            else:
                section = "other"
        if DC_VIOLATED_RE.search(row):
            # With no project power budget compile_ultra still minimizes leakage
            # against zero. Report that optimization goal apart from real limits.
            if (minimize_leakage and name == "max_leakage_power"
                    and re.search(r"(?:^|\s)0(?:\.0+)?\s+\S+\s+\S+\s+\(VIOLATED", row)):
                counts["leakage_objective"] = counts.get("leakage_objective", 0) + 1
            else:
                counts[section] += 1
    return counts


def audit_dc(args: argparse.Namespace) -> dict:
    log_path = Path(args.log).expanduser() if args.log else None
    rpt_dir = Path(args.reports_dir).expanduser() if args.reports_dir else None

    failures: list[str] = []
    not_run: list[str] = []
    warnings: list[str] = []
    metrics: dict = {
        "preflight_only": bool(args.preflight_only),
        "codes": {},
        "wns": None,
        "violating_paths": None,
        "total_cell_area": None,
        "macro_area": None,
        "drv_violations": None,
        "icg_elements": None,
        "icg_gated_registers": None,
        "icg_gated_pct": None,
        "latches": None,
        "macro_matches": {},
    }

    if args.exit_code is not None and args.exit_code != 0:
        failures.append(f"DC exited with non-zero exit code {args.exit_code}")

    if log_path is None and rpt_dir is None:
        not_run.append("at least one of --log or --reports-dir is required")
        return {
            "tool": "dc",
            "status": _verdict(failures, not_run),
            "failures": failures + not_run,
            "warnings": warnings,
            "metrics": metrics,
        }

    log_text = ""
    if log_path is not None:
        raw_log = _read_optional(log_path)
        if raw_log is None:
            not_run.append(f"DC log missing or empty: {log_path}")
        else:
            log_text = raw_log

    if rpt_dir is not None and not rpt_dir.is_dir():
        not_run.append(f"DC reports directory missing: {rpt_dir}")
        rpt_dir = None

    def read_rpt(name: str) -> str | None:
        return _read_optional(rpt_dir / name) if rpt_dir else None

    # 1. Scan DC log for hard errors and policy-override diagnostic codes.
    if DC_ERROR_RE.search(log_text):
        err_lines = [ln.strip() for ln in log_text.splitlines() if DC_ERROR_RE.match(ln)]
        failures.append(f"DC reported {len(err_lines)} Error line(s): {err_lines[0][:160]}")
    # dc_shell echoes Tcl guards and their error messages even on successful runs.
    if re.search(
        r"^[ \t]*(?:(?:Warning|Error|Information):[^\n]*)?(?:unresolved\s+reference|unable to resolve reference)",
        log_text, re.I | re.M,
    ):
        failures.append("unresolved reference detected in DC log")

    phase = "pre" if args.preflight_only else "post"
    stage_reports = "\n".join(read_rpt(r) or "" for r in (
        f"check_design_{phase}.rpt", f"check_timing_{phase}.rpt",
        "references_pre.rpt" if args.preflight_only else "references.rpt"))
    if DC_ERROR_RE.search(stage_reports) or re.search(r"\(LINT-(?:58|59)\)", stage_reports):
        failures.append(f"DC {phase} checks reported errors or unresolved references")
    if not args.preflight_only and "(TIM-134)" in (read_rpt("check_timing_pre.rpt") or ""):
        warnings.append("TIM-134 in pre-compile timing checks, inspect the mapped fanout")
    code_counts: dict[str, int] = {}
    for code in DC_CODE_RE.findall(log_text + "\n" + stage_reports):
        code_counts[code] = code_counts.get(code, 0) + 1
    for code in ("OPT-301", "UCN-4", "TIM-164"):
        if count := log_text.count(f"({code})"):
            warnings.append(f"{code} ({count}x), see DC log")
    warnings.extend(line for line in log_text.splitlines() if line.startswith("NOT_RUN:"))
    metrics["codes"] = code_counts
    metrics["resources"] = dc_resources(log_text)
    if metrics["resources"]["uio_231_count"]:
        warnings.append("UIO-231: DC reduced the requested core limit under host load")

    for pwr_code in ("PWR-191", "PWR-132"):
        if code_counts.get(pwr_code, 0) > 0:
            failures.append(
                f"{pwr_code} detected ({code_counts[pwr_code]}x): requested clock-gating policy was ignored/ineffective"
            )
    if code_counts.get("TIM-134", 0) > 0:
        msg = f"TIM-134 detected ({code_counts['TIM-134']}x): high-fanout/clock-gating timing warning"
        if args.allow_tim_134:
            warnings.append(msg)
        else:
            failures.append(msg)

    # 2. Stage-strict check_timing & references (preflight reads ONLY pre; full reads ONLY post).
    ct_name = "check_timing_pre.rpt" if args.preflight_only else "check_timing_post.rpt"
    ref_name = "references_pre.rpt" if args.preflight_only else "references.rpt"
    ct_rpt_text = read_rpt(ct_name)
    ct_text = ct_rpt_text if ct_rpt_text is not None else log_text
    counts = DC_CHECK_TIMING_COUNT_RE.findall(ct_text)
    ct_ran = bool(counts or DC_CHECK_TIMING_RAN_RE.search(ct_text))

    no_clock = 0
    unconstrained = 0
    loops = 0
    for count_s, kind in counts:
        cnt = int(count_s)
        low = kind.lower()
        if "no clock" in low:
            no_clock = max(no_clock, cnt)
        elif "not constrained" in low or "unconstrained" in low:
            unconstrained = max(unconstrained, cnt)
        elif "loop" in low:
            loops = max(loops, cnt)
    metrics["check_timing"] = {
        "stage": "pre" if args.preflight_only else "post",
        "executed": ct_ran,
        "no_clock": no_clock if ct_ran else None,
        "unconstrained": unconstrained if ct_ran else None,
        "loops": loops if ct_ran else None,
    }
    if not ct_ran:
        not_run.append(f"missing {ct_name} / check_timing evidence for {'preflight' if args.preflight_only else 'post-compile'}")
    else:
        if loops > 0:
            failures.append(f"check_timing reported {loops} combinational loop(s)")
        if no_clock > 0:
            failures.append(f"check_timing reported {no_clock} register/latch pin(s) with no clock")
        if unconstrained > 0 and not args.allow_unconstrained:
            failures.append(f"check_timing reported {unconstrained} unconstrained endpoint(s)")

    ref_rpt_text = read_rpt(ref_name)
    ref_text = ref_rpt_text if ref_rpt_text is not None else log_text
    ref_rows = _parse_dc_references(ref_text)
    if args.expect_macro:
        if not ref_rows:
            not_run.append(f"macro check requested (--expect-macro) but no {ref_name} report_reference table found")
        else:
            for spec in args.expect_macro:
                pat, op, expected = _parse_macro_spec(spec)
                matched_count = sum(r["count"] for r in ref_rows if fnmatch.fnmatchcase(r["reference"], pat))
                metrics["macro_matches"][spec] = matched_count
                ok = (
                    matched_count == expected if op == "="
                    else matched_count >= expected if op == ">="
                    else matched_count <= expected
                )
                if not ok:
                    failures.append(f"macro link check failed for {spec}: actual linked count={matched_count}")

    if args.preflight_only:
        has_preflight_marker = (
            bool(DC_PREFLIGHT_DONE_RE.search(log_text))
            or read_rpt("check_design_pre.rpt") is not None
            or ref_rpt_text is not None
        )
        if not has_preflight_marker:
            not_run.append("missing preflight completion/link evidence (check_design_pre.rpt, references_pre.rpt, or link marker)")
        return {
            "tool": "dc",
            "status": _verdict(failures, not_run),
            "failures": failures + not_run,
            "warnings": warnings,
            "metrics": metrics,
        }

    # 3. Post-compile QoR, timing, DRV, clock gating, latches (required evidence for PASS).
    qor_rpt_text = read_rpt("qor.rpt")
    qor_text = qor_rpt_text if qor_rpt_text is not None else log_text
    slacks = [float(x) for x in DC_WNS_SLACK_RE.findall(qor_text)]
    design_wns = [abs(float(x)) for x in DC_DESIGN_WNS_RE.findall(qor_text)]
    if design_wns and (not slacks or max(design_wns) > 0):
        slacks.append(-max(design_wns))
    if slacks:
        worst_slack = min(slacks)
        metrics["wns"] = worst_slack
        if worst_slack < -args.max_wns_violation:
            failures.append(f"setup timing violation: worst slack = {worst_slack:.4f}")

    groups, design, hold = [], [], []
    in_design = False
    for line in qor_text.splitlines():
        # DC prints an independent "Design (Hold)" row after the setup summary.
        if re.search(r"Design\s+\(Hold\)", line, re.I):
            if m := DC_VIOL_PATHS_RE.search(line):
                hold.append(int(m[1]))
            continue
        if DC_DESIGN_WNS_RE.search(line):
            in_design = True
        elif re.search(r"\bPath Group\b|Critical Path Slack", line, re.I):
            in_design = False
        if m := DC_VIOL_PATHS_RE.search(line):
            (design if in_design or re.search(r"\bDesign\b", line, re.I) else groups).append(int(m[1]))
            in_design = False
    group_hold = [int(x) for x in re.findall(r"No\. of Hold Violations\s*:\s*(\d+)", qor_text, re.I)]
    if group_hold:
        hold.append(sum(group_hold))
    if hold:
        metrics["hold_violating_paths"] = max(hold)
        if max(hold):
            failures.append(f"hold timing violation: {max(hold)} violating path(s)")
    if groups or design:
        total_viol = max(sum(groups), max(design, default=0))
        metrics["violating_paths"] = total_viol
        if total_viol > 0 and (
            args.max_wns_violation == 0
            or metrics["wns"] is None
            or metrics["wns"] < -args.max_wns_violation
        ):
            failures.append(f"setup timing violation: {total_viol} violating path(s)")

    if metrics["wns"] is None and metrics["violating_paths"] is None:
        not_run.append("missing post-compile setup timing/QoR evidence (qor.rpt or WNS/Slack summary)")

    if m := DC_TOTAL_AREA_RE.search(qor_text):
        metrics["total_cell_area"] = float(m.group(1))
    if m := DC_MACRO_AREA_RE.search(qor_text):
        metrics["macro_area"] = float(m.group(1))
    if m := re.search(r"Overall Compile Wall Clock Time\s*:\s*([\d.]+)", qor_text):
        metrics["compile_wall_s"] = float(m[1])
    if m := re.search(r"^DC_COMPILE_ELAPSED_SECONDS (\d+)$", log_text, re.M):
        metrics["compile_command_s"] = int(m[1])

    c_text = read_rpt("constraints.rpt") if rpt_dir else log_text
    minimize = ("DC_BUILTIN_CONSTRAINTS no_power_budget" in log_text.splitlines()
                and re.search(r"Beginning Leakage Power Optimization\s+\(max_leakage_power 0(?:\.0+)?\)", log_text)
                and not re.search(r"^\s*set_max_leakage_power\b", log_text, re.M))
    violations = constraint_counts(c_text or "", minimize_leakage=bool(minimize))
    if not any(violations.values()) and not DC_NO_VIOLATIONS_RE.search(c_text or ""):
        not_run.append("missing post-compile DRV/constraint check evidence (constraints.rpt or report_constraint)")
    else:
        metrics["constraint_violations"] = violations
        metrics["drv_violations"] = violations["drv"]
        for kind, number in violations.items():
            if kind == "leakage_objective":
                warnings.append("DC default leakage minimization target 0 was not met (no project power budget)")
                continue
            if not number or (kind == "drv" and args.allow_drv):
                continue
            if kind == "hold" and metrics.get("hold_violating_paths"):
                continue
            if kind == "setup" and metrics["violating_paths"]:
                continue  # Accounted for above using the requested slack tolerance.
            failures.append(f"report_constraint {kind} violations: {number}")

    cg_text = read_rpt("clock_gating.rpt") or log_text
    if m := DC_ICG_ELEM_RE.search(cg_text):
        metrics["icg_elements"] = int(m.group(1))
    if m := DC_ICG_GATED_RE.search(cg_text):
        metrics["icg_gated_registers"] = int(m.group(1))
        if m.group(2):
            metrics["icg_gated_pct"] = float(m.group(2))
    if m := DC_ICG_PCT_RE.search(cg_text):
        metrics["icg_gated_pct"] = float(m.group(1))

    if args.expect_icg:
        if metrics["icg_gated_registers"] is None or metrics["icg_elements"] is None:
            not_run.append("--expect-icg needs counts for clock-gating elements and gated registers")
        elif metrics["icg_gated_registers"] == 0 or metrics["icg_elements"] == 0:
            failures.append("--expect-icg failed: zero clock-gating elements/gated registers found")

    latches_path = (rpt_dir / "latches.rpt") if rpt_dir else None
    if latches_path and latches_path.is_file():
        # Empty latches.rpt generated by syn_dc.tcl explicitly means 0 synthesized latches.
        latch_text = latches_path.read_text(errors="replace")
        latch_lines = [ln.strip() for ln in latch_text.splitlines() if ln.strip()]
        names = [ln for ln in latch_lines if not DC_LATCH_HEADER_RE.match(ln) and not DC_LATCH_COUNT_RE.search(ln)]
        metrics["latches"] = max([len(names), *map(int, DC_LATCH_COUNT_RE.findall(latch_text))])
    elif latch_counts := DC_LATCH_COUNT_RE.findall(log_text):
        metrics["latches"] = max(map(int, latch_counts))
    else:
        not_run.append("missing synthesized latch check evidence (latches.rpt)")
    if metrics["latches"] is not None and metrics["latches"] > args.allow_latches:
        failures.append(f"synthesized latches ({metrics['latches']}) exceed --allow-latches={args.allow_latches}")

    return {
        "tool": "dc",
        "status": _verdict(failures, not_run),
        "failures": failures + not_run,
        "warnings": warnings,
        "metrics": metrics,
    }


def audit_vcs(args: argparse.Namespace) -> dict:
    log_path = Path(args.log).expanduser()
    failures: list[str] = []
    not_run: list[str] = []

    if args.exit_code is not None and args.exit_code != 0:
        failures.append(f"VCS process exited with non-zero code {args.exit_code}")

    text = _read_optional(log_path)
    if text is None:
        not_run.append(f"VCS simulation log missing or empty: {log_path}")
        return {
            "tool": "vcs",
            "status": _verdict(failures, not_run),
            "failures": failures + not_run,
            "metrics": {},
        }

    matched_fatals: list[dict] = []
    for kind, pattern in VCS_FATAL_PATTERNS:
        m = pattern.search(text)
        if m:
            line = text.splitlines()[text[: m.start()].count("\n")].strip()
            matched_fatals.append({"kind": kind, "line": line[:160]})
            failures.append(f"VCS log contains {kind}: {line[:160]}")

    pass_re = re.compile(args.pass_pattern)
    pass_found = bool(pass_re.search(text))
    if not pass_found:
        failures.append(f"VCS log missing required terminal pass token matching /{args.pass_pattern}/")

    case_matched: bool | None = None
    if args.case:
        # A startup banner cannot borrow another workload's PASS. Also accept
        # the single-case "Running NAME" followed by a generic PASS summary.
        label = re.compile(r"(?<![\w.-])" + re.escape(args.case) + r"(?![\w.-])")
        running = False
        case_matched = False
        for line in text.splitlines():
            if re.match(r"^\s*(?:Running|START)\s+", line):
                running = bool(label.search(line))
                if running:
                    case_matched = False
            if pass_re.search(line):
                if label.search(line) or (running and re.match(r"^\s*PASS(?:ED)?(?:\s*$|:\s+all\b)", line)):
                    case_matched = True
                running = False
        if not case_matched:
            failures.append(f"no completion for requested VCS case {args.case!r}")

    work = None
    if args.cycles is not None or args.operations is not None:
        records = re.findall(r"^PASS\b[^\n]*\bcase=(\S+) cycles=(\d+) operations=(\d+)\s*$", text, re.M)
        if not args.case or not args.cycles or not args.operations:
            failures.append("work validation requires a case, cycles and completed operations")
        elif records != [(args.case, str(args.cycles), str(args.operations))]:
            failures.append(f"expected exactly one PASS case={args.case} cycles={args.cycles} "
                            f"operations={args.operations}, got {records}")
        else:
            work = {"case": args.case, "cycles": args.cycles, "operations": args.operations}
    saif_fresh: bool | None = None
    if args.saif:
        saif_path = Path(args.saif).expanduser()
        if not saif_path.is_file() or saif_path.stat().st_size == 0:
            saif_fresh = False
            failures.append(f"expected SAIF/VCD artifact missing or empty: {saif_path}")
        else:
            log_mtime = log_path.stat().st_mtime
            saif_mtime = saif_path.stat().st_mtime
            saif_fresh = saif_mtime >= (log_mtime - 5.0)
            if not saif_fresh:
                failures.append(
                    f"SAIF/VCD artifact appears stale (older than VCS log): {saif_path}"
                )

    return {
        "tool": "vcs",
        "status": _verdict(failures, not_run),
        "failures": failures + not_run,
        "metrics": {
            "pass_token_found": pass_found,
            "case_matched": case_matched,
            "work": work,
            "saif_fresh": saif_fresh,
            "fatal_matches": matched_fatals,
        },
    }


def _structural_lines(stream, clock: str, digest):
    # Skip only complete, ordinary VCS data records. Handle compact, unusual or
    # chunk-boundary records via the general structural parser below.
    data = re.compile(
        r'^[ \t]+\((?!' + re.escape(clock) + r'\s)[^\s()"]+\s+'
        r'\(T0 \d+\) \(T1 \d+\) \(TX \d+\)\s+\(TC \d+\) \(IG \d+\)\s+\)[ \t]*\n', re.M)
    while chunk := stream.readlines(512 * 1024):
        raw = b"".join(chunk)
        digest.update(raw)
        yield from data.sub("", raw.decode(errors="replace")).splitlines()


def read_saif_window(path: Path, instance: str, clock: str, cycles: int, period_ns: float) -> dict:
    """Read a native backward SAIF using memory proportional to hierarchy depth.

    Select a direct net/port of the exact DUT. An identically named clock under
    a parent, child or sibling must never stand in for the reference clock.
    """
    if cycles <= 0 or not math.isfinite(period_ns) or period_ns <= 0:
        raise ValueError("cycles and period_ns must be positive and finite")
    scope = instance.strip("/").split("/")
    fields = {}
    stack = []
    tokens = re.compile(r'"(?:\\.|[^"\\])*"|[()]|(?:\\.|[^()\s\\])+')
    comment = False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in _structural_lines(stream, clock, digest):
            while comment or "/*" in line:
                if not comment:
                    prefix, _, line = line.partition("/*")
                    comment = True
                else:
                    prefix = ""
                _, end, tail = line.partition("*/")
                line = prefix + " " + tail
                comment = not end
                if comment:
                    break
            for word in tokens.findall(line):
                if word == "(":
                    stack.append([])
                elif not stack:
                    raise ValueError("unexpected text outside SAIFILE")
                elif word != ")":
                    stack[-1].append(word.strip('"'))
                else:
                    node = stack.pop()
                    if not node:
                        raise ValueError("empty SAIF group")
                    name = node[0]
                    if not stack:
                        if name != "SAIFILE":
                            raise ValueError("expected SAIFILE root")
                    elif len(stack) == 1 and name in ("TIMESCALE", "DURATION", "DIRECTION"):
                        if name in fields:
                            raise ValueError(f"duplicate SAIF {name}")
                        fields[name] = "".join(node[1:])
                    elif (name in ("T0", "T1", "TX", "TZ", "TC") and len(stack) == len(scope) + 3
                          and stack[-1] == [clock] and stack[-2] in (["NET"], ["PORT"])
                          and all(n[0] == "INSTANCE" and n[-1] == s for n, s in zip(stack[1:], scope))):
                        if len(node) != 2 or name in fields:
                            raise ValueError(f"ambiguous {instance}/{clock} {name}")
                        fields[name] = node[1]
    if stack or comment:
        raise ValueError("truncated SAIF")
    if fields.get("DIRECTION", "").lower() != "backward":
        raise ValueError("expected backward SAIF")
    scale = re.fullmatch(r"(\d+(?:\.\d+)?)(fs|ps|ns|us|ms|s)", fields.get("TIMESCALE", ""), re.I)
    if not scale or "DURATION" not in fields:
        raise ValueError("missing or invalid SAIF TIMESCALE/DURATION")
    if not all(k in fields for k in ("T0", "T1", "TX", "TC")):
        raise ValueError(f"missing clock activity at {instance}/{clock}")
    try:
        tick = Decimal(scale[1]).scaleb({"fs": -6, "ps": -3, "ns": 0, "us": 3, "ms": 6, "s": 9}[scale[2].lower()])
        duration, lo, hi, x, z, tc = (Decimal(fields.get(key, "0"))
                                     for key in ("DURATION", "T0", "T1", "TX", "TZ", "TC"))
        if not all(v.is_finite() for v in (duration, lo, hi, x, z, tc)):
            raise ValueError("non-finite SAIF field")
        expected = Decimal(str(period_ns)) * cycles
        if duration * tick != expected:
            raise ValueError(f"SAIF duration {duration * tick} ns != {cycles} cycles × {period_ns} ns")
        if x or z or lo <= 0 or hi <= 0 or lo + hi != duration:
            raise ValueError(f"invalid {clock} residency T0={lo} T1={hi} TX={x} TZ={z} DURATION={duration}")
        if tc != 2 * cycles:
            raise ValueError(f"{instance}/{clock} TC={tc}, expected {2 * cycles} for {cycles} whole cycles")
    except InvalidOperation as exc:
        raise ValueError("invalid numeric SAIF field") from exc
    return {"activity_sha256": digest.hexdigest(), "duration_ns": float(duration * tick), "clock_tc": int(tc),
            "clock_t0_ns": float(lo * tick), "clock_t1_ns": float(hi * tick)}


def _extract_saif_metrics(saif_text: str, power_text: str | None) -> dict:
    # Prefer counts: DC can display 100.00% with unannotated objects.
    coverage = {}
    for pattern in (SAIF_DC_RE, SAIF_RATIO_RE, SAIF_ANNOT_RE):
        for m in pattern.finditer(saif_text):
            if pattern is SAIF_ANNOT_RE:
                direct, total, label = m.groups()
            else:
                label, direct, total = m.groups()
            kind = label.lower().rstrip("s")
            if kind in ("primary input", "input port"):
                kind = "port"
            n, count = int(direct), int(total)
            coverage.setdefault(kind, (n, count, 100.0 * n / count if count else 0.0))
    for label, pct in SAIF_PCT_KV_RE.findall(saif_text):
        coverage.setdefault(label.lower().rstrip("s"), (None, None, float(pct)))
    annotated_ports, total_ports, port_pct = coverage.get("port", (None, None, None))
    annotated_pins, total_pins, pin_pct = coverage.get("pin", (None, None, None))
    annotated_nets, total_nets, net_pct = coverage.get("net", (None, None, None))

    power_mw: float | None = None
    if power_text:
        if m := POWER_TABLE_TOTAL_RE.search(power_text):
            power_mw = _power_to_mw(float(m.group(7)), m.group(8))
        else:
            total_matches = POWER_TOTAL_ONLY_RE.findall(power_text)
            if total_matches:
                val, unit = total_matches[-1]
                power_mw = _power_to_mw(float(val), unit)
            else:
                dyn_matches = POWER_DYNAMIC_RE.findall(power_text)
                leak_matches = POWER_LEAKAGE_RE.findall(power_text)
                if dyn_matches and leak_matches:
                    d_val, d_unit = dyn_matches[-1]
                    l_val, l_unit = leak_matches[-1]
                    power_mw = _power_to_mw(float(d_val), d_unit) + _power_to_mw(float(l_val), l_unit)

        # DC report_power -hierarchy gives the unit in the header and puts
        # the top-level total on the first row, followed by child instances.
        if power_mw is None:
            unit = re.search(r"Dynamic Power Units\s*=\s*1\s*(pW|nW|uW|mW|W)\b", power_text)
            top = re.search(
                r"^Hierarchy\s+Power\s+Power\s+Power\s+Power\s+%\s*\n-+\n"
                r"\S+\s+\S+\s+\S+\s+\S+\s+(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s+100(?:\.0+)?\s*$",
                power_text, re.M,
            )
            if unit and top:
                power_mw = _power_to_mw(float(top[1]), unit[1])

    annotated_objs = annotated_pins if annotated_pins is not None else annotated_ports
    total_objs = total_pins if total_pins is not None else total_ports
    return {
        "port_pct": port_pct,
        "pin_pct": pin_pct,
        "net_pct": net_pct,
        "annotated_pins": annotated_pins,
        "total_pins": total_pins,
        "annotated_nets": annotated_nets,
        "total_nets": total_nets,
        "annotated_ports": annotated_ports,
        "total_ports": total_ports,
        "annotated_objects": annotated_objs,
        "total_objects": total_objs,
        "power_mw": power_mw,
    }


def audit_saif(args: argparse.Namespace, *, checked_window: dict | None = None,
               simulation: dict | None = None) -> dict:
    rpt_path = Path(args.report).expanduser()
    failures: list[str] = []
    not_run: list[str] = []
    incomparable: list[str] = []

    saif_text = _read_optional(rpt_path)
    if saif_text is None:
        not_run.append(f"SAIF report missing or empty: {rpt_path}")
        return {
            "tool": "saif",
            "status": _verdict(failures, not_run, incomparable),
            "failures": not_run,
            "metrics": {},
        }

    power_text = None
    if args.power_report:
        power_path = Path(args.power_report).expanduser()
        power_text = _read_optional(power_path)
        if power_text is None:
            not_run.append(f"power report missing or empty: {power_path}")

    metrics = _extract_saif_metrics(saif_text, power_text)
    metrics["hierarchical"] = bool(re.search(r"^[ \t]*-hierarchy\b", saif_text, re.M))
    designs = {m[1] for body in (power_text, saif_text) if body
               if (m := re.search(r"^Design\s*:\s*(\S+)", body, re.M))}
    if len(designs) > 1:
        failures.append("SAIF and power reports have different design names")
    if designs:
        metrics["design"] = sorted(designs)[0]
    conditions = re.search(r"^Operating Conditions:\s*(\S+)\s+Library:\s*(\S+)", power_text or "", re.M)
    metrics["tuple"] = {
        "case": args.case,
        "instance": args.instance,
        "window": args.window,
        "period_ns": args.period_ns,
        "cycles": args.cycles,
        "clock": args.clock,
        "operations": args.operations,
        "corner": args.corner,
        "operating_conditions": " ".join(conditions.groups()) if conditions else None,
    }

    if args.power_report and power_text is not None and metrics["power_mw"] is None:
        not_run.append("could not parse Total Power (or Dynamic + Leakage pair) from power report")

    metrics["energy_uj"] = None
    metrics["energy_pj"] = None
    metrics["energy_per_op_pj"] = None
    energy = any(v is not None for v in (args.activity, args.cycles, args.operations, args.clock))
    if energy:
        if not metrics["hierarchical"]:
            not_run.append("energy requires report_saif -hierarchy covering the entire mapped DUT")
        missing = [k.replace("_", "-") for k in ("activity", "clock", "instance", "window", "case",
                                                   "cycles", "period_ns", "power_log", "power_report")
                   if getattr(args, k) in (None, "")]
        if missing:
            not_run.append("energy requires --" + ", --".join(missing))
        elif checked_window is None:
            try:
                checked_window = read_saif_window(Path(args.activity).expanduser(), args.instance, args.clock,
                                                  args.cycles, args.period_ns)
            except OSError as exc:
                not_run.append(f"cannot read activity: {exc}")
            except ValueError as exc:
                failures.append(str(exc))
        if checked_window is not None:
            metrics.update(checked_window)
        if args.operations is not None:
            if args.operations <= 0:
                failures.append("completed operations must be positive")
            if not simulation and args.sim_log:
                simulation = audit_vcs(argparse.Namespace(log=args.sim_log, case=args.case, cycles=args.cycles,
                                        operations=args.operations, exit_code=None, saif=None,
                                        pass_pattern=DEFAULT_VCS_PASS_PATTERN))
            if not simulation:
                not_run.append("per-operation energy requires measured work from --sim-log")
            elif simulation["status"] != "pass":
                (failures if simulation["status"] == "fail" else not_run).extend(simulation["failures"])
            elif simulation["metrics"].get("work") != {k: metrics["tuple"][k] for k in ("case", "cycles", "operations")}:
                failures.append("completed work differs from the energy window")
        if metrics["power_mw"] is not None and (not math.isfinite(metrics["power_mw"]) or metrics["power_mw"] <= 0):
            failures.append("total power must be positive and finite")

    if args.power_log:
        log = _read_optional(Path(args.power_log).expanduser())
        if not log:
            not_run.append("power log missing or empty")
        else:
            if DC_ERROR_RE.search(log):
                failures.append("DC power log contains errors")
            # DC redirect -tee preserves the actual reports. A different workload
            # can have the very same top, clock, duration and annotation counts.
            for kind, body in (("saif", saif_text), ("power", power_text)):
                if body and re.search(rf"^Report\s*:\s*{kind}\s*$", log, re.M) and body.strip() not in log:
                    failures.append(f"{kind} report differs from the report recorded by DC")
            if codes := re.findall(r"\((PWR-12|PWR-428|LINK-\d+)\)", log):
                failures.append("blocking DC power diagnostics: " + ", ".join(sorted(set(codes))))
            if energy and args.activity:
                binding = re.findall(r"^POWER_INPUT case=(\S+) mode=(\S+) instance=(\S+) file=(.+)$", log, re.M)
                reads = re.findall(r"^read_saif -input (\S+) -instance_name (\S+)([^\n]*)$", log, re.M)
                if binding and (len(binding) != 1 or binding[0][:3] != (args.case, "gls", args.instance)):
                    failures.append("POWER_INPUT does not match the requested case, mode or DUT")
                if reads and (len(reads) != 1 or reads[0][1] != args.instance or "-auto_map_names" in reads[0][2]):
                    failures.append("unexpected read_saif scope or RTL name mapping")
                files = {b[3] for b in binding} | {r[0] for r in reads}
                hashes = re.findall(r"^ACTIVITY_SHA256 (\S+)$", log, re.M)
                if not files:
                    not_run.append("missing POWER_INPUT or read_saif activity binding in the DC log")
                elif len(files) != 1:
                    failures.append("conflicting activity paths in DC log")
                else:
                    logged = Path(files.pop())
                    actual = Path(args.activity).expanduser().resolve()
                    original = (Path(args.power_log).expanduser().parent / logged).resolve()
                    # Portable copies need the original file name and matching content.
                    if hashes and hashes != [metrics.get("activity_sha256")]:
                        failures.append("activity SHA-256 differs from power run")
                    if original != actual and (not hashes or logged.name != actual.name):
                        failures.append(f"DC activity file {logged} differs from {actual}")
            if args.case and f"POWER_DONE {args.case} (gls)" not in log.splitlines():
                failures.append(f"missing POWER_DONE {args.case} (gls)")
            metrics["unmatched_saif_names"] = log.count("(SAIF-16)")
            metrics["activity_diagnostics"] = {code: log.count(f"({code})") for code in
                                                ("PWR-19", "PWR-421", "PWR-452") if f"({code})" in log}
            metrics["resources"] = dc_resources(log)

    thresholds = {"port": args.min_port_pct, "pin": args.min_pin_pct, "net": args.min_net_pct}
    if all(metrics[k + "_pct"] is None for k in thresholds):
        not_run.append("could not parse annotation coverage from SAIF report")
    for kind, minimum in thresholds.items():
        if minimum is None:
            minimum = 100.0 if energy else 95.0 if kind == "port" else None
        pct = metrics[kind + "_pct"]
        if minimum is not None and not 0 <= minimum <= 100:
            failures.append(f"invalid {kind} coverage threshold {minimum}")
        if pct is not None and not 0 <= pct <= 100:
            failures.append(f"invalid {kind} annotation coverage {pct}%")
        elif pct == 0:
            failures.append(f"zero {kind} annotation coverage (check SAIF_INSTANCE hierarchy path)")
        elif pct is None and (energy or minimum):
            (incomparable if args.compare_json else not_run).append(f"missing {kind} annotation coverage")
        elif minimum is not None and pct is not None and pct < minimum:
            failures.append(f"{kind} annotation coverage {pct:g}% < {minimum:g}%")

    if energy and not (failures or not_run or incomparable):
        # mW × ns = pJ. Never infer duration from an unchecked command-line cycle count.
        metrics["energy_pj"] = metrics["power_mw"] * metrics["duration_ns"]
        metrics["energy_uj"] = metrics["energy_pj"] * 1e-6
        if args.operations is not None:
            metrics["energy_per_op_pj"] = metrics["energy_pj"] / args.operations

    if args.compare_json:
        cmp_path = Path(args.compare_json).expanduser()
        if not cmp_path.is_file():
            not_run.append(f"baseline SAIF audit JSON missing: {cmp_path}")
        else:
            base = json.loads(cmp_path.read_text())
            if base.get("status") != "pass":
                incomparable.append(f"baseline SAIF audit did not pass (status={base.get('status')!r})")
            base_m = base.get("metrics") or {}
            base_t = base_m.get("tuple") or {}
            cur_t = metrics["tuple"]
            for field in ("clock", "operations", "corner", "operating_conditions"):
                if base_t.get(field) != cur_t.get(field):
                    incomparable.append(f"tuple mismatch on {field}: {base_t.get(field)!r} vs {cur_t.get(field)!r}")
            if energy and (base_m.get("duration_ns") is None or base_m.get("energy_pj") is None):
                incomparable.append("baseline lacks a checked SAIF window or window energy")
            if energy and not base_m.get("hierarchical"):
                incomparable.append("baseline lacks full-hierarchy annotation evidence")
            if energy and not (cur_t["corner"] or cur_t["operating_conditions"]):
                incomparable.append("energy comparison requires operating conditions or --corner")
            for field in ("case", "instance", "window", "period_ns"):
                bv, cv = base_t.get(field), cur_t.get(field)
                if bv is None or cv is None:
                    incomparable.append(f"incomplete comparability tuple on {field}: baseline={bv!r}, current={cv!r}")
                elif bv != cv:
                    incomparable.append(f"tuple mismatch on {field}: baseline={bv!r} vs current={cv!r}")
            b_pin, c_pin = base_m.get("pin_pct"), metrics["pin_pct"]
            if b_pin is None or c_pin is None:
                incomparable.append(
                    f"missing pin annotation coverage for A/B comparison (baseline={b_pin!r}, current={c_pin!r})"
                )
            elif abs(b_pin - c_pin) > args.max_pin_pct_gap:
                incomparable.append(
                    f"pin annotation coverage gap {abs(b_pin - c_pin):.2f}% > {args.max_pin_pct_gap:.2f}% "
                    f"(baseline={b_pin:.2f}%, current={c_pin:.2f}%)"
                )
            b_pwr, c_pwr = base_m.get("power_mw"), metrics["power_mw"]
            if b_pwr is None or c_pwr is None:
                incomparable.append(
                    f"missing total power for A/B comparison (baseline={b_pwr!r}, current={c_pwr!r})"
                )
            b_cyc, c_cyc = base_t.get("cycles"), cur_t.get("cycles")
            if b_cyc != c_cyc:
                if not cur_t["operations"]:
                    incomparable.append("changed cycle count requires the same measured completed work")
                if metrics["energy_uj"] is None or base_m.get("energy_uj") is None:
                    incomparable.append(
                        "workload cycle count changed without comparable energy_uj on both runs (pass --cycles and --period-ns)"
                    )

    return {
        "tool": "saif",
        "status": _verdict(failures, not_run, incomparable),
        "failures": failures + not_run + incomparable,
        "metrics": metrics,
    }


def audit_lec(args: argparse.Namespace) -> dict:
    log_path = Path(args.log).expanduser()
    failures: list[str] = []
    not_run: list[str] = []

    if args.exit_code is not None and args.exit_code != 0:
        failures.append(f"Formality exited with non-zero code {args.exit_code}")

    text = _read_optional(log_path)
    if text is None:
        not_run.append(f"Formality LEC log/status report missing or empty: {log_path}")
        return {
            "tool": "lec",
            "status": _verdict(failures, not_run),
            "failures": failures + not_run,
            "metrics": {},
        }

    counts: dict[str, int | None] = {
        "passing": None,
        "failing": None,
        "aborted": None,
        "unverified": None,
        "uncompared": None,
    }
    for num_s, kind in LEC_POINT_COUNT_RE.findall(text):
        key = kind.lower()
        val = int(num_s)
        counts[key] = val if counts[key] is None else max(counts[key], val)
    for kind, num_s in LEC_KV_COUNT_RE.findall(text):
        key = kind.lower()
        val = int(num_s)
        counts[key] = val if counts[key] is None else max(counts[key], val)

    succeeded = bool(LEC_SUCCEEDED_RE.search(text))
    failed_m = LEC_FAILED_RE.search(text)
    if failed_m:
        failures.append(f"Formality reported Verification {failed_m.group(1).upper()}")
    elif not succeeded:
        failures.append("Formality log missing explicit 'Verification SUCCEEDED'")

    if counts["failing"] is not None and counts["failing"] > 0:
        failures.append(f"Formality reported {counts['failing']} failing compare point(s)")
    if counts["aborted"] is not None and counts["aborted"] > 0:
        failures.append(f"Formality reported {counts['aborted']} aborted compare point(s)")

    unv = counts["unverified"] or 0
    unc = counts["uncompared"] or 0
    if (counts["unverified"] is not None or counts["uncompared"] is not None) and (unv + unc) > args.allow_uncompared:
        failures.append(
            f"Formality reported unverified={counts['unverified']}, uncompared={counts['uncompared']} "
            f"(total={unv + unc}, limit={args.allow_uncompared})"
        )

    if counts["passing"] is None:
        not_run.append("missing Passing compare-point count in Formality report")
    elif counts["passing"] == 0:
        failures.append("vacuous LEC: 0 passing compare points")

    if counts["failing"] is None:
        not_run.append("missing Failing compare-point count in Formality report")
    if counts["aborted"] is None:
        not_run.append("missing Aborted compare-point count in Formality report")
    if counts["unverified"] is None and counts["uncompared"] is None:
        not_run.append("missing Unverified/Uncompared compare-point count in Formality report")

    blackboxes = sorted(set(LEC_BLACKBOX_RE.findall(text)))
    unexpected_bb = [
        bb for bb in blackboxes
        if not any(fnmatch.fnmatchcase(bb, pat) for pat in args.allow_blackbox)
    ]
    if unexpected_bb:
        failures.append(f"unexpected black-boxed module(s): {', '.join(unexpected_bb)}")

    return {
        "tool": "lec",
        "status": _verdict(failures, not_run),
        "failures": failures + not_run,
        "metrics": {
            "verified": succeeded and not failed_m,
            "compare_points": counts,
            "blackboxes": blackboxes,
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline deterministic auditor for front-end commercial EDA outputs (dc, vcs, saif, lec)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dc = sub.add_parser("dc", help="Audit Synopsys DC synthesis log and report directory")
    p_dc.add_argument("--log", help="DC stdout log path")
    p_dc.add_argument("--reports-dir", help="DC reports directory")
    p_dc.add_argument("--preflight-only", action="store_true", help="audit link/check_timing_pre/macro preflight only")
    p_dc.add_argument("--expect-icg", action="store_true", help="require real clock-gating insertion")
    p_dc.add_argument("--expect-macro", action="append", default=[], metavar="GLOB=N",
                      help="require linked macro count matching GLOB=N, GLOB>=N, or GLOB<=N")
    p_dc.add_argument("--max-wns-violation", type=float, default=0.0, help="max allowed negative slack magnitude")
    p_dc.add_argument("--allow-tim-134", action="store_true", help="downgrade TIM-134 from failure to warning")
    p_dc.add_argument("--allow-unconstrained", action="store_true", help="allow unconstrained endpoints")
    p_dc.add_argument("--allow-drv", action="store_true", help="allow max_trans/max_cap/max_fanout violations")
    p_dc.add_argument("--allow-latches", type=int, default=0, help="max allowed synthesized latches in latches.rpt")
    p_dc.add_argument("--exit-code", type=int, help="process exit code recorded by runner")
    p_dc.add_argument("--json", action="store_true")

    p_vcs = sub.add_parser("vcs", help="Audit VCS simulation log (never trusts rc=0 alone)")
    p_vcs.add_argument("--log", required=True, help="VCS simulation log path")
    p_vcs.add_argument("--pass-pattern", default=DEFAULT_VCS_PASS_PATTERN, help="required terminal pass regex")
    p_vcs.add_argument("--case", help="workload name on the PASS line or in the active Running/START record")
    p_vcs.add_argument("--cycles", type=int, help="expected measured cycles in the PASS record")
    p_vcs.add_argument("--operations", type=int, help="expected completed operations in the PASS record")
    p_vcs.add_argument("--saif", help="expected SAIF/VCD file that must be non-empty and fresh")
    p_vcs.add_argument("--exit-code", type=int, help="process exit code recorded by runner")
    p_vcs.add_argument("--json", action="store_true")

    p_saif = sub.add_parser("saif", help="Audit SAIF annotation coverage and A/B power comparability")
    p_saif.add_argument("--report", required=True, help="DC read_saif or report_saif output")
    p_saif.add_argument("--power-report", help="DC report_power output")
    p_saif.add_argument("--min-port-pct", type=float, help="minimum port percentage (energy 100, report only 95)")
    p_saif.add_argument("--min-pin-pct", type=float, help="minimum direct pin percentage (energy 100)")
    p_saif.add_argument("--min-net-pct", type=float, help="minimum direct net percentage (energy 100)")
    p_saif.add_argument("--case", help="workload/case label for comparability tuple")
    p_saif.add_argument("--instance", help="SAIF DUT instance path for comparability tuple")
    p_saif.add_argument("--window", help="capture window label for comparability tuple")
    p_saif.add_argument("--cycles", type=int, help="workload cycle count for energy calculation")
    p_saif.add_argument("--activity", help="native backward SAIF file, required for energy")
    p_saif.add_argument("--clock", help="free-running reference clock name directly on the DUT")
    p_saif.add_argument("--power-log", help="DC log with the matching mapped POWER_DONE marker")
    p_saif.add_argument("--operations", type=int, help="completed operations in this window")
    p_saif.add_argument("--sim-log", help="self-checking GLS log with measured work for per-operation energy")
    p_saif.add_argument("--corner", help="library/PVT label for comparison")
    p_saif.add_argument("--period-ns", type=float, help="clock period in ns for energy calculation")
    p_saif.add_argument("--compare-json", help="baseline audit_eda.py saif --json file for A/B parity")
    p_saif.add_argument("--max-pin-pct-gap", type=float, default=15.0,
                        help="maximum pin coverage difference in percentage points")
    p_saif.add_argument("--json", action="store_true")

    p_lec = sub.add_parser("lec", help="Audit Synopsys Formality LEC status/log")
    p_lec.add_argument("--log", required=True, help="Formality log or lec_status.rpt path")
    p_lec.add_argument("--allow-uncompared", type=int, default=0, help="max allowed unverified+uncompared points")
    p_lec.add_argument("--allow-blackbox", action="append", default=[], metavar="GLOB",
                       help="allowed black-boxed module glob (e.g. SRAM wrappers)")
    p_lec.add_argument("--exit-code", type=int, help="process exit code recorded by runner")
    p_lec.add_argument("--json", action="store_true")

    return parser


def print_report(result: dict) -> None:
    print(f"=== EDA Audit ({result['tool'].upper()}) [{result['status'].upper()}] ===")
    for key, val in (result.get("metrics") or {}).items():
        if val is not None and val != {} and val != []:
            print(f"  {key}: {val}")
    for w in result.get("warnings") or []:
        print(f"  WARN: {w}")
    for f in result.get("failures") or []:
        print(f"  FAIL: {f}")


def main() -> int:
    args = build_parser().parse_args()
    handlers = {
        "dc": audit_dc,
        "vcs": audit_vcs,
        "saif": audit_saif,
        "lec": audit_lec,
    }
    result = handlers[args.cmd](args)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_report(result)
    return STATUS_EXIT[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
