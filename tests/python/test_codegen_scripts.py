#!/usr/bin/env python3
"""
@file test_codegen_scripts.py
@module cobol_orm_py_tests
@brief Unit tests achieving 100% function, line, and branch coverage across
corm_py_error.py, doc_cobol_shim.py, free_to_fixed80.py, and header_to_cdd_ir.py.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from clang.cindex import Config

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import doc_cobol_shim
import free_to_fixed80
import header_to_cdd_ir
from corm_py_error import CormPyError, CormPyException


def test_corm_py_error_enum_and_exception() -> None:
    """Verify CormPyError values and CormPyException fields."""
    err = CormPyException(CormPyError.SHIELD_DRIFT, "badge mismatch")
    assert err.code == CormPyError.SHIELD_DRIFT
    assert err.detail == "badge mismatch"
    assert str(err) == "badge mismatch"
    assert int(CormPyError.OK) == 0


def test_doc_cobol_shim_load_format_and_prev(tmp_path: Path) -> None:
    """Exercise load_ir_docs, format_doxygen_brief, and prev_is_doc branches.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    ir_data: dict[str, Any] = {
        "nodes": [
            {"name": "", "doc_comment": "ignored"},
            {"doc_comment": "also ignored"},
            {
                "name": "documented_struct",
                "doc_comment": "  Struct doc  ",
                "fields": [
                    {"name": "f1", "doc_comment": "  Field 1 doc "},
                    {"name": "f2", "doc_comment": ""},
                    {"name": "", "doc_comment": "no name"},
                ],
            },
            {
                "name": "undoc_struct",
                "doc_comment": "",
                "fields": [],
            },
        ]
    }
    ir_file = tmp_path / "ir.json"
    ir_file.write_text(json.dumps(ir_data), encoding="utf-8")
    sdocs, fdocs = doc_cobol_shim.load_ir_docs(ir_file)
    assert sdocs == {"documented_struct": "Struct doc"}
    assert fdocs == {"documented_struct": {"f1": "Field 1 doc"}}

    assert (
        doc_cobol_shim.format_doxygen_brief("@brief Already brief\nline2", "  ")
        == "  /** @brief Already brief line2 */\n"
    )
    assert (
        doc_cobol_shim.format_doxygen_brief("Needs brief", "")
        == "/** @brief Needs brief */\n"
    )

    assert doc_cobol_shim.prev_is_doc([]) is False
    assert doc_cobol_shim.prev_is_doc(["\n", "   \n"]) is False
    assert doc_cobol_shim.prev_is_doc(["int x;\n", "\n"]) is False
    assert doc_cobol_shim.prev_is_doc(["/** @brief doc */\n", "\n"]) is True


def test_doc_cobol_shim_annotate_and_main(tmp_path: Path) -> None:
    """Exercise every annotation branch and already-documented skip branch.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    raw_hdr = (
        "/**\n"
        " * @file test_shim.h\n"
        " * @defgroup grp_test Test Shim Group\n"
        " */\n"
        "#ifndef CDD_COBOL_SHIM_TEST_H\n"
        "#define CDD_COBOL_SHIM_TEST_H\n"
        "/** @brief Pre-documented guard. */\n"
        "#define CDD_COBOL_SHIM_ALREADY_H\n"
        "typedef __int64 cdd_cob_i64;\n"
        "/** @brief Pre-documented i64. */\n"
        "typedef long long cdd_cob_i64;\n"
        "typedef unsigned __int64 cdd_cob_u64;\n"
        "/** @brief Pre-documented u64. */\n"
        "typedef unsigned long cdd_cob_u64;\n"
        "int cdd_cobol_str_to_pic_x(const char *c_str, char *cob_buf, unsigned int cob_len);\n"
        "/** @brief Pre-documented helper. */\n"
        "int cdd_cobol_str_to_pic_x(const char *c_str, char *cob_buf, unsigned int cob_len);\n"
        "struct documented_struct {\n"
        "  int f1;\n"
        "  int f_inline; /**< Inline doc. */\n"
        "  /** @brief Pre-doc field. */\n"
        "  int f_predoc;\n"
        "  char arr[8];\n"
        "  /* comment inside struct */\n"
        "};\n"
        "/** @brief Pre-documented union. */\n"
        "union pre_union {\n"
        "  int u1;\n"
        "};\n"
        "#endif\n"
    )
    ir_path = tmp_path / "shim_ir.json"
    ir_path.write_text(
        json.dumps(
            {
                "nodes": [
                    {
                        "name": "documented_struct",
                        "doc_comment": "Custom struct doc.",
                        "fields": [{"name": "f1", "doc_comment": "Custom f1 doc."}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    hdr_path = tmp_path / "test_cobol_shim.h"
    hdr_path.write_text(raw_hdr, encoding="utf-8")

    rc = doc_cobol_shim.main(["--ir", str(ir_path), "--header", str(hdr_path)])
    assert rc == int(CormPyError.OK)
    result = hdr_path.read_text(encoding="utf-8")
    assert "@brief Test Shim Group." in result
    assert "Header guard for generated shim (CDD_COBOL_SHIM_TEST_H)" in result
    assert "Portable 64-bit signed integer type" in result
    assert "Portable 64-bit unsigned integer type" in result
    assert "Custom struct doc." in result
    assert "Custom f1 doc." in result
    assert "ABI field `arr` of `documented_struct`." in result


def test_free_to_fixed80_wrapping_conversion_and_cli(tmp_path: Path) -> None:
    """Exercise comment/code wrapping, conversion, verification, and CLI branches.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    assert free_to_fixed80.wrap_comment("   ") == ["      *"]
    long_comment = " ".join(["word1234"] * 12)
    wrapped_c = free_to_fixed80.wrap_comment(long_comment)
    assert len(wrapped_c) >= 2
    assert all(len(ln) <= 72 for ln in wrapped_c)

    long_stmt = (
        'CALL "cobol_orm_very_long_entry_point_name" USING '
        'BY VALUE "quoted literal with *> inside" '
        "BY REFERENCE WS-FIRST-PARAM WS-SECOND-PARAM WS-THIRD-PARAM."
    )
    wrapped_s = free_to_fixed80.wrap_code_line(11, long_stmt)
    assert len(wrapped_s) >= 2
    assert all(len(ln) <= 72 for ln in wrapped_s)

    # Exercise empty leading token continuation edge case (single token > 61 chars)
    giant_tok = "X" * 62
    wrapped_giant = free_to_fixed80.wrap_code_line(15, giant_tok)
    assert len(wrapped_giant) == 1

    # Trailing space after token in wrap_code_line
    trailing_sp = free_to_fixed80.wrap_code_line(11, "MOVE   " + ("A" * 58) + "   ")
    assert len(trailing_sp) >= 1

    # Quoted *> is preserved in convert_lines while trailing *> is split out
    q_conv = free_to_fixed80.convert_lines(
        ['01 WS-MSG PIC X(20) VALUE "A*>B". *> Inline trailing comment\n']
    )
    assert any('"A*>B"' in ln for ln in q_conv)

    free_src = [
        ">>SOURCE FORMAT IS FREE\n",
        "\n",
        "*> Top comment\n",
        "IDENTIFICATION DIVISION.\n",
        "PROGRAM-ID. T-FIXED.\n",
        "DATA DIVISION.\n",
        "WORKING-STORAGE SECTION.\n",
        'COPY "cobol_orm.cpy".\n',
        '01 WS-MSG PIC X(20) VALUE "AB". *> Inline trailing comment\n',
        "   *> Pure inline comment after indent\n",
        "05 WS-SUB PIC 9(4).\n",
        "PROCEDURE DIVISION.\n",
        "    *> Indented comment via non-col-0\n",
        '    DISPLAY "HELLO" *> comment after display\n',
        "    .\n",
        "END PROGRAM T-FIXED.\n",
    ]
    # Also exercise code_part empty when inline comment starts after spaces via non-strip
    converted = free_to_fixed80.convert_lines(free_src)
    assert any("IDENTIFICATION DIVISION." in ln for ln in converted)
    assert all(len(ln) <= 72 for ln in converted)

    # Test inline *> where code_part becomes empty (e.g. tab or non-*> prefix? Note stripped.startswith("*>") catches pure *>,
    # so let's also test single-char line where range(len(stripped)-1) is empty)
    short_conv = free_to_fixed80.convert_lines([".\n"])
    assert short_conv == ["           ."]

    in_file = tmp_path / "in.cbl"
    out_file = tmp_path / "sub" / "out.cbl"
    in_file.write_text("".join(free_src), encoding="utf-8")

    # Missing arguments error branch
    assert free_to_fixed80.main([]) == int(CormPyError.COBOL_COLUMN_OVERFLOW)

    # Successful conversion + verify on file and directory
    assert free_to_fixed80.main(["-i", str(in_file), "-o", str(out_file)]) == int(
        CormPyError.OK
    )
    assert free_to_fixed80.main(["--verify", str(out_file)]) == int(CormPyError.OK)
    (tmp_path / "sub" / "ignore.txt").write_text("not cobol\n", encoding="utf-8")
    assert free_to_fixed80.main(["--verify", str(tmp_path / "sub")]) == int(
        CormPyError.OK
    )

    # Verification failure branches: >72 chars, forbidden *>, invalid col-7 indicator
    bad_fixed = tmp_path / "bad.cbl"
    bad_fixed.write_text(
        "       " + ("A" * 70) + "\n"
        "       *> forbidden free comment\n"
        "      XINVALID INDICATOR\n",
        encoding="utf-8",
    )
    errs = free_to_fixed80.verify_fixed_file(str(bad_fixed))
    assert len(errs) == 3
    assert free_to_fixed80.main(["--verify", str(bad_fixed)]) == int(
        CormPyError.COBOL_COLUMN_OVERFLOW
    )

    # Output verification failure when an unwrappable >72-char single token is converted
    unwrappable_in = tmp_path / "unwrappable.cbl"
    unwrappable_out = tmp_path / "unwrappable_out.cbl"
    unwrappable_in.write_text("01 " + ("Z" * 80) + ".\n", encoding="utf-8")
    assert free_to_fixed80.main(
        ["-i", str(unwrappable_in), "-o", str(unwrappable_out)]
    ) == int(CormPyError.COBOL_COLUMN_OVERFLOW)


def test_header_to_cdd_ir_all_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise configure_libclang, clean_doc, intents, type mapping, and IR extraction.

    Args:
        tmp_path: Pytest temporary directory fixture.
        monkeypatch: Pytest monkeypatch fixture.
    """
    # clean_doc branches
    assert header_to_cdd_ir.clean_doc(None) is None
    assert header_to_cdd_ir.clean_doc("/**   */") is None
    assert header_to_cdd_ir.clean_doc("/**< Inline field doc */") == "Inline field doc"
    assert header_to_cdd_ir.clean_doc("/* Plain C comment */") == "Plain C comment"

    # extract_param_intents branches
    assert header_to_cdd_ir.extract_param_intents(None) == {}
    intents = header_to_cdd_ir.extract_param_intents(
        "@param[in] a\n@param[out] b\n@param[in,out] c"
    )
    assert intents == {
        "a": header_to_cdd_ir.INTENT_IN,
        "b": header_to_cdd_ir.INTENT_OUT,
        "c": header_to_cdd_ir.INTENT_INOUT,
    }

    # configure_libclang branches (already loaded, file override, dir override, env var, broken Config.lib)
    header_to_cdd_ir.configure_libclang()

    fake_file = tmp_path / "libclang_fake.dylib"
    fake_file.write_text("", encoding="utf-8")
    fake_dir = tmp_path / "clang_dir"
    fake_dir.mkdir()

    recorded: list[tuple[str, str]] = []
    monkeypatch.setattr(
        Config, "set_library_file", lambda p: recorded.append(("file", str(p)))
    )
    monkeypatch.setattr(
        Config, "set_library_path", lambda p: recorded.append(("dir", str(p)))
    )
    header_to_cdd_ir.configure_libclang(candidates_override=[str(fake_file)])
    header_to_cdd_ir.configure_libclang(
        candidates_override=[str(tmp_path / "missing"), str(fake_dir)]
    )
    header_to_cdd_ir.configure_libclang(candidates_override=[str(tmp_path / "nope")])
    assert ("file", str(fake_file)) in recorded
    assert ("dir", str(fake_dir)) in recorded

    def raise_lib(_self: Any) -> Any:
        """Simulate unbound Config.lib raising an error.

        Args:
            _self: Config instance.

        Returns:
            Never returns.
        """
        raise RuntimeError("not loaded")

    monkeypatch.setattr(Config, "get_cindex_library", raise_lib)
    monkeypatch.setenv("LIBCLANG_PATH", str(fake_file))
    header_to_cdd_ir.configure_libclang()
    monkeypatch.delenv("LIBCLANG_PATH", raising=False)
    header_to_cdd_ir.configure_libclang()
    monkeypatch.setattr(
        Config, "get_cindex_library", Config.__dict__["get_cindex_library"]
    )
    monkeypatch.undo()

    # Test is_target_cursor when location.file is None
    class NoFileLoc:
        """Stub cursor location with file=None."""

        file = None

    class NoFileCur:
        """Stub cursor with NoFileLoc."""

        location = NoFileLoc()

    assert header_to_cdd_ir.is_target_cursor(NoFileCur(), "/tmp") is False

    # Create rich synthetic header exercising external include skip, anonymous/duplicate
    # enums/structs, forward opaque structs, unknown external enum/struct refs, arrays,
    # const pointers, unnamed function params, and non-cobol_orm_ function filtering.
    ext_dir = tmp_path / "ext_inc"
    inc_dir = tmp_path / "inc"
    ext_dir.mkdir()
    inc_dir.mkdir()

    (ext_dir / "ext.h").write_text(
        "enum ext_enum { EXT_E0 = 0 };\nstruct ext_struct { int x; };\n",
        encoding="utf-8",
    )
    hdr = inc_dir / "sample_ffi.h"
    hdr.write_text(
        f'#include "{(ext_dir / "ext.h").as_posix()}"\n'
        '#pragma message("benign non-error diagnostic")\n'
        "#include <stddef.h>\n"
        "#include <stdint.h>\n"
        "/** @brief Known status enum. */\n"
        "typedef enum __attribute__((packed)) sample_err {\n"
        "  /**< Ok variant */\n"
        "  SAMPLE_OK = 0\n"
        "} sample_err_t;\n"
        "typedef sample_err_t (*fn_cb_t)(void);\n"
        "enum { ANON_ENUM_VAL = 1 };\n"
        "struct opaque_handle;\n"
        "struct opaque_handle;\n"
        "/** @brief Defined struct. */\n"
        "struct sample_rec {\n"
        "  struct nested_tag { int nz; };\n"
        "  uint8_t u8_val;\n"
        "  uint32_t u32_val;\n"
        "  int arr[4];\n"
        "  long lval;\n"
        "  unsigned long ulval;\n"
        "  float fval;\n"
        "  double dval;\n"
        "  struct ext_struct *ext_ptr;\n"
        "  enum ext_enum ext_e;\n"
        "};\n"
        "struct { int anon_f; } g_anon_var;\n"
        "void helper_ignored(void);\n"
        "/**\n"
        " * @brief Sample exported FFI function.\n"
        " * @param[in] buf Raw char buffer.\n"
        " * @param[out] out_rec Struct pointer.\n"
        " * @param[in,out] io_len Length pointer.\n"
        " */\n"
        "sample_err_t cobol_orm_sample_fn(\n"
        "    const char *buf,\n"
        "    struct sample_rec *out_rec,\n"
        "    unsigned int *io_len,\n"
        "    int\n"
        ");\n"
        "sample_err_t cobol_orm_sample_fn(\n"
        "    const char *buf,\n"
        "    struct sample_rec *out_rec,\n"
        "    unsigned int *io_len,\n"
        "    int\n"
        ");\n",
        encoding="utf-8",
    )
    out_json = tmp_path / "out" / "ir.json"
    assert header_to_cdd_ir.main(
        ["-i", str(hdr), "-I", str(inc_dir), "-o", str(out_json)]
    ) == int(CormPyError.OK)
    parsed = json.loads(out_json.read_text(encoding="utf-8"))
    names = [n["name"] for n in parsed["nodes"]]
    assert "sample_err" in names
    assert "opaque_handle" in names
    assert "sample_rec" in names
    assert "cobol_orm_sample_fn" in names
    assert "helper_ignored" not in names
    assert os.path.isfile(out_json)

    # Verify parse errors in headers fail fast instead of degrading types to int
    broken_hdr = inc_dir / "broken_ffi.h"
    broken_hdr.write_text(
        '#include "nonexistent_missing_header_xyz.h"\n', encoding="utf-8"
    )
    broken_out = tmp_path / "out" / "broken_ir.json"
    assert header_to_cdd_ir.main(
        ["-i", str(broken_hdr), "-I", str(inc_dir), "-o", str(broken_out)]
    ) == int(CormPyError.AST_LINT_FAILED)
    assert not os.path.exists(broken_out)
