#!/usr/bin/env python3
"""
@file corm_py_error.py
@module cobol_orm_quality
@brief Single unified error enumeration and typed exception class shared across
all cobol-orm Python codegen, lint, documentation, coverage, and shield scripts.
"""

from __future__ import annotations

import enum


class CormPyError(enum.IntEnum):
    """Unified integer error enumeration for all cobol-orm Python scripts.

    Attributes:
        OK: Operation succeeded with zero violations.
        DOC_COVERAGE_FAILED: Documentation coverage is below 100.00%.
        COBOL_COLUMN_OVERFLOW: Fixed-80 COBOL margin or free-token violation.
        COMPILATION_DB_ERROR: Failed to load ``compile_commands.json``.
        AST_LINT_FAILED: ``libclang`` enum-return or no-discard violation found.
        MISSING_FFI_LIBRARY: Built ``libcobol_orm_ffi`` shared library not found.
        MISSING_COBOL_ERA: One or more of the 10 COBOL era suites is missing.
        MISSING_COVERAGE_ARTIFACTS: Expected ``gcov`` or ``gcovr`` output missing.
        INVALID_COVERAGE_DATA: Coverage report output failed validation/parsing.
        COVERAGE_BELOW_100: Function, line, or branch coverage is below 100.00%.
        SHIELD_DRIFT: ``README.md`` shields differ from live coverage metrics.
    """

    OK = 0
    DOC_COVERAGE_FAILED = 1
    COBOL_COLUMN_OVERFLOW = 2
    COMPILATION_DB_ERROR = 3
    AST_LINT_FAILED = 4
    MISSING_FFI_LIBRARY = 5
    MISSING_COBOL_ERA = 6
    MISSING_COVERAGE_ARTIFACTS = 7
    INVALID_COVERAGE_DATA = 8
    COVERAGE_BELOW_100 = 9
    SHIELD_DRIFT = 10


class CormPyException(Exception):
    """Typed exception carrying a :class:`CormPyError` discriminant code.

    Attributes:
        code: Unified :class:`CormPyError` error variant.
        detail: Human-readable diagnostic message.
    """

    def __init__(self, code: CormPyError, detail: str) -> None:
        """Initialize a :class:`CormPyException` with error code and detail.

        Args:
            code: Unified :class:`CormPyError` error code.
            detail: Human-readable diagnostic explanation.
        """
        super().__init__(detail)
        self.code = code
        self.detail = detail
