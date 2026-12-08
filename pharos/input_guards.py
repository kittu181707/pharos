"""Input guards for the document specialist transport contract."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from .errors import ErrorCode, make_error

if TYPE_CHECKING:
    from .ingest import ParsedDocument

MAX_INLINE_TEXT_BYTES = 4 * 1024 * 1024


class SubmittalInputError(ValueError):
    """A submittal input failure with a safe, transport-independent payload."""

    def __init__(self, code: ErrorCode, message: str, role: str) -> None:
        super().__init__(message)
        self.detail = make_error(code, message, field=role)


def encode_inline_text(text: str) -> bytes:
    """Bound inline text before document parsing and return its UTF-8 bytes."""
    from .ingest import DocumentLimitError

    if len(text) > MAX_INLINE_TEXT_BYTES:
        raise DocumentLimitError("Inline document text exceeds 4 MiB.")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Inline document text must be valid UTF-8.") from exc
    if len(data) > MAX_INLINE_TEXT_BYTES:
        raise DocumentLimitError("Inline document text exceeds 4 MiB.")
    return data


def require_submittal_documents(documents: Mapping[str, ParsedDocument]) -> None:
    """Require one readable page in each document used for a submittal check."""
    for role in ("alternate", "spec"):
        document = documents.get(role)
        if document is None:
            raise SubmittalInputError(ErrorCode.MISSING_DOCUMENT, f"Provide a {role} document.", role)
        if not any(page.status == "ok" and page.text.strip() for page in document.pages):
            raise SubmittalInputError(
                ErrorCode.UNREADABLE_DOCUMENT, f"Provide a {role} document with readable text.", role,
            )
