#!/usr/bin/env python3
"""
@file test_coverage_and_shields.py
@module cobol_orm_py_tests
@brief Unit tests achieving 100% function, line, and branch coverage across
check_cobol_coverage.py, generate_undercovered.py, and update_shields.py.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import check_cobol_coverage
import generate_undercovered
import update_shields
from corm_py_error import CormPyError, CormPyException


def test_check_cobol_coverage_discovery_and_gcov_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise library/header discovery, compiler probes, and gcov parser arcs.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture.
    """
    # find_ffi_library: missing vs present
    assert check_cobol_coverage.find_ffi_library(tmp_path, tmp_path / "b") is None
    bdir = tmp_path / "b"
    bdir.mkdir()
    fake_so = bdir / "libcobol_orm_ffi.so"
    fake_so.write_text("", encoding="utf-8")
    assert check_cobol_coverage.find_ffi_library(tmp_path, bdir) == fake_so.resolve()

    # find_cobc_inc_dir: via cobc --info, via fallback_dirs, and None
    inc_dir = tmp_path / "cob_inc"
    inc_dir.mkdir()
    (inc_dir / "libcob.h").write_text("/* stub */\n", encoding="utf-8")
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: f"COB_CFLAGS : -I{inc_dir} -O2\n",
    )
    assert check_cobol_coverage.find_cobc_inc_dir(fallback_dirs=()) == str(inc_dir)

    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: "COB_VERSION : 3.2.0\n",
    )
    assert check_cobol_coverage.find_cobc_inc_dir(fallback_dirs=(str(inc_dir),)) == str(
        inc_dir
    )

    def raise_subproc(*_a: Any, **_kw: Any) -> str:
        """Raise OSError on subprocess probe.

        Args:
            *_a: Positional args.
            **_kw: Keyword args.

        Returns:
            Never returns.
        """
        raise OSError("missing binary")

    monkeypatch.setattr(subprocess, "check_output", raise_subproc)
    assert check_cobol_coverage.find_cobc_inc_dir(fallback_dirs=(str(inc_dir),)) == str(
        inc_dir
    )
    assert (
        check_cobol_coverage.find_cobc_inc_dir(
            fallback_dirs=(str(tmp_path / "no_inc"),)
        )
        is None
    )

    # is_clang_compiler & get_gcov_cmd across darwin, linux+clang, linux+gcc
    assert check_cobol_coverage.is_clang_compiler("cc") is False
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: "Apple clang version 16.0.0\n",
    )
    assert check_cobol_coverage.is_clang_compiler("clang") is True

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda _c: "/usr/bin/xcrun")
    assert check_cobol_coverage.get_gcov_cmd("clang") == [
        "xcrun",
        "llvm-cov",
        "gcov",
        "-b",
        "-c",
    ]

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        shutil, "which", lambda c: "/usr/bin/llvm-cov" if c == "llvm-cov" else None
    )
    assert check_cobol_coverage.get_gcov_cmd("clang") == [
        "llvm-cov",
        "gcov",
        "-b",
        "-c",
    ]
    monkeypatch.setattr(shutil, "which", lambda _c: None)
    assert check_cobol_coverage.get_gcov_cmd("gcc") == ["gcov", "-b", "-c"]

    # parse_cobol_gcov covering Entry, last, IF, MOVE, #####:, 12*:, l_N:;, branch taken/never
    gcov_sample = tmp_path / "sample.c.gcov"
    gcov_sample.write_text(
        "not-a-gcov-line\n"
        "branch  0 taken 99\n"
        "branch  1 never executed\n"
        "        -:    1:/* Line: 10 : Entry CORM_HIT : lib.cbl */\n"
        "        5:    2:  module->cob_procedure_parameters = NULL;\n"
        "        -:    3:/* Line: 12 : IF : lib.cbl */\n"
        "branch  0 taken 1\n"
        "branch  1 never executed\n"
        "       5*:    4:  if ((int)cob_cmp_llint (f_1, 0LL) == 0)\n"
        "branch  0 taken 3\n"
        "branch  1 taken 2\n"
        "branch  2 taken 1\n"
        "        5:    5:  {\n"
        "        3:    6:    nop ();\n"
        "        -:    7:/* Line: 15 : MOVE : lib.cbl */\n"
        "    #####:    8:  l_4:;\n"
        "        8:    9:  memcpy (b_1, b_2, 4);\n"
        "        -:   10:/* Line: 20 : last : lib.cbl */\n"
        "        -:   11:/* Line: 30 : Entry CORM_MISSED : lib.cbl */\n"
        "    #####:   12:  module->cob_procedure_parameters = NULL;\n"
        "        -:   13:/* Line: 32 : IF : lib.cbl */\n"
        "    #####:   14:  if (cond_x)\n"
        "branch  0 never executed\n"
        "branch  1 taken 0\n"
        "        -:   15:/* Line: 35 : GOBACK : lib.cbl */\n"
        "    #####:   16:  goto exit_program;\n",
        encoding="utf-8",
    )
    rep = check_cobol_coverage.parse_cobol_gcov(gcov_sample, "cobol/free/lib.cbl")
    assert rep["fn_hit"] == 1 and rep["fn_total"] == 2
    assert rep["line_hit"] == 2 and rep["line_total"] == 4
    assert rep["br_hit"] == 2 and rep["br_total"] == 4
    assert rep["missed_fn"] == ["CORM_MISSED"]
    assert (35, "GOBACK") in rep["missed_lines"]
    assert (32, 0) in rep["missed_br"] and (32, 1) in rep["missed_br"]


def test_check_cobol_coverage_measure_and_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise measure_cobol_lib (Linux/Darwin + missing gcov) and main CLI arcs.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture.
    """
    # Missing FFI library -> MISSING_FFI_LIBRARY
    assert check_cobol_coverage.main(["--root", str(tmp_path)]) == int(
        CormPyError.MISSING_FFI_LIBRARY
    )

    bdir = tmp_path / "build"
    bdir.mkdir()
    ffi_lib = bdir / "libcobol_orm_ffi.dylib"
    ffi_lib.write_text("", encoding="utf-8")

    # Missing era directories -> MISSING_COBOL_ERA
    assert check_cobol_coverage.main(["--root", str(tmp_path)]) == int(
        CormPyError.MISSING_COBOL_ERA
    )

    for era in (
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
    ):
        edir = tmp_path / "cobol" / "era" / era
        edir.mkdir(parents=True)
        (edir / "era.cbl").write_text("", encoding="utf-8")

    for mode in ("free", "fixed"):
        (tmp_path / "cobol" / mode).mkdir(parents=True)
        (tmp_path / "cobol" / mode / "cobol_orm_lib.cbl").write_text(
            "", encoding="utf-8"
        )
        (tmp_path / "tests" / "cobol").mkdir(parents=True, exist_ok=True)
        (tmp_path / "tests" / "cobol" / f"test_e2e_{mode}.cbl").write_text(
            "", encoding="utf-8"
        )
        (tmp_path / "copybooks" / mode).mkdir(parents=True)

    # Test measure_cobol_lib directly on both linux and darwin mocked subprocess.run
    write_gcov = {"enabled": True, "full_hit": True}

    def fake_run(cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Simulate cobc, cc, runner, and gcov invocations inside measure_cobol_lib.

        Args:
            cmd: Command vector.
            **kwargs: Subprocess keyword arguments.

        Returns:
            Dummy zero-exit CompletedProcess.
        """
        cwd = Path(kwargs.get("cwd", tmp_path))
        if any("gcov" in str(part) for part in cmd) and write_gcov["enabled"]:
            c_target = Path(cmd[-1])
            gcov_out = cwd / f"{c_target.name}.gcov"
            if write_gcov["full_hit"]:
                gcov_out.write_text(
                    "        -:    1:/* Line: 10 : Entry CORM_OK : lib.cbl */\n"
                    "        2:    2:  init ();\n"
                    "        -:    3:/* Line: 12 : IF : lib.cbl */\n"
                    "        2:    4:  if (x)\n"
                    "branch  0 taken 1\n"
                    "branch  1 taken 1\n",
                    encoding="utf-8",
                )
            else:
                gcov_out.write_text(
                    "        -:    1:/* Line: 10 : Entry CORM_MISS : lib.cbl */\n"
                    "    #####:    2:  init ();\n"
                    "        -:    3:/* Line: 12 : IF : lib.cbl */\n"
                    "    #####:    4:  if (x)\n"
                    "branch  0 never executed\n"
                    "branch  1 never executed\n",
                    encoding="utf-8",
                )
        return subprocess.CompletedProcess(list(cmd), 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(check_cobol_coverage, "find_cobc_inc_dir", lambda: "/tmp/inc")

    monkeypatch.setattr(sys, "platform", "linux")
    assert check_cobol_coverage.main(["--root", str(tmp_path)]) == int(CormPyError.OK)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(check_cobol_coverage, "find_cobc_inc_dir", lambda: None)
    write_gcov["full_hit"] = False
    assert check_cobol_coverage.main(["--root", str(tmp_path)]) == int(
        CormPyError.COVERAGE_BELOW_100
    )

    write_gcov["enabled"] = False
    assert check_cobol_coverage.main(["--root", str(tmp_path)]) == int(
        CormPyError.MISSING_COVERAGE_ARTIFACTS
    )


def test_generate_undercovered_and_update_shields_all_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise Doxygen XML audit, gcovr summary, UNDERCOVERED.md, and README shields.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture.
    """
    # Compiler & gcov executable helpers across darwin, linux+clang, linux+gcc
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: "clang version 18\n",
    )
    assert generate_undercovered.is_clang_compiler("clang") is True

    def raise_err(*_a: Any, **_kw: Any) -> str:
        """Raise OSError on compiler version check.

        Args:
            *_a: Positional args.
            **_kw: Keyword args.

        Returns:
            Never returns.
        """
        raise OSError("no cc")

    monkeypatch.setattr(subprocess, "check_output", raise_err)
    assert generate_undercovered.is_clang_compiler("cc") is False

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda _c: "/usr/bin/xcrun")
    assert generate_undercovered.get_gcov_executable() == "xcrun llvm-cov gcov"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        generate_undercovered, "is_clang_compiler", lambda _cc="cc": True
    )
    monkeypatch.setattr(shutil, "which", lambda _c: "/usr/bin/llvm-cov")
    assert generate_undercovered.get_gcov_executable() == "llvm-cov gcov"

    monkeypatch.setattr(
        generate_undercovered, "is_clang_compiler", lambda _cc="cc": False
    )
    assert generate_undercovered.get_gcov_executable() == "gcov"

    # check_c_docs: signal retry (<0 then 0), non-zero failure, malformed XML, dir compound,
    # documented vs undocumented compound & member!
    xml_dir = tmp_path / "build" / "doxygen" / "xml"
    xml_dir.mkdir(parents=True)
    (xml_dir / "index.xml").write_text("<doxygenindex/>", encoding="utf-8")
    (xml_dir / "broken.xml").write_text("<not-closed", encoding="utf-8")
    (xml_dir / "dir_src.xml").write_text(
        '<doxygen><compounddef kind="dir"><compoundname>src</compoundname></compounddef></doxygen>',
        encoding="utf-8",
    )
    (xml_dir / "gaps.xml").write_text(
        "<doxygen>"
        '<compounddef kind="struct">'
        "<compoundname>undoc_s</compoundname>"
        "<sectiondef><memberdef><name>undoc_m</name></memberdef>"
        "<memberdef><name>doc_m</name><briefdescription>ok</briefdescription></memberdef>"
        "</sectiondef>"
        "</compounddef>"
        '<compounddef kind="file">'
        "<compoundname>doc_f.h</compoundname>"
        "<detaileddescription>detailed ok</detaileddescription>"
        "</compounddef>"
        "</doxygen>",
        encoding="utf-8",
    )

    dox_codes = [-11, 0]

    def fake_dox_run(
        cmd: Sequence[str], **_kw: Any
    ) -> subprocess.CompletedProcess[str]:
        """Simulate transient APFS signal (-11) followed by exit 0.

        Args:
            cmd: Command vector.
            **_kw: Subprocess keyword args.

        Returns:
            CompletedProcess with queued return code.
        """
        rc = dox_codes.pop(0)
        return subprocess.CompletedProcess(list(cmd), rc, "out", "err")

    monkeypatch.setattr(subprocess, "run", fake_dox_run)
    ok, gaps = generate_undercovered.check_c_docs(tmp_path)
    assert ok is False
    assert "Undocumented C compound: undoc_s" in gaps
    assert "Undocumented C member: undoc_s::undoc_m" in gaps

    dox_codes[:] = [2]
    ok_fail, gaps_fail = generate_undercovered.check_c_docs(tmp_path)
    assert ok_fail is False and len(gaps_fail) == 1

    # Clean XML -> check_c_docs True
    (xml_dir / "gaps.xml").unlink()
    dox_codes[:] = [0]
    ok_clean, gaps_clean = generate_undercovered.check_c_docs(tmp_path)
    assert ok_clean is True and gaps_clean == []

    # check_cobol_docs failure & success
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 1, "", "cob gap\n"),
    )
    assert generate_undercovered.check_cobol_docs(tmp_path) == (False, ["cob gap"])
    assert generate_undercovered.main(["--doc", "--root", str(tmp_path)]) == int(
        CormPyError.DOC_COVERAGE_FAILED
    )

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "OK\n", ""),
    )
    assert generate_undercovered.check_cobol_docs(tmp_path) == (True, [])
    assert generate_undercovered.main(["--doc", "--root", str(tmp_path)]) == int(
        CormPyError.OK
    )

    # collect_c_coverage & collect_cobol_coverage (success, non-zero exit, unparseable output)
    c_summary_payload: dict[str, Any] = {
        "line_covered": 2330,
        "line_total": 2330,
        "line_percent": 100.0,
        "branch_covered": 1039,
        "branch_total": 1039,
        "branch_percent": 100.0,
        "function_covered": 150,
        "function_total": 150,
        "function_percent": 100.0,
    }
    cob_rc = [0]
    cob_out = [
        "OK: 100.0% COBOL coverage — functions 42/42, lines 114/114, "
        "branches 12/12, and 10/10 COBOL standards (COBOL-60..COBOL-2023).\n"
    ]

    def fake_cov_subproc(
        cmd: Sequence[str], **_kw: Any
    ) -> subprocess.CompletedProcess[str]:
        """Simulate gcovr --json-summary and check_cobol_coverage.py runs.

        Args:
            cmd: Command vector.
            **_kw: Subprocess keyword args.

        Returns:
            Mocked CompletedProcess.
        """
        if cmd[0] == "gcovr":
            j_idx = list(cmd).index("--json-summary") + 1
            Path(cmd[j_idx]).write_text(json.dumps(c_summary_payload), encoding="utf-8")
            return subprocess.CompletedProcess(list(cmd), 0, "", "")
        return subprocess.CompletedProcess(list(cmd), cob_rc[0], cob_out[0], "")

    monkeypatch.setattr(subprocess, "run", fake_cov_subproc)
    assert generate_undercovered.main(["--root", str(tmp_path)]) == int(CormPyError.OK)
    assert (tmp_path / "UNDERCOVERED.md").is_file()

    # C89 coverage < 100%
    c_summary_payload["branch_covered"] = 1038
    assert generate_undercovered.main(["--root", str(tmp_path)]) == int(
        CormPyError.COVERAGE_BELOW_100
    )
    c_summary_payload["branch_covered"] = 1039

    # COBOL coverage unparseable output -> INVALID_COVERAGE_DATA
    cob_out[0] = "unexpected output without counts\n"
    assert generate_undercovered.main(["--root", str(tmp_path)]) == int(
        CormPyError.INVALID_COVERAGE_DATA
    )

    # COBOL coverage non-zero exit -> COVERAGE_BELOW_100
    cob_rc[0] = 1
    assert generate_undercovered.main(["--root", str(tmp_path)]) == int(
        CormPyError.COVERAGE_BELOW_100
    )

    # update_shields.py: doc gap, coverage exception, stale check, update write, clean check
    readme = tmp_path / "README.md"
    readme.write_text(
        "[![Doc Coverage](https://img.shields.io/badge/doc%20coverage-0%25-brightgreen)](#quality-gates--verification)\n"
        "[![Line Coverage](https://img.shields.io/badge/line%20coverage-0%25-brightgreen)](#quality-gates--verification)\n"
        "[![Branch Coverage](https://img.shields.io/badge/branch%20coverage-0%25-brightgreen)](#quality-gates--verification)\n"
        "[![Function Coverage](https://img.shields.io/badge/function%20coverage-0%25-brightgreen)](#quality-gates--verification)\n"
        "**100.0% test coverage** (function `1/1`, line `1/1`, branch `1/1`)\n"
        "**100.0% real execution coverage** (functions `1/1`, lines `1/1`, branches `1/1`)\n"
        "| C89 Coverage (100%) | cmd | 100.0% fn (`1/1`), 100.0% line (`1/1`), 100.0% branch (`1/1`) |\n"
        "| COBOL Coverage (100%) | cmd | 100.0% fn (`1/1`), 100.0% line (`1/1`), 100.0% branch (`1/1`), 10/10 eras |\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(update_shields, "check_c_docs", lambda _r: (False, ["c gap"]))
    monkeypatch.setattr(update_shields, "check_cobol_docs", lambda _r: (True, []))
    assert update_shields.main(["--root", str(tmp_path)]) == int(
        CormPyError.DOC_COVERAGE_FAILED
    )

    monkeypatch.setattr(update_shields, "check_c_docs", lambda _r: (True, []))

    def raise_corm_exc(_r: Path, _d: Path) -> Any:
        """Raise CormPyException to exercise update_shields error handling.

        Args:
            _r: Root path.
            _d: Build dir path.

        Returns:
            Never returns.
        """
        raise CormPyException(CormPyError.COVERAGE_BELOW_100, "cov failed")

    monkeypatch.setattr(update_shields, "collect_c_coverage", raise_corm_exc)
    assert update_shields.main(["--root", str(tmp_path)]) == int(
        CormPyError.COVERAGE_BELOW_100
    )

    cob_rc[0] = 0
    cob_out[0] = (
        "OK: 100.0% COBOL coverage — functions 42/42, lines 114/114, "
        "branches 12/12, and 10/10 COBOL standards (COBOL-60..COBOL-2023).\n"
    )
    monkeypatch.setattr(
        update_shields, "collect_c_coverage", generate_undercovered.collect_c_coverage
    )
    monkeypatch.setattr(
        update_shields,
        "collect_cobol_coverage",
        generate_undercovered.collect_cobol_coverage,
    )

    # Stale README under --check -> SHIELD_DRIFT
    assert update_shields.main(["--root", str(tmp_path), "--check"]) == int(
        CormPyError.SHIELD_DRIFT
    )
    # Update README in place -> OK
    assert update_shields.main(["--root", str(tmp_path)]) == int(CormPyError.OK)
    # Re-check updated README -> OK
    assert update_shields.main(["--root", str(tmp_path), "--check"]) == int(
        CormPyError.OK
    )
