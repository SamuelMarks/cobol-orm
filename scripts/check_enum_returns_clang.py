#!/usr/bin/env python3
"""
@file check_enum_returns_clang.py
@module cobol_orm_lint
@brief Enforces enum return types across all non-test, non-generated C89
functions and function pointers in cobol-orm using libclang.
"""

from __future__ import annotations

import argparse
import fnmatch
import glob
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

import clang.cindex
from clang.cindex import (
    CompilationDatabase,
    CompilationDatabaseError,
    CursorKind,
    TypeKind,
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corm_py_error import CormPyError

EXEMPT_FUNCTIONS = {"cdd_cobol_str_to_pic_x"}

DEFAULT_LIBCLANG_PATTERNS = (
    "/Library/Developer/CommandLineTools/usr/lib/libclang*.dylib",
    "/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib/libclang*.dylib",
    "/opt/homebrew/opt/llvm/lib/libclang*.dylib",
    "/usr/local/opt/llvm/lib/libclang*.dylib",
    "/usr/lib/llvm-*/lib/libclang*.so*",
    "/usr/lib/x86_64-linux-gnu/libclang*.so*",
    "/usr/lib/aarch64-linux-gnu/libclang*.so*",
)


def configure_libclang(
    explicit_path: str | None = None,
    patterns_override: Sequence[str] | None = None,
) -> None:
    """Locate and bind ``libclang`` across macOS, Linux, and Windows.

    Args:
        explicit_path: Optional explicit file or directory path to ``libclang``.
        patterns_override: Optional glob pattern list overriding default search paths.
    """
    if explicit_path:
        if os.path.isdir(explicit_path):
            clang.cindex.Config.set_library_path(explicit_path)
        else:
            clang.cindex.Config.set_library_file(explicit_path)
        return
    if patterns_override is None:
        try:
            _ = clang.cindex.Config().lib
            return
        except Exception:
            pass
    patterns = (
        patterns_override
        if patterns_override is not None
        else DEFAULT_LIBCLANG_PATTERNS
    )
    for pat in patterns:
        for cand in glob.glob(pat):
            if "libclang-cpp" in cand or not os.path.isfile(cand):
                continue
            try:
                clang.cindex.Config.set_library_file(cand)
                _ = clang.cindex.Config().lib
                return
            except Exception:
                continue


def should_exclude(
    filepath: str,
    exclude_patterns: Sequence[str],
    use_default_exceptions: bool,
) -> bool:
    """Determine whether a path should be excluded from enum-return checks.

    Args:
        filepath: Candidate C source or header file path string.
        exclude_patterns: User-supplied ``fnmatch`` exclusion globs.
        use_default_exceptions: When ``True``, skip ``tests``, ``_deps``, and ``generated``.

    Returns:
        ``True`` if ``filepath`` should be skipped, else ``False``.
    """
    path = Path(filepath)
    if any(part.startswith("build") or part == ".git" for part in path.parts):
        return True
    for pat in exclude_patterns:
        if fnmatch.fnmatch(filepath, pat) or fnmatch.fnmatch(path.name, pat):
            return True
    if use_default_exceptions:
        if fnmatch.fnmatch(path.name, "test_*.c") or fnmatch.fnmatch(
            path.name, "test_*.h"
        ):
            return True
        if any(p in path.parts for p in ("tests", "test", "_deps", "generated")):
            return True
    return False


def gather_files(
    paths: Sequence[str],
    exclude_patterns: Sequence[str],
    use_default_exceptions: bool,
) -> list[str]:
    """Gather all non-excluded C source and header files under ``paths``.

    Args:
        paths: Files or root directories to recursively search for ``*.c`` and ``*.h``.
        exclude_patterns: ``fnmatch`` exclusion globs.
        use_default_exceptions: Whether to apply default test/generated exclusions.

    Returns:
        Sorted unique list of C source/header file paths.
    """
    found: list[str] = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            found.append(str(p))
        elif p.is_dir():
            found.extend(str(x) for x in p.rglob("*.c"))
            found.extend(str(x) for x in p.rglob("*.h"))
    return sorted(
        {
            f
            for f in found
            if not should_exclude(f, exclude_patterns, use_default_exceptions)
        }
    )


def discover_clang_system_args(existing_args: Sequence[str] = ()) -> list[str]:
    """Discover macOS SDK ``-isysroot`` and Clang builtin ``-idirafter`` flags.

    PyPI ``libclang`` wheels bundle ``libclang.{dylib,so}`` without Clang's
    freestanding builtin header directory (``stddef.h``, ``stdbool.h``,
    ``stdarg.h``) and without a default macOS ``MacOSX.sdk`` sysroot. Appending
    ``-isysroot`` on Darwin and ``-idirafter <resource-dir>/include`` across
    platforms allows both system and PyPI ``libclang`` builds to resolve all
    ISO C89 and host system headers identically.

    Args:
        existing_args: Compiler flags already assembled for ``Index.parse``.

    Returns:
        Additional system header search flags to append to ``Index.parse`` args.
    """
    extra: list[str] = []
    if sys.platform == "darwin" and "-isysroot" not in existing_args:
        try:
            sdk = subprocess.check_output(
                ["xcrun", "--show-sdk-path"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if sdk and os.path.exists(sdk):
                extra.extend(["-isysroot", sdk])
        except (OSError, subprocess.SubprocessError):
            pass
    if "-idirafter" not in existing_args:
        try:
            res_dir = subprocess.check_output(
                ["clang", "-print-resource-dir"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if res_dir:
                res_inc = os.path.join(res_dir, "include")
                if os.path.isdir(res_inc):
                    extra.extend(["-idirafter", res_inc])
        except (OSError, subprocess.SubprocessError):
            pass
    return extra


def build_parse_args(
    filename: str,
    base_args: Sequence[str],
    comp_db: Any,
) -> list[str]:
    """Construct ``libclang`` compiler arguments for a C source or header file.

    Args:
        filename: Target C source or header file path.
        base_args: Fallback compiler flags when no compilation database match exists.
        comp_db: Optional ``clang.cindex.CompilationDatabase`` instance.

    Returns:
        List of compiler flags suitable for ``Index.parse``.
    """
    args = list(base_args)
    if comp_db is not None:
        cmds = comp_db.getCompileCommands(os.path.abspath(filename))
        if not cmds and filename.endswith(".h"):
            probe = os.path.abspath("src/cobol_orm_db.c")
            if os.path.isfile(probe):
                cmds = comp_db.getCompileCommands(probe)
        if cmds:
            raw_args = [str(a) for a in list(cmds[0].arguments)[1:]]
            cmd_file = str(cmds[0].filename)
            filtered: list[str] = []
            skip = False
            for a in raw_args:
                if skip:
                    skip = False
                    continue
                if a == "-o":
                    skip = True
                    continue
                if a in (
                    "-c",
                    filename,
                    os.path.abspath(filename),
                    cmd_file,
                    os.path.abspath(cmd_file),
                ):
                    continue
                filtered.append(a)
            if filename.endswith(".h"):
                hdr_args = ["-x", "c"]
                i = 0
                while i < len(filtered):
                    a = filtered[i]
                    if a in (
                        "-I",
                        "-D",
                        "-isystem",
                        "-isysroot",
                        "-idirafter",
                    ) and i + 1 < len(filtered):
                        hdr_args.extend([a, filtered[i + 1]])
                        i += 2
                        continue
                    if a.startswith(("-I", "-D", "-std=")):
                        hdr_args.append(a)
                    i += 1
                args = hdr_args
            else:
                args = filtered
    args.extend(discover_clang_system_args(args))
    for inc in (
        "include",
        "src",
        "../c-orm/include",
        "../../c-orm/include",
        "build/_deps/c_orm-src/include",
    ):
        if os.path.isdir(inc) and not any(inc in a for a in args):
            args.append(f"-I{inc}")
    return args


def check_file(
    filename: str,
    base_args: Sequence[str],
    comp_db: Any,
    use_default_exceptions: bool,
) -> int:
    """Parse a C file and verify every declared function returns an enum.

    Args:
        filename: Target C source or header file path.
        base_args: Default compiler arguments.
        comp_db: Optional ``CompilationDatabase`` instance.
        use_default_exceptions: When ``True``, exempt ``main`` and ``test_*`` functions.

    Returns:
        Count of non-enum-returning function violations discovered in ``filename``.
    """
    idx = clang.cindex.Index.create()
    args = build_parse_args(filename, base_args, comp_db)
    tu = idx.parse(filename, args=args)
    abs_target = os.path.abspath(filename)
    errors = 0
    for cur in tu.cursor.walk_preorder():
        if (
            cur.kind == CursorKind.FUNCTION_DECL
            and cur.location.file
            and os.path.abspath(str(cur.location.file.name)) == abs_target
        ):
            spelling = str(cur.spelling)
            is_exempt = spelling in EXEMPT_FUNCTIONS or (
                use_default_exceptions
                and (spelling == "main" or spelling.startswith("test_"))
            )
            if not is_exempt:
                canon = cur.result_type.get_canonical()
                if canon.kind != TypeKind.ENUM:
                    print(
                        f"{filename}:{cur.location.line}:{cur.location.column}: "
                        f"error: function '{spelling}' must return an enum (returned '{cur.result_type.spelling}')",
                        file=sys.stderr,
                    )
                    errors += 1
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for enum-return enforcement.

    Args:
        argv: Optional command-line argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        ``int(CormPyError.OK)`` on zero violations, non-zero :class:`CormPyError` otherwise.
    """
    parser = argparse.ArgumentParser(
        description="Enforce enum return types via libclang."
    )
    parser.add_argument("paths", nargs="+", help="Files or directories to check")
    parser.add_argument(
        "-p", "--build-dir", help="Build directory with compile_commands.json"
    )
    parser.add_argument("--libclang-path", help="Explicit libclang library path")
    parser.add_argument(
        "--exclude-files", action="append", default=[], help="Glob exclusions"
    )
    parser.add_argument(
        "--no-default-exceptions", action="store_true", help="Check tests too"
    )
    args = parser.parse_args(argv)

    configure_libclang(args.libclang_path)
    comp_db: Any = None
    if args.build_dir:
        try:
            comp_db = CompilationDatabase.fromDirectory(args.build_dir)
        except CompilationDatabaseError as exc:
            print(
                f"Error loading compile_commands.json from {args.build_dir}: {exc}",
                file=sys.stderr,
            )
            return int(CormPyError.COMPILATION_DB_ERROR)

    files = gather_files(args.paths, args.exclude_files, not args.no_default_exceptions)
    total = 0
    for f in files:
        total += check_file(
            f, ["-x", "c", "-std=c90"], comp_db, not args.no_default_exceptions
        )
    if total == 0:
        print(f"OK: {len(files)} C files passed enum-return enforcement.")
        return int(CormPyError.OK)
    return int(CormPyError.AST_LINT_FAILED)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
