"""Stable machine-readable error codes and Pydantic validation error formatters."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError


class ErrorCode(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    DOCUMENT_LIMIT = "DOCUMENT_LIMIT"
    MISSING_DOCUMENT = "MISSING_DOCUMENT"
    UNREADABLE_DOCUMENT = "UNREADABLE_DOCUMENT"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class StructuredError(BaseModel):
    code: ErrorCode
    message: str
    field: str | None = None
    hint: str | None = None


class PharosError(Exception):
    """Domain exception carrying a stable machine-readable error code."""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        *,
        field: str | None = None,
        hint: str | None = None,
    ) -> None:
        self.code = ErrorCode(code)
        self.message = message
        self.field = field
        self.hint = hint
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return StructuredError(
            code=self.code,
            message=self.message,
            field=self.field,
            hint=self.hint,
        ).model_dump()


def make_error(
    code: ErrorCode | str,
    message: str,
    *,
    field: str | None = None,
    hint: str | None = None,
) -> dict[str, Any]:
    return StructuredError(
        code=ErrorCode(code),
        message=message,
        field=field,
        hint=hint,
    ).model_dump()


def _hint_for_validation_error(err_type: str, field: str) -> str:
    target = field or "input"
    if err_type == "missing":
        return f"Provide a value for '{target}'."
    if err_type == "extra_forbidden":
        return f"Remove unrecognized field '{target}'."
    if err_type.startswith("string_"):
        return f"Provide a valid string matching the expected format for '{target}'."
    if err_type in {"greater_than", "greater_than_equal", "less_than", "less_than_equal"}:
        return f"Provide a numeric value within the allowed bounds for '{target}'."
    if err_type in {"literal_error", "enum"}:
        return f"Choose one of the allowed values for '{target}'."
    if err_type.endswith("_type") or err_type == "model_type":
        return f"Check the expected data type for '{target}'."
    return f"Check and correct the value provided for '{target}'."


def validation_error_to_dicts(exc: ValidationError) -> list[dict[str, Any]]:
    """Turn a Pydantic ValidationError into a list of {code, message, field, hint} dicts."""
    out: list[dict[str, Any]] = []
    for err in exc.errors():
        loc = err.get("loc") or ()
        field = ".".join(str(part) for part in loc) if loc else None
        err_type = str(err.get("type") or "")
        code = ErrorCode.INVALID_INPUT
        if err_type == "missing" and loc and str(loc[0]) in {"document", "documents"}:
            code = ErrorCode.MISSING_DOCUMENT
        out.append(
            StructuredError(
                code=code,
                message=str(err.get("msg") or "Invalid input."),
                field=field,
                hint=_hint_for_validation_error(err_type, field or ""),
            ).model_dump()
        )
    return out


def format_validation_error(exc: ValidationError) -> dict[str, Any]:
    """Return the primary {code, message, field, hint} dict for a Pydantic ValidationError."""
    items = validation_error_to_dicts(exc)
    if items:
        return items[0]
    return make_error(ErrorCode.INVALID_INPUT, str(exc), field=None, hint="Check input fields.")
