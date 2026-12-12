#!/usr/bin/env python3
"""Lightweight cross-tool SystemVerilog static guards (pure Python stdlib).

Catches high-impact bugs that permissive local simulators (e.g., Verilator)
accept silently but commercial simulators (VCS/Xcelium) or synthesis (DC/Genus)
miscompile or deadlock on:
  1. impure_cont_func : function called in a continuous assignment (`assign` /
                        `wire x = f(...)`) reading module-scope signals outside
                        its formal arguments (IEEE 1800 §10.3 sensitivity trap).
  2. rtl_inline_init  : module/generate-scope time-0 initializer on RTL `logic`
                        / `reg` / `bit` variables (ignored by synthesis).
  3. unsafe_case      : `casex` or `full_case` / `parallel_case` pragmas.
"""

from __future__ import annotations

import re
from pathlib import Path

SV_KEYWORDS = frozenset({
    "accept_on", "alias", "always", "always_comb", "always_ff", "always_latch",
    "and", "assert", "assign", "assume", "automatic", "before", "begin", "bind",
    "bins", "binsof", "bit", "break", "buf", "bufif0", "bufif1", "byte", "case",
    "casex", "casez", "cell", "chandle", "checker", "class", "clocking", "cmos",
    "config", "const", "constraint", "context", "continue", "cover", "covergroup",
    "coverpoint", "cross", "deassign", "default", "defparam", "design", "disable",
    "dist", "do", "edge", "else", "end", "endcase", "endchecker", "endclass",
    "endclocking", "endconfig", "endfunction", "endgenerate", "endgroup",
    "endinterface", "endmodule", "endpackage", "endprimitive", "endprogram",
    "endproperty", "endspecify", "endsequence", "endtable", "endtask", "enum",
    "event", "eventually", "expect", "export", "extends", "extern", "final",
    "first_match", "for", "force", "foreach", "forever", "fork", "forkjoin",
    "function", "generate", "genvar", "global", "highz0", "highz1", "if", "iff",
    "ifnone", "ignore_bins", "illegal_bins", "implements", "implies", "import",
    "incdir", "include", "initial", "inout", "input", "inside", "instance", "int",
    "integer", "interconnect", "interface", "intersect", "join", "join_any",
    "join_none", "large", "let", "liblist", "library", "local", "localparam",
    "logic", "longint", "macromodule", "matches", "medium", "modport", "module",
    "nand", "negedge", "nettype", "new", "nexttime", "nmos", "nor", "noshowcancelled",
    "not", "notif0", "notif1", "null", "or", "output", "package", "packed",
    "parameter", "pmos", "posedge", "primitive", "priority", "program", "property",
    "protected", "pull0", "pull1", "pulldown", "pullup", "pulsestyle_ondetect",
    "pulsestyle_onevent", "pure", "rand", "randc", "randcase", "randsequence",
    "rcmos", "real", "realtime", "ref", "reg", "reject_on", "release", "repeat",
    "restrict", "return", "rnmos", "rpmos", "rtran", "rtranif0", "rtranif1",
    "s_always", "s_eventually", "s_nexttime", "s_until", "s_until_with", "scalared",
    "sequence", "shortint", "shortreal", "showcancelled", "signed", "small", "soft",
    "solve", "specify", "specparam", "static", "string", "strong", "strong0",
    "strong1", "struct", "super", "supply0", "supply1", "sync_accept_on",
    "sync_reject_on", "table", "tagged", "task", "this", "throughout", "time",
    "timeprecision", "timeunit", "tran", "tranif0", "tranif1", "tri", "tri0",
    "tri1", "triand", "trior", "trireg", "type", "typedef", "union", "unique",
    "unique0", "unsigned", "until", "until_with", "untyped", "use", "uwire", "var",
    "vectored", "virtual", "void", "wait", "wait_order", "wand", "weak", "weak0",
    "weak1", "while", "wildcard", "wire", "with", "within", "wor", "xnor", "xor",
})

BUILTIN_VAR_TYPES = frozenset({"logic", "reg", "bit", "int", "integer", "byte", "shortint", "longint"})
RTL_INLINE_INIT_TYPES = frozenset({"logic", "reg", "bit"})
TYPE_MODIFIERS = frozenset({"signed", "unsigned", "var", "packed", "automatic", "static"})
PORT_DIRS = frozenset({"input", "output", "inout", "ref"})

PRAGMA_CASE_RE = re.compile(
    r"(?://|/\*)\s*(?:synopsys|pragma|synthesis)\s+(full_case|parallel_case)\b",
    re.IGNORECASE,
)

TOKEN_RE = re.compile(
    r"""
      (?P<NUM>(?:\d+)?'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|'[01xXzZ]|\d[\d_]*(?:\.\d[\d_]*)?)
    | (?P<SYS>\$[A-Za-z_][A-Za-z0-9_$]*)
    | (?P<ID>[A-Za-z_][A-Za-z0-9_$]*)
    | (?P<OP>===|!==|==|!=|<=|>=|<<<|>>>|<<|>>|\+=|-=|::|\+:|-:|&&|\|\|)
    | (?P<SYM>[;:,(){}\[\]=.#@'~&|^!+\-*/%?<>])
    """,
    re.VERBOSE,
)


def filter_synthesis_view(text: str) -> str:
    """Blank out lines excluded when SYNTHESIS is defined, preserving line numbers."""
    out: list[str] = []
    # Unknown configuration macros leave both possibilities visible to the scan.
    defined = {"SYNTHESIS": True, "FORMAL": False, "SIMULATION": False}
    stack: list[tuple[bool, bool]] = []  # active, branch definitely taken
    translate = True
    for line in text.splitlines():
        s = line.strip()
        out.append("")
        if m := re.match(r"`(ifdef|ifndef|elsif)\s+(\w+)", s):
            directive, macro = m.groups()
            taken = stack.pop()[1] if directive == "elsif" and stack else False
            value = defined.get(macro)
            if directive == "ifndef" and value is not None:
                value = not value
            stack.append((not taken and value is not False, taken or value is True))
        elif re.match(r"`else\b", s) and stack:
            stack[-1] = (not stack[-1][1], True)
        elif re.match(r"`endif\b", s) and stack:
            stack.pop()
        elif all(active for active, _ in stack):
            if m := re.match(r"//\s*(?:synopsys|synthesis)\s+translate_(off|on)\b", s, re.I):
                translate = m[1].lower() == "on"
            elif translate:
                out[-1] = line
    return "\n".join(out)


def strip_comments_and_strings(text: str) -> str:
    """Replace comments and string literals with spaces while keeping newlines."""
    chars = list(text)
    n = len(chars)
    i = 0
    while i < n:
        ch = chars[i]
        nxt = chars[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            while i < n and chars[i] != "\n":
                chars[i] = " "
                i += 1
            continue
        if ch == "/" and nxt == "*":
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            while i < n:
                if chars[i] == "*" and i + 1 < n and chars[i + 1] == "/":
                    chars[i] = " "
                    chars[i + 1] = " "
                    i += 2
                    break
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            continue
        if ch == '"':
            chars[i] = " "
            i += 1
            while i < n:
                if chars[i] == "\\" and i + 1 < n:
                    if chars[i] != "\n":
                        chars[i] = " "
                    if chars[i + 1] != "\n":
                        chars[i + 1] = " "
                    i += 2
                    continue
                if chars[i] == '"':
                    chars[i] = " "
                    i += 1
                    break
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            continue
        i += 1
    return "".join(chars)


def tokenize(clean_text: str) -> list[tuple[str, str, int]]:
    """Return list of (kind, value, 1-based line)."""
    tokens: list[tuple[str, str, int]] = []
    line = 1
    last_pos = 0
    for m in TOKEN_RE.finditer(clean_text):
        start = m.start()
        line += clean_text.count("\n", last_pos, start)
        last_pos = start
        kind = m.lastgroup or "SYM"
        tokens.append((kind, m.group(), line))
    return tokens


def find_matching(tokens: list[tuple[str, str, int]], idx: int, open_s: str, close_s: str, end: int) -> int:
    depth = 0
    while idx < end:
        v = tokens[idx][1]
        if v == open_s:
            depth += 1
        elif v == close_s:
            depth -= 1
            if depth == 0:
                return idx
        idx += 1
    return end - 1


def find_semi(tokens: list[tuple[str, str, int]], idx: int, end: int) -> int:
    depth = 0
    while idx < end:
        v = tokens[idx][1]
        if v in ("(", "[", "{"):
            depth += 1
        elif v in (")", "]", "}"):
            depth = max(0, depth - 1)
        elif v == ";" and depth == 0:
            return idx
        idx += 1
    return end - 1


def skip_stmt(tokens: list[tuple[str, str, int]], idx: int, end: int) -> int:
    """Advance past one SV procedural statement starting at idx."""
    if idx >= end:
        return end
    v = tokens[idx][1]
    if v in ("unique", "unique0", "priority") and idx + 1 < end:
        idx += 1
        v = tokens[idx][1]
    if v == "begin":
        depth = 0
        while idx < end:
            tv = tokens[idx][1]
            if tv == "begin":
                depth += 1
            elif tv == "end":
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
        return end
    if v in ("case", "casex", "casez"):
        depth = 0
        while idx < end:
            tv = tokens[idx][1]
            if tv in ("case", "casex", "casez"):
                depth += 1
            elif tv == "endcase":
                depth -= 1
                if depth == 0:
                    return idx + 1
            idx += 1
        return end
    if v in ("if", "for", "foreach", "while", "repeat"):
        idx += 1
        if idx < end and tokens[idx][1] == "(":
            idx = find_matching(tokens, idx, "(", ")", end) + 1
        idx = skip_stmt(tokens, idx, end)
        if v == "if" and idx < end and tokens[idx][1] == "else":
            idx = skip_stmt(tokens, idx + 1, end)
        return idx
    if v == "do":
        idx = skip_stmt(tokens, idx + 1, end)
        if idx < end and tokens[idx][1] == "while":
            return find_semi(tokens, idx, end) + 1
        return idx
    return find_semi(tokens, idx, end) + 1


def extract_decl_names(
    tokens: list[tuple[str, str, int]],
    start: int,
    end: int,
    user_types: set[str],
    *,
    stop_on_init: bool = False,
) -> tuple[list[str], list[tuple[str, int]]]:
    """Extract declared identifier names and any top-level `= expr` inline initializers."""
    names: list[str] = []
    inits: list[tuple[str, int]] = []
    # Split declarator list by top-level commas.
    segments: list[tuple[int, int]] = []
    seg_start = start
    depth = 0
    for i in range(start, end):
        v = tokens[i][1]
        if v in ("(", "[", "{"):
            depth += 1
        elif v in (")", "]", "}"):
            depth = max(0, depth - 1)
        elif v == "," and depth == 0:
            segments.append((seg_start, i))
            seg_start = i + 1
    segments.append((seg_start, end))

    for s, e in segments:
        # Find top-level '=' in this declarator.
        eq_idx = None
        depth = 0
        for i in range(s, e):
            v = tokens[i][1]
            if v in ("(", "[", "{"):
                depth += 1
            elif v in (")", "]", "}"):
                depth = max(0, depth - 1)
            elif v == "=" and depth == 0:
                eq_idx = i
                break
        lhs_end = eq_idx if eq_idx is not None else e
        # Walk LHS skipping bracketed dimensions and type/dir keywords; the last
        # qualifying ID at depth 0 is the variable/parameter/port name.
        cand: tuple[str, int] | None = None
        depth = 0
        i = s
        while i < lhs_end:
            k, v, ln = tokens[i]
            if v in ("(", "[", "{"):
                depth += 1
            elif v in (")", "]", "}"):
                depth = max(0, depth - 1)
            elif depth == 0 and k == "ID":
                prev_v = tokens[i - 1][1] if i > s else ""
                nxt_v = tokens[i + 1][1] if i + 1 < lhs_end else ""
                if (
                    v not in SV_KEYWORDS
                    and v not in user_types
                    and prev_v not in (".", "::")
                    and nxt_v != "::"
                ):
                    cand = (v, ln)
            i += 1
        if cand:
            names.append(cand[0])
            if eq_idx is not None and stop_on_init:
                inits.append(cand)
    return names, inits


def collect_rhs_calls(tokens: list[tuple[str, str, int]], start: int, end: int) -> list[tuple[int, str]]:
    calls: list[tuple[int, str]] = []
    for i in range(start, end):
        k, v, ln = tokens[i]
        if k == "ID" and v not in SV_KEYWORDS and i + 1 < end and tokens[i + 1][1] == "(":
            prev_v = tokens[i - 1][1] if i > start else ""
            if prev_v not in (".", "::"):
                calls.append((ln, v))
    return calls


def parse_function(
    tokens: list[tuple[str, str, int]],
    start: int,
    end: int,
    user_types: set[str],
) -> dict | None:
    """Parse a module-local function block (`start` at 'function', `end` at 'endfunction')."""
    # Locate first ';' ending the function header.
    semi = find_semi(tokens, start, end)
    # Find formal parameter list '(...)' in header if ANSI-style.
    paren_open = None
    paren_close = None
    i = start + 1
    while i < semi:
        if tokens[i][1] == "[":
            i = find_matching(tokens, i, "[", "]", semi)
        elif tokens[i][1] == "(":
            paren_open = i
            paren_close = find_matching(tokens, i, "(", ")", semi)
            break
        i += 1

    name_end = paren_open if paren_open is not None else semi
    fn_name = None
    depth = 0
    for i in range(start + 1, name_end):
        k, v, _ = tokens[i]
        if v in ("[", "("):
            depth += 1
        elif v in ("]", ")"):
            depth = max(0, depth - 1)
        elif depth == 0 and k == "ID" and v not in SV_KEYWORDS and v not in user_types:
            fn_name = v
    if not fn_name:
        return None

    args: set[str] = set()
    if paren_open is not None and paren_close is not None and paren_close > paren_open + 1:
        a_names, _ = extract_decl_names(tokens, paren_open + 1, paren_close, user_types)
        args.update(a_names)

    locals_set: set[str] = set()
    refs: set[str] = set()
    callees: set[str] = set()

    # Walk function body statements for local decls, old-style input decls, and ID refs.
    i = semi + 1
    while i < end:
        k, v, _ = tokens[i]
        if v in PORT_DIRS or v in BUILTIN_VAR_TYPES or v in user_types or v in ("localparam", "parameter"):
            s_end = find_semi(tokens, i, end)
            d_names, _ = extract_decl_names(tokens, i, s_end, user_types)
            if v in PORT_DIRS:
                args.update(d_names)
            else:
                locals_set.update(d_names)
            # Still scan RHS expressions of any initializer/param inside the function.
            for j in range(i, s_end):
                jk, jv, _ = tokens[j]
                if jk == "ID" and jv not in SV_KEYWORDS:
                    prev_v = tokens[j - 1][1] if j > i else ""
                    nxt_v = tokens[j + 1][1] if j + 1 < s_end else ""
                    if prev_v not in (".", "::") and jv not in d_names:
                        if nxt_v == "(":
                            callees.add(jv)
                        else:
                            refs.add(jv)
            i = s_end + 1
            continue
        if v == "for" and i + 1 < end and tokens[i + 1][1] == "(":
            p_end = find_matching(tokens, i + 1, "(", ")", end)
            # Detect `for (int idx = ...)` loop variable.
            for j in range(i + 2, p_end):
                if tokens[j][1] in BUILTIN_VAR_TYPES and j + 1 < p_end and tokens[j + 1][0] == "ID":
                    locals_set.add(tokens[j + 1][1])
            i += 1
            continue
        if k == "ID" and v not in SV_KEYWORDS:
            prev_v = tokens[i - 1][1] if i > semi + 1 else ""
            nxt_v = tokens[i + 1][1] if i + 1 < end else ""
            if prev_v not in (".", "::"):
                if nxt_v == "(":
                    callees.add(v)
                elif nxt_v != "'":
                    refs.add(v)
        i += 1

    return {
        "name": fn_name,
        "args": args,
        "locals": locals_set,
        "refs": refs,
        "callees": callees,
    }


def analyze_module(
    tokens: list[tuple[str, str, int]],
    m_start: int,
    m_end: int,
    rel_path: str,
) -> list[dict]:
    findings: list[dict] = []
    constants: set[str] = set()
    signals: set[str] = set()
    user_types: set[str] = set()
    funcs: dict[str, dict] = {}
    cont_assign_calls: list[tuple[int, str]] = []

    # 1. Parse module header.
    i = m_start + 1
    if i < m_end and tokens[i][1] in ("automatic", "static"):
        i += 1
    if i < m_end and tokens[i][0] == "ID":
        i += 1  # module name
    while i < m_end and tokens[i][1] == "import":
        i = find_semi(tokens, i, m_end) + 1
    if i < m_end and tokens[i][1] == "#" and i + 1 < m_end and tokens[i + 1][1] == "(":
        p_close = find_matching(tokens, i + 1, "(", ")", m_end)
        p_names, _ = extract_decl_names(tokens, i + 2, p_close, user_types)
        constants.update(p_names)
        i = p_close + 1
    if i < m_end and tokens[i][1] == "(":
        port_close = find_matching(tokens, i, "(", ")", m_end)
        port_names, _ = extract_decl_names(tokens, i + 1, port_close, user_types)
        signals.update(port_names)
        i = port_close + 1
    header_semi = find_semi(tokens, i, m_end)
    body_start = header_semi + 1

    # 2. Walk module body (recursing cleanly through generate / for / if / begin blocks).
    i = body_start
    while i < m_end:
        k, v, ln = tokens[i]

        if v in ("function", "task"):
            f_end = i + 1
            while f_end < m_end and tokens[f_end][1] != "end" + v:
                if tokens[f_end][1] == "casex":
                    findings.append({
                        "rule": "unsafe_case",
                        "file": rel_path,
                        "line": tokens[f_end][2],
                        "message": "avoid `casex` in synthesizable RTL (treats input X/Z as don't-care); use `unique case (...) inside`",
                    })
                f_end += 1
            if v == "function":
                parsed = parse_function(tokens, i, f_end, user_types)
                if parsed:
                    funcs[parsed["name"]] = parsed
            i = f_end + 1
            continue

        if v in ("always", "always_ff", "always_comb", "always_latch", "initial", "final"):
            is_synth_proc = v.startswith("always")
            p_idx = i + 1
            if p_idx < m_end and tokens[p_idx][1] == "@":
                p_idx += 1
                if p_idx < m_end and tokens[p_idx][1] == "(":
                    p_idx = find_matching(tokens, p_idx, "(", ")", m_end) + 1
                elif p_idx < m_end and tokens[p_idx][1] == "*":
                    p_idx += 1
            nxt = skip_stmt(tokens, p_idx, m_end)
            if is_synth_proc:
                for j in range(p_idx, nxt):
                    if tokens[j][1] == "casex":
                        findings.append({
                            "rule": "unsafe_case",
                            "file": rel_path,
                            "line": tokens[j][2],
                            "message": "avoid `casex` in synthesizable RTL (treats input X/Z as don't-care); use `unique case (...) inside`",
                        })
            i = nxt
            continue

        if v == "typedef":
            s_end = find_semi(tokens, i, m_end)
            # Capture typedef target name (last ID before ';').
            t_name = None
            for j in range(s_end - 1, i, -1):
                if tokens[j][0] == "ID" and tokens[j][1] not in SV_KEYWORDS:
                    t_name = tokens[j][1]
                    break
            if t_name:
                user_types.add(t_name)
            # If typedef enum { ... }, collect enum member constants.
            if i + 1 < s_end and tokens[i + 1][1] == "enum":
                for j in range(i + 2, s_end):
                    if tokens[j][1] == "{":
                        b_close = find_matching(tokens, j, "{", "}", s_end)
                        e_names, _ = extract_decl_names(tokens, j + 1, b_close, user_types)
                        constants.update(e_names)
                        break
            i = s_end + 1
            continue

        if v in ("parameter", "localparam"):
            s_end = find_semi(tokens, i, m_end)
            c_names, _ = extract_decl_names(tokens, i + 1, s_end, user_types)
            constants.update(c_names)
            i = s_end + 1
            continue

        if v == "genvar":
            s_end = find_semi(tokens, i, m_end)
            g_names, _ = extract_decl_names(tokens, i + 1, s_end, user_types)
            constants.update(g_names)
            i = s_end + 1
            continue

        if v in PORT_DIRS:
            s_end = find_semi(tokens, i, m_end)
            p_names, _ = extract_decl_names(tokens, i + 1, s_end, user_types)
            signals.update(p_names)
            i = s_end + 1
            continue

        if v == "assign":
            s_end = find_semi(tokens, i, m_end)
            eq_idx = None
            depth = 0
            for j in range(i + 1, s_end):
                tv = tokens[j][1]
                if tv in ("(", "[", "{"):
                    depth += 1
                elif tv in (")", "]", "}"):
                    depth = max(0, depth - 1)
                elif tv == "=" and depth == 0:
                    eq_idx = j
                    break
            if eq_idx is not None:
                cont_assign_calls.extend(collect_rhs_calls(tokens, eq_idx + 1, s_end))
            i = s_end + 1
            continue

        if v == "wire":
            s_end = find_semi(tokens, i, m_end)
            w_names, _ = extract_decl_names(tokens, i + 1, s_end, user_types)
            signals.update(w_names)
            # Scan any continuous assignment RHS inside `wire ... = expr;`
            depth = 0
            in_rhs = False
            rhs_start = i + 1
            for j in range(i + 1, s_end + 1):
                tv = tokens[j][1] if j < s_end else ";"
                if tv in ("(", "[", "{"):
                    depth += 1
                elif tv in (")", "]", "}"):
                    depth = max(0, depth - 1)
                elif depth == 0 and tv == "=" and not in_rhs:
                    in_rhs = True
                    rhs_start = j + 1
                elif depth == 0 and tv in (",", ";") and in_rhs:
                    cont_assign_calls.extend(collect_rhs_calls(tokens, rhs_start, j))
                    in_rhs = False
            i = s_end + 1
            continue

        if v == "const":
            s_end = find_semi(tokens, i, m_end)
            c_names, _ = extract_decl_names(tokens, i + 1, s_end, user_types)
            constants.update(c_names)
            i = s_end + 1
            continue

        package_type = k == "ID" and i + 2 < m_end and tokens[i + 1][1] == "::" and tokens[i + 2][0] == "ID"
        if v in RTL_INLINE_INIT_TYPES or v in user_types or package_type:
            if package_type:
                i += 2
            s_end = find_semi(tokens, i, m_end)
            v_names, inits = extract_decl_names(tokens, i + 1, s_end, user_types, stop_on_init=True)
            signals.update(v_names)
            for init_name, init_ln in inits:
                findings.append({
                    "rule": "rtl_inline_init",
                    "file": rel_path,
                    "line": init_ln,
                    "message": (
                        f"time-0 inline initializer on RTL variable '{init_name}' is ignored by "
                        "synthesis (use separate declaration + assign, wire, or explicit reset)"
                    ),
                })
            i = s_end + 1
            continue

        # Generate structural wrappers: walk through into their body.
        if v in ("generate", "endgenerate", "else", "end"):
            i += 1
            continue
        if v == "begin":
            i += 1
            if i + 1 < m_end and tokens[i][1] == ":":
                i += 2  # skip `: block_label`
            continue
        if v in ("for", "if"):
            i += 1
            if i < m_end and tokens[i][1] == "(":
                p_close = find_matching(tokens, i, "(", ")", m_end)
                if v == "for":
                    for j in range(i + 1, p_close):
                        if tokens[j][1] in ("genvar", "int", "integer") and j + 1 < p_close and tokens[j + 1][0] == "ID":
                            constants.add(tokens[j + 1][1])
                i = p_close + 1
            continue
        if v in ("assert", "assume", "cover", "import", "property", "sequence"):
            i = find_semi(tokens, i, m_end) + 1
            continue

        # Skip module instantiations or other unrecognized statements cleanly.
        if k == "ID" and v not in SV_KEYWORDS:
            i = find_semi(tokens, i, m_end) + 1
            continue

        i += 1

    # 3. Guard A: transitive impure-read check for functions called in continuous assigns.
    direct_reads: dict[str, set[str]] = {}
    for fname, fdata in funcs.items():
        local_scope = fdata["args"] | fdata["locals"] | constants | {fname}
        direct_reads[fname] = (fdata["refs"] - local_scope) & signals

    trans_reads: dict[str, set[str]] = {fn: set(rs) for fn, rs in direct_reads.items()}
    for _ in range(len(funcs)):
        changed = False
        for fname, fdata in funcs.items():
            for callee in fdata["callees"]:
                if callee in trans_reads:
                    before = len(trans_reads[fname])
                    trans_reads[fname].update(trans_reads[callee])
                    if len(trans_reads[fname]) != before:
                        changed = True
        if not changed:
            break

    seen_impure: set[tuple[str, int]] = set()
    for ln, callee in cont_assign_calls:
        if callee in trans_reads and trans_reads[callee] and (callee, ln) not in seen_impure:
            seen_impure.add((callee, ln))
            sigs = ", ".join(sorted(trans_reads[callee]))
            findings.append({
                "rule": "impure_cont_func",
                "file": rel_path,
                "line": ln,
                "message": (
                    f"function '{callee}' called in continuous assignment implicitly reads module "
                    f"signal(s) [{sigs}] outside its argument list (IEEE 1800 §10.3 VCS/Xcelium sensitivity trap)"
                ),
            })

    return findings


def check_file(path: Path, base_dir: Path | None = None) -> list[dict]:
    """Run all cross-tool static guards on one synthesizable SV/Verilog file."""
    try:
        rel = str(path.resolve().relative_to(base_dir.resolve())) if base_dir else path.name
    except ValueError:
        rel = str(path)

    raw = path.read_text(errors="replace")
    synth_raw = filter_synthesis_view(raw)
    findings: list[dict] = []

    for lineno, line in enumerate(synth_raw.splitlines(), 1):
        m = PRAGMA_CASE_RE.search(line)
        if m:
            findings.append({
                "rule": "unsafe_case",
                "file": rel,
                "line": lineno,
                "message": (
                    f"avoid synthesis pragma '{m.group(1)}' (creates sim/synth mismatch); "
                    "use `unique case (...)` with explicit `default:`"
                ),
            })

    clean = strip_comments_and_strings(synth_raw)
    # A header included in a module may contain only declarations or tasks.
    if path.suffix.lower() in {".vh", ".svh"} and not re.search(r"\b(?:module|macromodule|package|interface|class)\b", clean):
        clean = "module header; " + clean + " endmodule"
    tokens = tokenize(clean)
    n = len(tokens)
    i = 0
    while i < n:
        if tokens[i][1] in ("module", "macromodule"):
            m_end = i + 1
            while m_end < n and tokens[m_end][1] != "endmodule":
                m_end += 1
            findings.extend(analyze_module(tokens, i, m_end, rel))
            i = m_end + 1
            continue
        i += 1

    findings.sort(key=lambda item: (item["file"], item["line"], item["rule"]))
    return findings


def run_static_guards(sources: list[Path], base_dir: Path | None = None) -> dict:
    """Run cross-tool static guards across all resolved RTL files."""
    sv_files = [p for p in sources if p.is_file() and p.suffix.lower() in {".v", ".sv", ".vh", ".svh"}]
    findings: list[dict] = []
    for path in sv_files:
        findings.extend(check_file(path, base_dir))
    return {
        "status": "not_run" if not sv_files else "fail" if findings else "pass",
        "files_checked": len(sv_files),
        "findings": findings,
    }
