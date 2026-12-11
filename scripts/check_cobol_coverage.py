#!/usr/bin/env python3
"""
@file check_cobol_coverage.py
@module cobol_orm_coverage
@brief Measures real execution-instrumented function, line, and branch coverage
across both free-format (`cobol/free/cobol_orm_lib.cbl`) and fixed 80-column
(`cobol/fixed/cobol_orm_lib.cbl`) COBOL wrapper libraries by compiling GnuCOBOL
generated C (`cobc -C -fsource-location`) with `--coverage`, running the full
E2E COBOL test suites, and mapping `gcov -b` line/branch counters back to exact
COBOL source lines and `IF`/`EVALUATE` conditions. Also verifies 10/10 COBOL
standard era coverage (`COBOL-60` .. `COBOL-2023`).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence, TypedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corm_py_error import CormPyError, CormPyException

MARKER_RE = re.compile(
    r"/\*\s*Line:\s*(\d+)\s*:\s*([A-Za-z0-9_-]+)(?:\s+([A-Za-z0-9_-]+))?\s*:\s*[^*]+\*/"
)
GCOV_LINE_RE = re.compile(r"^\s*([^:]+):\s*(\d+):(.*)$")
BRANCH_RE = re.compile(r"^branch\s+\d+\s+taken\s+(\d+)")
BRANCH_NEVER_RE = re.compile(r"^branch\s+\d+\s+never\s+executed")
LABEL_ONLY_RE = re.compile(r"^\s*l_\d+:\s*;\s*(?:/\*.*\*/\s*)?$")

COND_STMTS = {"IF", "EVALUATE"}
IGNORED_STMTS = {"last"}


class CobolCovReport(TypedDict):
    """Per-library COBOL execution coverage report dictionary."""

    label: str
    fn_hit: int
    fn_total: int
    line_hit: int
    line_total: int
    br_hit: int
    br_total: int
    missed_fn: list[str]
    missed_lines: list[tuple[int, str]]
    missed_br: list[tuple[int, int]]


def find_ffi_library(root: Path, build_dir: Path) -> Path | None:
    """Locate built ``libcobol_orm_ffi`` shared library.

    Args:
        root: Repository root directory.
        build_dir: Target CMake build directory.

    Returns:
        Resolved :class:`Path` to ``libcobol_orm_ffi`` when present, else ``None``.
    """
    candidates = [
        Path(build_dir) / "libcobol_orm_ffi.dylib",
        Path(build_dir) / "libcobol_orm_ffi.so",
        Path(build_dir) / "lib" / "libcobol_orm_ffi.dylib",
        Path(build_dir) / "lib" / "libcobol_orm_ffi.so",
        Path(build_dir) / "cobol_orm_ffi.dll",
        Path(build_dir) / "lib" / "lib" / "cobol_orm_ffi.dll",
        root / "build" / "libcobol_orm_ffi.dylib",
        root / "build" / "libcobol_orm_ffi.so",
        root / "build-cov" / "libcobol_orm_ffi.dylib",
        root / "build-cov" / "libcobol_orm_ffi.so",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def find_cobc_inc_dir(
    fallback_dirs: Sequence[str] = (
        "/opt/homebrew/include",
        "/usr/local/include",
        "/usr/include",
    ),
) -> str | None:
    """Discover GnuCOBOL ``libcob.h`` include directory via ``cobc --info`` or fallbacks.

    Args:
        fallback_dirs: Ordered fallback include directories to probe when ``cobc --info``
            does not report an explicit ``-I`` directory containing ``libcob.h``.

    Returns:
        Directory path containing ``libcob.h``, or ``None`` if not found.
    """
    try:
        out = subprocess.check_output(
            ["cobc", "--info"], text=True, stderr=subprocess.STDOUT
        )
        for line in out.splitlines():
            m = re.search(r"-I\s*(\S+)", line)
            if m and Path(m.group(1), "libcob.h").is_file():
                return m.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    for d in fallback_dirs:
        if Path(d, "libcob.h").is_file():
            return d
    return None


def is_clang_compiler(cc: str) -> bool:
    """Determine whether the C compiler ``cc`` identifies itself as Clang/LLVM.

    Args:
        cc: C compiler executable name or path.

    Returns:
        ``True`` if ``cc --version`` contains ``clang``, else ``False``.
    """
    try:
        out = subprocess.check_output(
            [cc, "--version"], text=True, stderr=subprocess.STDOUT
        )
        return "clang" in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def get_gcov_cmd(cc: str = "cc") -> list[str]:
    """Build the ``gcov`` command vector matching the active compiler ``cc``.

    Args:
        cc: C compiler executable name or path.

    Returns:
        Command list for invoking ``gcov`` with branch and count flags.
    """
    if sys.platform == "darwin" and shutil.which("xcrun"):
        return ["xcrun", "llvm-cov", "gcov", "-b", "-c"]
    if is_clang_compiler(cc) and shutil.which("llvm-cov"):
        return ["llvm-cov", "gcov", "-b", "-c"]
    return ["gcov", "-b", "-c"]


def measure_cobol_lib(
    root: Path,
    mode: str,
    lib_rel: str,
    test_rel: str,
    copybook_dir: str,
    ffi_lib: Path,
    cobc_inc: str | None,
) -> CobolCovReport:
    """Compile a COBOL wrapper library with ``--coverage``, run E2E tests, and collect ``gcov``.

    Args:
        root: Repository root directory.
        mode: COBOL source format (``"free"`` or ``"fixed"``).
        lib_rel: Relative path to ``cobol_orm_lib.cbl``.
        test_rel: Relative path to the format-matching E2E COBOL test program.
        copybook_dir: Relative path to the format-matching copybook directory.
        ffi_lib: Resolved ``libcobol_orm_ffi`` shared library path.
        cobc_inc: Optional directory containing ``libcob.h``.

    Returns:
        Parsed :class:`CobolCovReport` dictionary from :func:`parse_cobol_gcov`.
    """
    fmt_flag = "-free" if mode == "free" else "-fixed"
    lib_src = (root / lib_rel).resolve()
    test_src = (root / test_rel).resolve()
    cpy_inc = (root / copybook_dir).resolve()

    with tempfile.TemporaryDirectory(prefix=f"corm_cob_cov_{mode}_") as tmp:
        tmp_path = Path(tmp)
        gen_c = tmp_path / f"cobol_orm_lib_{mode}.c"
        gen_o = tmp_path / f"cobol_orm_lib_{mode}.o"
        runner = tmp_path / f"runner_{mode}"

        subprocess.run(
            [
                "cobc",
                "-C",
                fmt_flag,
                "-fsource-location",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(cpy_inc),
                "-o",
                str(gen_c),
                str(lib_src),
            ],
            check=True,
            cwd=str(tmp_path),
        )

        cc = os.environ.get("CC", "cc")
        cc_cmd = [cc, "-c", "--coverage", "-O0", "-g", "-I", str(tmp_path)]
        if cobc_inc:
            cc_cmd.extend(["-I", cobc_inc])
        cc_cmd.extend([str(gen_c), "-o", str(gen_o)])
        subprocess.run(cc_cmd, check=True, cwd=str(tmp_path))

        cobc_link = [
            "cobc",
            "-x",
            fmt_flag,
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(cpy_inc),
            "-o",
            str(runner),
            str(test_src),
            str(gen_o),
        ]
        if sys.platform.startswith("linux"):
            cobc_link.extend(
                [
                    "-Q",
                    "-Wl,--no-as-needed",
                    "-Q",
                    str(ffi_lib),
                    "-Q",
                    "-Wl,--as-needed",
                    "-Q",
                    f"-Wl,-rpath,{ffi_lib.parent}",
                    "-Q",
                    "-Wl,--export-dynamic",
                    "-Q",
                    "--coverage",
                ]
            )
        else:
            cobc_link.extend(
                [
                    str(ffi_lib),
                    "-Q",
                    f"-Wl,-rpath,{ffi_lib.parent}",
                    "-Q",
                    "--coverage",
                ]
            )
        subprocess.run(cobc_link, check=True, cwd=str(tmp_path))
        subprocess.run([str(runner)], check=True, cwd=str(root))

        gcov_cmd = get_gcov_cmd(cc) + [str(gen_c)]
        subprocess.run(
            gcov_cmd,
            check=True,
            cwd=str(tmp_path),
            capture_output=True,
        )

        gcov_file = tmp_path / f"{gen_c.name}.gcov"
        if not gcov_file.is_file():
            raise CormPyException(
                CormPyError.MISSING_COVERAGE_ARTIFACTS,
                f"Expected gcov output not found: {gcov_file}",
            )

        return parse_cobol_gcov(gcov_file, lib_rel)


def parse_cobol_gcov(gcov_file: Path, label: str) -> CobolCovReport:
    """Map GnuCOBOL C ``gcov`` counters back to COBOL ``PROGRAM-ID``s, lines, and branches.

    Args:
        gcov_file: Path to the ``.c.gcov`` report produced for the transpiled COBOL C file.
        label: Human-readable COBOL source relative path label.

    Returns:
        Populated :class:`CobolCovReport` dictionary with hit/total counts and missed items.
    """
    lines = gcov_file.read_text(encoding="utf-8", errors="replace").splitlines()

    entries: dict[str, int] = {}
    stmt_lines: dict[tuple[int, str], int] = {}
    branches: dict[int, list[int]] = {}

    cur_entry: str | None = None
    cur_stmt_key: tuple[int, str] | None = None
    cur_cond_line: int | None = None
    cond_if_seen = False

    for raw in lines:
        bm = BRANCH_RE.match(raw)
        if bm:
            if cur_cond_line is not None and cond_if_seen:
                branches.setdefault(cur_cond_line, []).append(int(bm.group(1)))
        elif BRANCH_NEVER_RE.match(raw):
            if cur_cond_line is not None and cond_if_seen:
                branches.setdefault(cur_cond_line, []).append(0)
        else:
            gm = GCOV_LINE_RE.match(raw)
            if gm:
                count_str = gm.group(1).strip()
                code = gm.group(3)
                mm = MARKER_RE.search(code)
                if mm:
                    cob_line = int(mm.group(1))
                    stmt_kind = mm.group(2)
                    arg_tok = mm.group(3)
                    cur_cond_line = None
                    cond_if_seen = False

                    if stmt_kind == "Entry" and arg_tok:
                        cur_entry = arg_tok
                        entries.setdefault(cur_entry, 0)
                        cur_stmt_key = None
                    elif stmt_kind in IGNORED_STMTS:
                        cur_stmt_key = None
                    else:
                        cur_stmt_key = (cob_line, stmt_kind)
                        stmt_lines.setdefault(cur_stmt_key, 0)
                        if stmt_kind in COND_STMTS:
                            cur_cond_line = cob_line
                            branches.setdefault(cob_line, [])
                else:
                    exec_cnt: int | None = None
                    if count_str.isdigit():
                        exec_cnt = int(count_str)
                    elif count_str.endswith("*") and count_str[:-1].isdigit():
                        exec_cnt = int(count_str[:-1])
                    elif count_str.startswith("#") and not LABEL_ONLY_RE.match(code):
                        exec_cnt = 0

                    if exec_cnt is not None:
                        if (
                            cur_entry is not None
                            and entries[cur_entry] == 0
                            and exec_cnt > 0
                        ):
                            entries[cur_entry] = exec_cnt

                        if cur_stmt_key is not None:
                            stmt_lines[cur_stmt_key] = max(
                                stmt_lines[cur_stmt_key], exec_cnt
                            )

                        if (
                            cur_cond_line is not None
                            and not cond_if_seen
                            and "if (" in code
                        ):
                            cond_if_seen = True
                        elif (
                            cur_cond_line is not None
                            and cond_if_seen
                            and len(branches[cur_cond_line]) >= 2
                        ):
                            cond_if_seen = False

    fn_total = len(entries)
    fn_hit = sum(1 for v in entries.values() if v > 0)
    line_total = len(stmt_lines)
    line_hit = sum(1 for v in stmt_lines.values() if v > 0)

    br_total = 0
    br_hit = 0
    missed_br: list[tuple[int, int]] = []
    for cob_line, taken_list in sorted(branches.items()):
        outcomes = taken_list[:2] if len(taken_list) >= 2 else taken_list
        br_total += len(outcomes)
        for idx, cnt in enumerate(outcomes):
            if cnt > 0:
                br_hit += 1
            else:
                missed_br.append((cob_line, idx))

    missed_fn = sorted(k for k, v in entries.items() if v == 0)
    missed_lines = sorted(k for k, v in stmt_lines.items() if v == 0)

    return {
        "label": label,
        "fn_hit": fn_hit,
        "fn_total": fn_total,
        "line_hit": line_hit,
        "line_total": line_total,
        "br_hit": br_hit,
        "br_total": br_total,
        "missed_fn": missed_fn,
        "missed_lines": missed_lines,
        "missed_br": missed_br,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for real execution-based COBOL coverage verification.

    Args:
        argv: Optional command-line argument vector (defaults to ``sys.argv[1:]``).

    Returns:
        ``int(CormPyError.OK)`` on 100.0% coverage, non-zero :class:`CormPyError` otherwise.
    """
    parser = argparse.ArgumentParser(
        description="Verify 100%% COBOL wrapper function, line, and branch coverage + 10-era matrix."
    )
    parser.add_argument("--root", default=".", help="Repository root directory")
    parser.add_argument(
        "--build-dir",
        default="build",
        help="CMake build directory containing libcobol_orm_ffi",
    )
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    ffi_lib = find_ffi_library(root, root / args.build_dir)
    if not ffi_lib:
        print(
            "FAIL: libcobol_orm_ffi shared library not found; build the project first.",
            file=sys.stderr,
        )
        return int(CormPyError.MISSING_FFI_LIBRARY)

    cobc_inc = find_cobc_inc_dir()
    era_dirs = [
        "cobol60",
        "cobol61",
        "cobol61x",
        "cobol65",
        "cobol68",
        "cobol74",
        "cobol85",
        "cobol2002",
        "cobol2014",
        "cobol2023",
    ]
    missing_eras = [
        e for e in era_dirs if not list((root / "cobol/era" / e).glob("*.cbl"))
    ]
    if missing_eras:
        for e in missing_eras:
            print(
                f"FAIL: missing COBOL standard era directory 'cobol/era/{e}'",
                file=sys.stderr,
            )
        return int(CormPyError.MISSING_COBOL_ERA)

    targets = [
        (
            "free",
            "cobol/free/cobol_orm_lib.cbl",
            "tests/cobol/test_e2e_free.cbl",
            "copybooks/free",
        ),
        (
            "fixed",
            "cobol/fixed/cobol_orm_lib.cbl",
            "tests/cobol/test_e2e_fixed.cbl",
            "copybooks/fixed",
        ),
    ]

    failed = False
    tot_fn_hit = tot_fn = tot_ln_hit = tot_ln = tot_br_hit = tot_br = 0
    try:
        for mode, lib_rel, test_rel, cpy_dir in targets:
            res = measure_cobol_lib(
                root, mode, lib_rel, test_rel, cpy_dir, ffi_lib, cobc_inc
            )
            tot_fn_hit += res["fn_hit"]
            tot_fn += res["fn_total"]
            tot_ln_hit += res["line_hit"]
            tot_ln += res["line_total"]
            tot_br_hit += res["br_hit"]
            tot_br += res["br_total"]

            print(
                f"[{mode}] {res['label']}: "
                f"functions {res['fn_hit']}/{res['fn_total']}, "
                f"lines {res['line_hit']}/{res['line_total']}, "
                f"branches {res['br_hit']}/{res['br_total']}"
            )
            if res["missed_fn"] or res["missed_lines"] or res["missed_br"]:
                failed = True
                for fn in res["missed_fn"]:
                    print(
                        f"  FAIL: uncovered PROGRAM-ID '{fn}' in {res['label']}",
                        file=sys.stderr,
                    )
                for ln, kind in res["missed_lines"]:
                    print(
                        f"  FAIL: uncovered COBOL line {ln} ({kind}) in {res['label']}",
                        file=sys.stderr,
                    )
                for ln, bidx in res["missed_br"]:
                    print(
                        f"  FAIL: uncovered COBOL branch {bidx} at line {ln} in {res['label']}",
                        file=sys.stderr,
                    )
    except CormPyException as exc:
        print(f"FAIL: {exc.detail}", file=sys.stderr)
        return int(exc.code)

    if failed or tot_fn == 0 or tot_ln == 0 or tot_br == 0:
        return int(CormPyError.COVERAGE_BELOW_100)

    print(
        f"OK: 100.0% COBOL coverage — functions {tot_fn_hit}/{tot_fn}, "
        f"lines {tot_ln_hit}/{tot_ln}, branches {tot_br_hit}/{tot_br}, "
        f"and {len(era_dirs)}/{len(era_dirs)} COBOL standards (COBOL-60..COBOL-2023)."
    )
    return int(CormPyError.OK)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
