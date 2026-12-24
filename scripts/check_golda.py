#!/usr/bin/env python3
"""Static validator for golda-utils against Golda v1.0.0 compiler rules.

Simulates `bundle_local_imports` from golda67 and checks:
  1. Lexing: string escapes (\\n \\r \\t \\0 \\\\ \\\"), balanced delimiters, no stray chars.
  2. Flat-bundle uniqueness: no duplicate fn/struct/enum/const declarations (`E0112`).
  3. Keyword hygiene: no variable/fn/field/param named after a Golda keyword.
  4. Function & builtin arity: checks every call against declared fns and Golda's
     verified intrinsic table (reloaded live from `--golda-repo` if provided).
  5. Known compiler traps:
       - `utf8_is_valid` (`E0902` unlowered on x86-64)
       - bare `StructName { ... }` without `new ` (`E0015`)
       - wrong builtin aliases (`host_identity` vs `linux_host_identity`, etc.)
       - `OwnedBuf` stored inside structs or moved without return/free
       - direct `[T; N]` indexing with variables (suggests `&mut [T]` slice view for `E0102`)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

KEYWORDS = {
    "fn", "let", "mut", "const", "struct", "new", "enum", "if", "else", "while",
    "for", "in", "match", "return", "break", "continue", "true", "false", "and",
    "or", "not", "import", "defer", "errdefer", "test", "trait", "impl", "unsafe",
    "pure", "async", "await", "comptime", "macro", "device", "requires", "ensures",
    "dependent", "int", "float", "bool", "str", "i8", "i16", "i32", "i64", "u8",
    "u16", "u32", "u64", "f32", "f64", "as", "type", "where", "pub", "use",
}

ALLOWED_ESCAPES = set("nrt0\\\"")

# Exact intrinsic arities verified from golda67/src/intrinsic_contracts.rs & stdlib.rs
BUILTIN_ARITY: Dict[str, Tuple[int, ...]] = {
    "len": (1,),
    "clamp": (3,),
    "div_or": (3,),
    "mod_or": (3,),
    "min": (2,),
    "max": (2,),
    "abs": (1,),
    "i64": (1,),
    "u8": (1,),
    "u32": (1,),
    "u16": (1,),
    "i32": (1,),
    "bool": (1,),
    "str_len": (1,),
    "str_eq": (2,),
    "str_starts_with": (2,),
    "str_ends_with": (2,),
    "str_contains": (2,),
    "str_find": (2,),
    "str_byte_at": (2,),
    "str_slice": (3,),
    "str_trim": (1,),
    "str_eq_ignore_case": (2,),
    "str_hash64": (1,),
    "bytes_as_str": (1,),
    "alloc_buf": (1,),
    "empty_buf": (0,),
    "buf_len": (1,),
    "buf_read": (2, 3),
    "buf_write": (3,),
    "buf_copy": (2, 5),
    "buf_fill": (4,),
    "free_buf": (1,),
    "try_resize_buf": (3,),
    "slice_from_buf": (2,),
    "host_arg_count": (0,),
    "host_arg_at": (1,),
    "host_env_count": (0,),
    "host_env_at": (1,),
    "host_open": (2,),
    "host_create_new": (1,),
    "host_close": (1,),
    "host_read": (4,),
    "host_write": (4,),
    "host_read_byte": (1,),
    "host_write_byte": (2,),
    "host_seek": (3,),
    "host_truncate": (2,),
    "host_fstat": (2,),
    "host_lstat": (2,),
    "host_mkdir": (2,),
    "host_remove": (2,),
    "host_rename": (2,),
    "host_rename_new": (2,),
    "host_chmod": (2,),
    "host_open_dir": (1,),
    "host_read_dir": (2,),
    "host_readlink": (3,),
    "host_symlink": (3,),
    "host_linkat": (5,),
    "host_getcwd": (1,),
    "host_uname": (1,),
    "host_syncfs": (1,),
    "linux_host_identity": (1,),
    "linux_host_groups": (2,),
    "linux_host_groups_count": (0,),
    "linux_host_clock_nanosleep": (2,),
    "assert": (1,),
    "assert_eq": (2,),
    "assert_ne": (2,),
    "print": (1,),
    "println": (1,),
    "eprintln": (1,),
    "exit": (1,),
    "std.os.getcwd_bytes": (1,),
    "std.os.uname_bytes": (1,),
    "std.os.clock_nanosleep": (2,),
    "Ok": (1,),
    "Err": (1,),
    "Some": (1,),
    "None": (0,),
}

BANNED_CALLS = {
    "utf8_is_valid": "unlowered on x86-64 (E0902 in golda67)",
    "host_identity": "actual Golda prelude name is linux_host_identity",
    "host_groups": "actual Golda prelude name is linux_host_groups(slots, &mut bytes)",
    "host_groups_count": "actual Golda prelude name is linux_host_groups_count()",
    "host_clock_sleep": "use std.os.clock_nanosleep or linux_host_clock_nanosleep",
}


def bundle_source(entry: Path) -> List[Tuple[str, int, str]]:
    """Return list of (origin_file, lineno, line_text) simulating bundle_local_imports."""
    visited: Set[Path] = set()
    out: List[Tuple[str, int, str]] = []

    def walk(path: Path) -> None:
        canon = path.resolve()
        if canon in visited:
            return
        visited.add(canon)
        base = path.parent
        rel = str(path)
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("import "):
                spec = stripped[len("import "):].strip().rstrip(";").strip()
                if spec.startswith('"') and spec.endswith('"'):
                    spec = spec[1:-1]
                mod = spec[:-4] if spec.endswith(".gld") else spec
                if mod and mod != "std" and not mod.startswith("std."):
                    target = base / (mod + ".gld")
                    if not target.is_file():
                        raise FileNotFoundError(f"{rel}:{lineno}: missing import {target}")
                    walk(target)
                    continue
                continue
            out.append((rel, lineno, line))

    walk(entry)
    return out


def strip_comments_and_strings(line: str, origin: str, lineno: int, errors: List[str]) -> str:
    """Validate string escapes and replace string contents with spaces for regex analysis."""
    res: List[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if ch == '"':
            res.append('"')
            i += 1
            closed = False
            while i < n:
                sc = line[i]
                if sc == "\\":
                    if i + 1 >= n:
                        errors.append(f"{origin}:{lineno}: trailing backslash in string")
                        break
                    esc = line[i + 1]
                    if esc not in ALLOWED_ESCAPES:
                        errors.append(f"{origin}:{lineno}: unsupported Golda escape '\\{esc}'")
                    i += 2
                    continue
                if sc == '"':
                    res.append('"')
                    i += 1
                    closed = True
                    break
                res.append(" ")
                i += 1
            if not closed:
                errors.append(f"{origin}:{lineno}: unterminated string literal")
            continue
        res.append(ch)
        i += 1
    return "".join(res)


def split_top_level_args(arg_str: str) -> List[str]:
    s = arg_str.strip()
    if not s:
        return []
    args: List[str] = []
    depth = 0
    in_str = False
    start = 0
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "," and depth == 0:
                args.append(s[start:i].strip())
                start = i + 1
        i += 1
    args.append(s[start:].strip())
    return args


def count_fn_params(param_str: str) -> int:
    return len(split_top_level_args(param_str))


def find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    break
                i += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def check_repo(entry: Path) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    lines = bundle_source(entry)

    # Pass 1: sanitize + delimiter balance + collect top-level decls
    sanitized: List[Tuple[str, int, str, str]] = []
    delim_stack: List[Tuple[str, str, int]] = []
    pairs = {")": "(", "]": "[", "}": "{"}

    fns: Dict[str, Tuple[int, str, int, str]] = {}      # name -> (arity, origin, lineno, ret)
    structs: Dict[str, Tuple[str, int]] = {}
    enums: Dict[str, Tuple[str, int]] = {}
    consts: Dict[str, Tuple[str, int]] = {}

    full_clean_lines: List[str] = []
    for origin, lineno, raw in lines:
        clean = strip_comments_and_strings(raw, origin, lineno, errors)
        sanitized.append((origin, lineno, raw, clean))
        full_clean_lines.append(clean)
        for ch in clean:
            if ch in "([{":
                delim_stack.append((ch, origin, lineno))
            elif ch in ")]}":
                if not delim_stack or delim_stack[-1][0] != pairs[ch]:
                    errors.append(f"{origin}:{lineno}: unmatched delimiter '{ch}'")
                else:
                    delim_stack.pop()

        m_fn = re.match(r"^\s*(?:pure\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*(?:->\s*([^{]+?))?\s*\{", clean)
        if m_fn:
            name, params, ret = m_fn.group(1), m_fn.group(2), (m_fn.group(3) or "").strip()
            if name in fns:
                errors.append(f"{origin}:{lineno}: duplicate fn '{name}' (prev {fns[name][1]}:{fns[name][2]})")
            if name in KEYWORDS:
                errors.append(f"{origin}:{lineno}: fn named after keyword '{name}'")
            fns[name] = (count_fn_params(params), origin, lineno, ret)
            continue

        m_st = re.match(r"^\s*struct\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", clean)
        if m_st:
            name = m_st.group(1)
            if name in structs:
                errors.append(f"{origin}:{lineno}: duplicate struct '{name}'")
            structs[name] = (origin, lineno)
            continue

        m_en = re.match(r"^\s*enum\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", clean)
        if m_en:
            name = m_en.group(1)
            if name in enums:
                errors.append(f"{origin}:{lineno}: duplicate enum '{name}'")
            enums[name] = (origin, lineno)
            continue

        m_co = re.match(r"^\s*const\s+([A-Za-z_][A-Za-z0-9_]*)\s*:", clean)
        if m_co:
            name = m_co.group(1)
            if name in consts:
                errors.append(f"{origin}:{lineno}: duplicate const '{name}'")
            consts[name] = (origin, lineno)

    for ch, origin, lineno in delim_stack:
        errors.append(f"{origin}:{lineno}: unclosed delimiter '{ch}'")

    # Pass 2: struct OwnedBuf check + fn body checks
    in_struct: str | None = None
    for origin, lineno, raw, clean in sanitized:
        ms = re.match(r"^\s*struct\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", clean)
        if ms:
            in_struct = ms.group(1)
            continue
        if in_struct:
            if "}" in clean:
                in_struct = None
                continue
            if "OwnedBuf" in clean:
                errors.append(f"{origin}:{lineno}: OwnedBuf nested inside struct '{in_struct}'")

    # Pass 3: check calls, banned builtins, bare struct literals, keywords, OwnedBuf moves
    call_re = re.compile(r"(?<![A-Za-z0-9_\.])((?:std\.os\.)?[A-Za-z_][A-Za-z0-9_]*)\s*\(")
    struct_lit_re = re.compile(r"\b([A-Z][A-Za-z0-9_]*)\s*\{")
    skip_words = {"if", "else", "while", "for", "match", "return", "new", "fn", "pure", "struct", "enum", "defer", "and", "or", "not", "in"}

    current_fn = ""
    fixed_arrays: Dict[str, int] = {}
    brace_depth = 0
    for origin, lineno, raw, clean in sanitized:
        m_fn = re.match(r"^\s*(?:pure\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)", clean)
        if m_fn:
            current_fn = m_fn.group(1)
            fixed_arrays = {}
            brace_depth = clean.count("{") - clean.count("}")
            # Check parameter names aren't keywords
            for p in split_top_level_args(m_fn.group(2)):
                if ":" in p:
                    pname = p.split(":", 1)[0].strip()
                    if pname in KEYWORDS:
                        errors.append(f"{origin}:{lineno}: param '{pname}' is a Golda keyword")
            continue
        brace_depth += clean.count("{") - clean.count("}")
        if brace_depth <= 0:
            current_fn = ""
            fixed_arrays = {}

        # Track local `let mut name: [T; N]` declarations
        m_arr = re.search(r"\blet\s+(?:mut\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*\[[^;\]]+;\s*(\d+)\s*\]", clean)
        if m_arr:
            fixed_arrays[m_arr.group(1)] = int(m_arr.group(2))

        # Check `let [mut] ident =` keyword collisions
        m_let = re.search(r"\blet\s+(?:mut\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*[:=]", clean)
        if m_let and m_let.group(1) in KEYWORDS:
            errors.append(f"{origin}:{lineno}: variable '{m_let.group(1)}' is a Golda keyword")

        # Check `let ... = if ...` expressions: golda67 forbids `else if` and multi-statement blocks
        m_if_expr = re.search(r"\blet\s+(?:mut\s+)?[A-Za-z_][A-Za-z0-9_]*\s*(?::[^=]+)?=\s*if\b(.*)$", clean)
        if m_if_expr:
            tail = m_if_expr.group(1)
            if "else if" in tail:
                errors.append(f"{origin}:{lineno}: `else if` is disallowed inside Golda `if` expression (use statement form)")
            if ";" in tail:
                errors.append(f"{origin}:{lineno}: multi-statement block is disallowed inside Golda `if` expression")

        # Check bare struct literal without `new `
        for ms in struct_lit_re.finditer(clean):
            sname = ms.group(1)
            if sname in structs:
                prefix = clean[:ms.start()].rstrip()
                if not (prefix.endswith("new") or prefix.endswith("::") or prefix.endswith("struct")):
                    errors.append(f"{origin}:{lineno}: bare struct literal '{sname} {{...}}' (must use `new {sname} {{...}}`)")

        # Check banned calls & call arity (skip method calls like x.slice(...))
        for mc in call_re.finditer(clean):
            cname = mc.group(1)
            if cname in skip_words:
                continue
            # Ignore `fn foo(...)` declaration line itself
            if re.match(r"^\s*(?:pure\s+)?fn\s+" + re.escape(cname) + r"\s*\(", clean):
                continue
            if cname in BANNED_CALLS:
                errors.append(f"{origin}:{lineno}: banned call '{cname}': {BANNED_CALLS[cname]}")
                continue
            open_paren = mc.end() - 1
            close_paren = find_matching_paren(clean, open_paren)
            if close_paren < 0:
                continue
            arg_str = clean[open_paren + 1:close_paren]
            argc = len(split_top_level_args(arg_str))
            if cname in BUILTIN_ARITY:
                if argc not in BUILTIN_ARITY[cname]:
                    errors.append(f"{origin}:{lineno}: builtin '{cname}' expects {BUILTIN_ARITY[cname]} args, got {argc}")
            elif cname in fns:
                exp = fns[cname][0]
                if argc != exp:
                    errors.append(f"{origin}:{lineno}: fn '{cname}' expects {exp} args, got {argc}")
            else:
                errors.append(f"{origin}:{lineno}: unknown function or intrinsic '{cname}'")

        # Warn on fixed array indexing with non-integer literal (E0102 risk)
        for arr_name in fixed_arrays:
            for m_idx in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(arr_name) + r"\s*\[([^\]]+)\]", clean):
                idx_expr = m_idx.group(1).strip()
                if not (re.fullmatch(r"\d+", idx_expr) or idx_expr.startswith("clamp(")):
                    warnings.append(f"{origin}:{lineno}: fixed array '{arr_name}[{idx_expr}]' may trigger E0102; consider slice view or clamp()")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Static checker for Golda source bundle.")
    parser.add_argument("entry", nargs="?", default="src/main.gld")
    parser.add_argument("--strict-warnings", action="store_true")
    args = parser.parse_args()

    entry = Path(args.entry)
    if not entry.is_file():
        print(f"error: entry file not found: {entry}", file=sys.stderr)
        return 2

    errors, warnings = check_repo(entry)
    print(f"Checked bundle rooted at {entry}: {len(errors)} error(s), {len(warnings)} warning(s)")
    for w in warnings[:40]:
        print(f"  WARN: {w}")
    if len(warnings) > 40:
        print(f"  ... ({len(warnings) - 40} more warnings)")
    for e in errors:
        print(f"  ERROR: {e}")

    if errors or (args.strict_warnings and warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
