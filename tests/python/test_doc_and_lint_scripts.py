#!/usr/bin/env python3
"""
@file test_doc_and_lint_scripts.py
@module cobol_orm_py_tests
@brief Unit tests achieving 100% function, line, and branch coverage across
check_py_docs.py, check_cobol_docs.py, check_enum_returns_clang.py, and
check_no_discard_void_clang.py.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import clang.cindex
import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import check_cobol_docs
import check_enum_returns_clang
import check_no_discard_void_clang
import check_py_docs
from corm_py_error import CormPyError


def _parse_func(code: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    """Parse ``code`` into an ``ast.FunctionDef`` or ``ast.AsyncFunctionDef`` node.

    Args:
        code: Python function source snippet.

    Returns:
        First parsed function definition AST node.
    """
    tree = ast.parse(code)
    node = tree.body[0]
    assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    return node


def test_check_py_docs_helpers_and_audit(tmp_path: Path) -> None:
    """Exercise extract_documented_args, function_needs_returns_doc, formal_arg_names, and CLI.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    doc = (
        "Summary line.\n\n"
        "Args:\n"
        "    alpha: First arg.\n"
        "        Continuation description line.\n"
        "    *var_a: Vararg.\n"
        "    **kw_a: Kwarg.\n\n"
        "Returns:\n"
        "    Integer result.\n"
    )
    assert check_py_docs.extract_documented_args(doc) == {"alpha", "var_a", "kw_a"}

    assert (
        check_py_docs.function_needs_returns_doc(
            _parse_func("def f() -> None:\n    pass\n")
        )
        is False
    )
    assert (
        check_py_docs.function_needs_returns_doc(
            _parse_func("def f() -> int:\n    return 1\n")
        )
        is True
    )
    # Name("None") annotation under non-Constant AST (simulated via ast.Name)
    fn_name_none = _parse_func("def f():\n    pass\n")
    fn_name_none.returns = ast.Name(id="None", ctx=ast.Load())
    assert check_py_docs.function_needs_returns_doc(fn_name_none) is False

    assert (
        check_py_docs.function_needs_returns_doc(
            _parse_func("def f():\n    return 42\n")
        )
        is True
    )
    assert (
        check_py_docs.function_needs_returns_doc(_parse_func("def f():\n    return\n"))
        is False
    )
    assert (
        check_py_docs.function_needs_returns_doc(
            _parse_func("def f():\n    return None\n")
        )
        is False
    )

    fn_complex = _parse_func(
        "def m(self, p_only, /, norm, *va, kwo=1, **kwa):\n    pass\n"
    )
    assert check_py_docs.formal_arg_names(fn_complex) == [
        "p_only",
        "norm",
        "kwo",
        "va",
        "kwa",
    ]

    # Empty repo -> fails
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert check_py_docs.audit_python_files(empty_repo) == int(
        CormPyError.DOC_COVERAGE_FAILED
    )

    # Repo with undocumented module, class, function, return, and arg
    bad_repo = tmp_path / "bad_repo"
    (bad_repo / "scripts").mkdir(parents=True)
    (bad_repo / "scripts" / "bad.py").write_text(
        '"""Missing file/module tags."""\n'
        "class UndocClass:\n"
        "    pass\n"
        "def bad_fn(x: int) -> int:\n"
        '    """Missing Args and Returns."""\n'
        "    return x\n",
        encoding="utf-8",
    )
    assert check_py_docs.main(["--root", str(bad_repo)]) == int(
        CormPyError.DOC_COVERAGE_FAILED
    )

    # Repo with 100% documented module, class, function, return, and arg
    good_repo = tmp_path / "good_repo"
    (good_repo / "scripts").mkdir(parents=True)
    (good_repo / "scripts" / "good.py").write_text(
        '"""\n@file good.py\n@module good_mod\n@brief Clean module.\n"""\n'
        "class GoodClass:\n"
        '    """Documented class."""\n'
        "    def run(self, val: int) -> int:\n"
        '        """Run helper.\n\n'
        "        Args:\n"
        "            val: Input integer.\n\n"
        "        Returns:\n"
        "            Incremented integer.\n"
        '        """\n'
        "        return val + 1\n",
        encoding="utf-8",
    )
    assert check_py_docs.main(["--root", str(good_repo)]) == int(CormPyError.OK)


def test_check_cobol_docs_all_branches(tmp_path: Path) -> None:
    """Exercise fixed/free comments, multi-line USING, FILLER, level-01/05/88, and gaps.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    assert check_cobol_docs.extract_comment_text("000100* Fixed numbered comment") == (
        "Fixed numbered comment"
    )
    assert check_cobol_docs.extract_comment_text("      * Fixed blank-seq comment") == (
        "Fixed blank-seq comment"
    )
    assert check_cobol_docs.extract_comment_text("   *> Free comment") == "Free comment"
    assert check_cobol_docs.extract_comment_text("       MOVE 1 TO X.") is None

    # Undocumented COBOL file hitting every gap diagnostic branch
    bad_cbl = tmp_path / "bad.cbl"
    bad_cbl.write_text(
        ">>SOURCE FORMAT IS FREE\n"
        "       IDENTIFICATION DIVISION.\n"
        "       PROGRAM-ID. BAD-PROG.\n"
        "       ENVIRONMENT DIVISION.\n"
        "       DATA DIVISION.\n"
        "       WORKING-STORAGE SECTION.\n"
        "       01 FILLER PIC X.\n"
        "       01 WS-UNDOC-01.\n"
        "           05 WS-UNDOC-05 PIC X.\n"
        "               88 WS-UNDOC-88 VALUE 'Y'.\n"
        "       LINKAGE SECTION.\n"
        "       01 LS-P1 PIC X.\n"
        "       PROCEDURE DIVISION USING\n"
        "           BY REFERENCE LS-P1\n"
        "       .\n"
        "           MOVE 'Y' TO LS-P1.\n"
        "           GOBACK.\n",
        encoding="utf-8",
    )
    assert check_cobol_docs.main([str(bad_cbl)]) == int(CormPyError.DOC_COVERAGE_FAILED)

    # Fully documented directory with fixed multi-line PROCEDURE DIVISION USING
    good_dir = tmp_path / "good_cob"
    good_dir.mkdir()
    good_cbl = good_dir / "good.cbl"
    good_cbl.write_text(
        "      * @file good.cbl\n"
        "      * @module good_cob\n"
        "      * @brief Fully documented fixed-80 subprogram.\n"
        "      * @program GOOD-PROG\n"
        "      * @param[in,out] LS-P1 First linkage parameter.\n"
        "       IDENTIFICATION DIVISION.\n"
        "       PROGRAM-ID. GOOD-PROG.\n"
        "       DATA DIVISION.\n"
        "       WORKING-STORAGE SECTION.\n"
        "      * @class WS-REC Primary working record.\n"
        "       01 WS-REC.\n"
        "           05 FILLER PIC X.\n"
        "      * @field WS-FLAG Status flag.\n"
        "           05 WS-FLAG PIC X.\n"
        "      * @cond WS-YES True predicate.\n"
        "               88 WS-YES VALUE 'Y'.\n"
        "       LINKAGE SECTION.\n"
        "      * @field LS-P1 Linkage item.\n"
        "       01 LS-P1 PIC X.\n"
        "       PROCEDURE DIVISION USING\n"
        "           LS-P1.\n"
        "           GOBACK.\n",
        encoding="utf-8",
    )
    # Also verify a program with PROCEDURE DIVISION without USING
    no_using = good_dir / "no_using.cbl"
    no_using.write_text(
        "      * @file no_using.cbl\n"
        "      * @module good_cob\n"
        "      * @brief Program without USING parameters.\n"
        "      * @program NO-USING\n"
        "       IDENTIFICATION DIVISION.\n"
        "       PROGRAM-ID. NO-USING.\n"
        "       PROCEDURE DIVISION.\n"
        "           GOBACK.\n",
        encoding="utf-8",
    )
    # Non-existent path is ignored cleanly when passed alongside a directory
    assert check_cobol_docs.main([str(good_dir), str(tmp_path / "nonexistent")]) == int(
        CormPyError.OK
    )


def test_clang_enum_returns_and_no_discard_all_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise libclang configuration, exclusions, compile_commands.json, and AST checks.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture.
    """
    # 1. configure_libclang branches (dir, file, patterns_override with cpp skip, bad candidate, success)
    fake_dir = tmp_path / "libclang_dir"
    fake_dir.mkdir()
    fake_cpp = tmp_path / "libclang-cpp.so"
    fake_cpp.write_text("", encoding="utf-8")
    fake_bad = tmp_path / "libclang_bad.so"
    fake_bad.write_text("", encoding="utf-8")
    fake_good = tmp_path / "libclang_good.so"
    fake_good.write_text("", encoding="utf-8")

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        clang.cindex.Config,
        "set_library_path",
        lambda p: calls.append(("path", str(p))),
    )
    monkeypatch.setattr(
        clang.cindex.Config,
        "set_library_file",
        lambda p: calls.append(("file", str(p))),
    )
    check_enum_returns_clang.configure_libclang(explicit_path=str(fake_dir))
    check_enum_returns_clang.configure_libclang(explicit_path=str(fake_good))
    assert ("path", str(fake_dir)) in calls
    assert ("file", str(fake_good)) in calls

    attempts = {"n": 0}

    def flaky_lib(_self: Any) -> Any:
        """Fail on first candidate probe, succeed on second.

        Args:
            _self: Config instance.

        Returns:
            Dummy library sentinel on second call.
        """
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("bad candidate")
        return object()

    orig_loaded = clang.cindex.Config.loaded
    monkeypatch.setattr(clang.cindex, "register_functions", lambda *_a: None)
    monkeypatch.setattr(clang.cindex.Config, "get_cindex_library", flaky_lib)
    check_enum_returns_clang.configure_libclang()
    attempts["n"] = 0
    check_enum_returns_clang.configure_libclang(
        patterns_override=[
            str(fake_cpp),
            str(fake_dir),
            str(fake_bad),
            str(fake_good),
        ]
    )
    check_enum_returns_clang.configure_libclang(patterns_override=[])
    monkeypatch.undo()
    clang.cindex.Config.loaded = orig_loaded

    # 2. should_exclude & gather_files branches
    assert check_enum_returns_clang.should_exclude("build/foo.c", [], True) is True
    assert (
        check_enum_returns_clang.should_exclude("src/skip_me.c", ["skip_*.c"], True)
        is True
    )
    assert check_enum_returns_clang.should_exclude("src/test_unit.c", [], True) is True
    assert check_enum_returns_clang.should_exclude("tests/helper.c", [], True) is True
    assert check_enum_returns_clang.should_exclude("tests/helper.c", [], False) is False

    src_dir = tmp_path / "cproj"
    inc_sub = src_dir / "include"
    src_sub = src_dir / "src"
    inc_sub.mkdir(parents=True)
    src_sub.mkdir(parents=True)

    good_h = inc_sub / "api.h"
    good_h.write_text(
        "typedef enum my_err { MY_OK = 0 } my_err_t;\n"
        "my_err_t api_call(int x);\n"
        "int cdd_cobol_str_to_pic_x(const char *s, char *b, unsigned int n);\n",
        encoding="utf-8",
    )
    good_c = src_sub / "cobol_orm_db.c"
    good_c.write_text(
        '#include "api.h"\n'
        "my_err_t api_call(int x) { return x ? MY_OK : MY_OK; }\n"
        "int main(void) { my_err_t r = api_call(1); return (int)r; }\n",
        encoding="utf-8",
    )
    bad_c = src_sub / "bad.c"
    bad_c.write_text(
        '#include "api.h"\n'
        "int bad_return(void) {\n"
        "  int plain_v = 0;\n"
        "  (void)plain_v;\n"
        "  (void)api_call(0);\n"
        "  (int)1;\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    gathered = check_enum_returns_clang.gather_files(
        [str(good_h), str(src_sub), str(tmp_path / "missing_dir")],
        ["bad.c"],
        True,
    )
    assert str(good_c) in gathered and str(bad_c) not in gathered

    # 3. build_parse_args with compile_commands.json (both .c and .h fallback to src/cobol_orm_db.c)
    # and Darwin vs Linux sys.platform branches
    bdir = src_dir / "bdir"
    bdir.mkdir()
    comp_db_entries = [
        {
            "directory": str(src_dir),
            "command": (
                f"cc -std=c90 -DFOO=1 -I {inc_sub} -isystem {inc_sub} "
                f"-c {good_c} -o {bdir / 'good.o'}"
            ),
            "file": str(good_c),
        }
    ]
    (bdir / "compile_commands.json").write_text(
        json.dumps(comp_db_entries), encoding="utf-8"
    )

    monkeypatch.chdir(src_dir)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: str(inc_sub) + "\n",
    )
    assert check_enum_returns_clang.main(
        [str(good_h), str(good_c), "-p", str(bdir)]
    ) == int(CormPyError.OK)

    # Exercise discover_clang_system_args when resource-dir/include exists and when flags already exist
    fake_res = tmp_path / "clang_res"
    (fake_res / "include").mkdir(parents=True)
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *_a, **_kw: str(fake_res) + "\n",
    )
    sys_args = check_enum_returns_clang.discover_clang_system_args()
    assert "-isysroot" in sys_args
    assert "-idirafter" in sys_args
    assert (
        check_enum_returns_clang.discover_clang_system_args(
            ["-isysroot", "/sdk", "-idirafter", "/inc"]
        )
        == []
    )

    # Also test xcrun failure branch on darwin + linux branch
    def raise_os_err(*_a: Any, **_kw: Any) -> str:
        """Raise OSError to exercise xcrun exception handling.

        Args:
            *_a: Positional args.
            **_kw: Keyword args.

        Returns:
            Never returns.
        """
        raise OSError("no xcrun")

    class EmptyCompDb:
        """Stub compilation database returning empty command lists."""

        def getCompileCommands(self, _path: str) -> list[Any]:
            """Return no compile commands for any path.

            Args:
                _path: Queried file path.

            Returns:
                Empty list.
            """
            return []

    monkeypatch.setattr(subprocess, "check_output", lambda *_a, **_kw: "\n")
    empty_db = EmptyCompDb()
    _ = check_enum_returns_clang.build_parse_args(str(good_h), ["-x", "c"], empty_db)
    monkeypatch.setattr(subprocess, "check_output", raise_os_err)
    c_args = check_enum_returns_clang.build_parse_args(
        "src/unlisted.c", ["-std=c90"], empty_db
    )
    assert "-std=c90" in c_args
    h_no_probe = tmp_path / "orphan.h"
    h_no_probe.write_text("typedef enum e { E0 = 0 } e_t;\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    _ = check_enum_returns_clang.build_parse_args(
        str(h_no_probe), ["-x", "c"], empty_db
    )

    monkeypatch.chdir(src_dir)
    monkeypatch.setattr(sys, "platform", "linux")
    assert check_enum_returns_clang.main([str(good_c)]) == int(CormPyError.OK)
    assert check_no_discard_void_clang.main([str(good_c), "-p", str(bdir)]) == int(
        CormPyError.OK
    )

    # Failure branches: non-enum return, forbidden (void) cast, and invalid build-dir
    assert check_enum_returns_clang.main([str(bad_c)]) == int(
        CormPyError.AST_LINT_FAILED
    )
    assert check_no_discard_void_clang.main([str(bad_c)]) == int(
        CormPyError.AST_LINT_FAILED
    )
    missing_bdir = str(tmp_path / "no_comp_db")
    assert check_enum_returns_clang.main([str(good_c), "-p", missing_bdir]) == int(
        CormPyError.COMPILATION_DB_ERROR
    )
    assert check_no_discard_void_clang.main([str(good_c), "-p", missing_bdir]) == int(
        CormPyError.COMPILATION_DB_ERROR
    )
