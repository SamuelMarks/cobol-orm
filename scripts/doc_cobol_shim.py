#!/usr/bin/env python3
"""
@file doc_cobol_shim.py
@module cobol_orm_codegen
@brief Enriches cdd-c generated C89 COBOL ABI shim headers and sources with
100% Doxygen documentation pulled deterministically from the normalized FFI IR
JSON so `src/generated/` passes `doxygen Doxyfile.in` (`WARN_AS_ERROR=YES`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corm_py_error import CormPyError


def load_ir_docs(
    ir_path: str | Path,
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Build lookup tables for struct and field docstrings from FFI IR JSON.

    Args:
        ir_path: Filesystem path to the normalized FFI IR JSON document.

    Returns:
        Two-element tuple ``(struct_docs, field_docs)`` mapping struct names to
        brief descriptions and per-field docstring dictionaries.
    """
    data: dict[str, Any] = json.loads(Path(ir_path).read_text(encoding="utf-8"))
    struct_docs: dict[str, str] = {}
    field_docs: dict[str, dict[str, str]] = {}
    for node in data.get("nodes", []):
        name = node.get("name")
        if not isinstance(name, str) or not name:
            continue
        doc = str(node.get("doc_comment") or "").strip()
        if doc:
            struct_docs[name] = doc
        fmap: dict[str, str] = {}
        for fld in node.get("fields", []):
            fname = fld.get("name")
            fdoc = str(fld.get("doc_comment") or "").strip()
            if isinstance(fname, str) and fname and fdoc:
                fmap[fname] = fdoc
        if fmap:
            field_docs[name] = fmap
    return struct_docs, field_docs


def format_doxygen_brief(text: str, indent: str = "") -> str:
    """Format a single-line or multi-line docstring as a Doxygen block.

    Args:
        text: Raw docstring text (with or without ``@brief``).
        indent: Leading indentation prefix to prepend to the comment line.

    Returns:
        Formatted single-line Doxygen ``/** ... */`` string ending in ``\\n``.
    """
    clean = " ".join(line.strip() for line in text.splitlines() if line.strip())
    if "@brief" in clean:
        return f"{indent}/** {clean} */\n"
    return f"{indent}/** @brief {clean} */\n"


def prev_is_doc(out: Sequence[str]) -> bool:
    """Determine whether the last non-empty emitted line closes a Doxygen comment.

    Args:
        out: Sequence of previously emitted header lines.

    Returns:
        ``True`` if the most recent non-blank line ends with ``*/``, else ``False``.
    """
    for prev in reversed(out):
        s = prev.strip()
        if not s:
            continue
        return s.endswith("*/")
    return False


def annotate_shim_header(
    hdr_text: str,
    struct_docs: dict[str, str],
    field_docs: dict[str, dict[str, str]],
) -> str:
    """Inject missing Doxygen comments into a cdd-c COBOL shim header.

    Args:
        hdr_text: Original generated shim header C source text.
        struct_docs: Mapping of struct/union names to docstring text.
        field_docs: Nested mapping of struct/union names to field docstrings.

    Returns:
        Doxygen-complete C89 header text.
    """
    lines = hdr_text.splitlines(keepends=True)
    out: list[str] = []
    cur_struct: str | None = None
    in_struct = False

    guard_re = re.compile(r"^#define\s+(CDD_COBOL_SHIM_[A-Z0-9_]+)\s*$")
    defgroup_re = re.compile(r"^\*\s*@defgroup\s+([A-Za-z0-9_]+)\s+(.+?)\s*$")
    struct_re = re.compile(r"^(struct|union)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{\s*$")
    field_re = re.compile(r"^  .*?\b([A-Za-z_][A-Za-z0-9_]*)(?:\[\d+\])?;\s*$")

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        dm = defgroup_re.match(stripped)
        if dm and any("@file" in prev for prev in out[-6:]):
            out.append(" */\n")
            out.append("/**\n")
            out.append(line)
            out.append(f" * @brief {dm.group(2)}.\n")
            i += 1
            continue

        gm = guard_re.match(stripped)
        if gm:
            if not prev_is_doc(out):
                out.append(
                    f"/** @brief Header guard for generated shim ({gm.group(1)}). */\n"
                )
            out.append(line)
            i += 1
            continue

        if (
            "typedef __int64 cdd_cob_i64;" in line
            or "typedef long long cdd_cob_i64;" in line
            or "typedef long cdd_cob_i64;" in line
        ):
            if not prev_is_doc(out):
                out.append(
                    "/** @brief Portable 64-bit signed integer type for COBOL ABI shims. */\n"
                )
            out.append(line)
            i += 1
            continue

        if (
            "typedef unsigned __int64 cdd_cob_u64;" in line
            or "typedef unsigned long long cdd_cob_u64;" in line
            or "typedef unsigned long cdd_cob_u64;" in line
        ):
            if not prev_is_doc(out):
                out.append(
                    "/** @brief Portable 64-bit unsigned integer type for COBOL ABI shims. */\n"
                )
            out.append(line)
            i += 1
            continue

        if stripped.startswith("int cdd_cobol_str_to_pic_x("):
            if not prev_is_doc(out):
                out.append(
                    "/**\n"
                    " * @brief Copies a NUL-terminated C string into a space-padded COBOL PIC X buffer.\n"
                    " *\n"
                    " * @param[in] c_str Source NUL-terminated C string (or NULL for blank-fill).\n"
                    " * @param[out] cob_buf Destination COBOL PIC X character buffer.\n"
                    " * @param[in] cob_len Capacity of `cob_buf` in bytes.\n"
                    " * @return `0` on success, or `-1` if `cob_buf` is NULL.\n"
                    " */\n"
                )
            out.append(line)
            i += 1
            continue

        sm = struct_re.match(stripped)
        if sm:
            cur_struct = sm.group(2)
            in_struct = True
            if not prev_is_doc(out):
                sdoc = struct_docs.get(
                    cur_struct, f"ABI shim mirror of {sm.group(1)} {cur_struct}."
                )
                out.append(format_doxygen_brief(sdoc))
            out.append(line)
            i += 1
            continue

        if in_struct and stripped == "};":
            in_struct = False
            cur_struct = None
            out.append(line)
            i += 1
            continue

        if in_struct and cur_struct:
            fm = field_re.match(line)
            if fm and "/**<" not in line and not prev_is_doc(out):
                fname = fm.group(1)
                fdoc = field_docs.get(cur_struct, {}).get(
                    fname, f"ABI field `{fname}` of `{cur_struct}`."
                )
                out.append(format_doxygen_brief(fdoc, indent="  "))
                out.append(line)
                i += 1
                continue

        out.append(line)
        i += 1

    return "".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for annotating generated C89 COBOL ABI shim headers.

    Args:
        argv: Optional command-line argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        ``int(CormPyError.OK)`` on successful in-place header annotation.
    """
    parser = argparse.ArgumentParser(
        description="Annotate cdd-c COBOL shim header with Doxygen comments."
    )
    parser.add_argument("--ir", required=True, help="Path to normalized FFI IR JSON")
    parser.add_argument(
        "--header", required=True, help="Path to *_cobol_shim.h to annotate in place"
    )
    args = parser.parse_args(argv)

    struct_docs, field_docs = load_ir_docs(args.ir)
    hdr_path = Path(args.header)
    annotated = annotate_shim_header(
        hdr_path.read_text(encoding="utf-8"), struct_docs, field_docs
    )
    hdr_path.write_text(annotated, encoding="utf-8")
    return int(CormPyError.OK)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
