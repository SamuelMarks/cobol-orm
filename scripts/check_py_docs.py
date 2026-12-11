#!/usr/bin/env python3
"""
@file check_py_docs.py
@module cobol_orm_docs
@brief Enforces 100.00% Python documentation coverage across file (@file/@brief),
module (@module), class, function (summary + Returns), and arg (formal parameters
in Args) across scripts/*.py and tests/python/*.py using Python's ast module.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path
from typing import Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corm_py_error import CormPyError

ARG_ENTRY_RE = re.compile(r"^\s*\*{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*:")


def extract_documented_args(docstring: str) -> set[str]:
    """Extract parameter names documented inside an ``Args:`` docstring section.

    Args:
        docstring: Cleaned function or method docstring text.

    Returns:
        Set of documented parameter identifier strings.
    """
    documented: set[str] = set()
    in_args = False
    args_indent: int | None = None

    for raw_line in docstring.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if stripped == "Args:":
            in_args = True
            args_indent = indent
            continue
        if in_args:
            if (
                args_indent is not None
                and indent <= args_indent
                and stripped.endswith(":")
            ):
                in_args = False
                continue
            match = ARG_ENTRY_RE.match(raw_line)
            if match and (args_indent is None or indent > args_indent):
                documented.add(match.group(1))
    return documented


def function_needs_returns_doc(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Determine whether ``node`` returns a non-``None`` value requiring ``Returns:``.

    Args:
        node: Parsed Python AST function or method definition node.

    Returns:
        ``True`` if ``Returns:`` documentation is required, else ``False``.
    """
    if node.returns is not None:
        if isinstance(node.returns, ast.Constant) and node.returns.value is None:
            return False
        return not (isinstance(node.returns, ast.Name) and node.returns.id == "None")
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Return)
            and child.value is not None
            and not (
                isinstance(child.value, ast.Constant) and child.value.value is None
            )
        ):
            return True
    return False


def formal_arg_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Collect all formal parameter names (excluding ``self`` and ``cls``) on ``node``.

    Args:
        node: Parsed Python AST function or method definition node.

    Returns:
        Ordered list of formal parameter names requiring ``Args:`` entries.
    """
    raw_args: list[ast.arg] = (
        list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
    )
    if node.args.vararg is not None:
        raw_args.append(node.args.vararg)
    if node.args.kwarg is not None:
        raw_args.append(node.args.kwarg)
    return [a.arg for a in raw_args if a.arg not in ("self", "cls")]


def audit_python_files(
    root: Path, rel_dirs: Sequence[str] = ("scripts", "tests/python")
) -> int:
    """Audit Python directories for 100.00% file, module, class, function, and arg docs.

    Args:
        root: Repository root directory path.
        rel_dirs: Relative directory paths under ``root`` containing ``*.py`` files.

    Returns:
        ``int(CormPyError.OK)`` on 100.00% coverage, else ``DOC_COVERAGE_FAILED``.
    """
    py_files: list[Path] = []
    for rel_dir in rel_dirs:
        sub = root / rel_dir
        if sub.is_dir():
            py_files.extend(sorted(sub.glob("*.py")))

    totals = {"file": 0, "module": 0, "class": 0, "function": 0, "arg": 0}
    covered = {"file": 0, "module": 0, "class": 0, "function": 0, "arg": 0}
    errors: list[str] = []

    if not py_files:
        errors.append("No Python files discovered for documentation audit")

    for py_path in py_files:
        rel = py_path.relative_to(root).as_posix()
        src = py_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        mod_doc = ast.get_docstring(tree) or ""

        totals["file"] += 1
        if "@file" in mod_doc and "@brief" in mod_doc:
            covered["file"] += 1
        else:
            errors.append(f"{rel}:1: missing @file or @brief in module docstring")

        totals["module"] += 1
        if "@module" in mod_doc:
            covered["module"] += 1
        else:
            errors.append(f"{rel}:1: missing @module in module docstring")

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                totals["class"] += 1
                cdoc = ast.get_docstring(node) or ""
                if cdoc.strip():
                    covered["class"] += 1
                else:
                    errors.append(
                        f"{rel}:{node.lineno}: undocumented class '{node.name}'"
                    )

            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                totals["function"] += 1
                fdoc = ast.get_docstring(node) or ""
                needs_ret = function_needs_returns_doc(node)
                has_ret = (not needs_ret) or ("Returns:" in fdoc)
                if fdoc.strip() and has_ret:
                    covered["function"] += 1
                else:
                    errors.append(
                        f"{rel}:{node.lineno}: incomplete docstring/Returns on '{node.name}'"
                    )

                doc_args = extract_documented_args(fdoc)
                for pname in formal_arg_names(node):
                    totals["arg"] += 1
                    if pname in doc_args:
                        covered["arg"] += 1
                    else:
                        errors.append(
                            f"{rel}:{node.lineno}: undocumented arg '{pname}' in '{node.name}'"
                        )

    for key in ("file", "module", "class", "function", "arg"):
        tot = totals[key]
        cov = covered[key]
        pct = 100.0 if tot == 0 else (100.0 * cov / tot)
        print(f"[PY-DOC] {key:8s}: {cov:4d}/{tot:4d} ({pct:6.2f}%)")
        if cov != tot:
            errors.append(f"Python {key} doc coverage < 100.00%")

    if errors:
        for err in errors:
            sys.stderr.write(f"[PY-DOC] ERROR: {err}\n")
        return int(CormPyError.DOC_COVERAGE_FAILED)

    print("[PY-DOC] PASS: 100.00% Python doc coverage across all 5 granularities.")
    return int(CormPyError.OK)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for ``check_py_docs.py``.

    Args:
        argv: Optional command-line argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        ``0`` on 100.00% Python doc coverage, non-zero otherwise.
    """
    parser = argparse.ArgumentParser(
        description="Enforce 100%% Python doc coverage across scripts and tests."
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root directory",
    )
    args = parser.parse_args(argv)
    return audit_python_files(Path(args.root).resolve())


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
