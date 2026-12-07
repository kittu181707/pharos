"""Hold affected checks when a source's explicit revision cannot be established."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from .extract import _evidence
from .ingest import ParsedDocument
from .schemas import Evidence, RequirementCheck

_CODE = r"(?:[A-Z]{1,3}|[A-Z]{0,3}[0-9]{1,6}[A-Z]?)(?:[.-][A-Z0-9]{1,5})?"
_EXPLICIT = re.compile(
    rf"^(?:document|specification|submittal|data\s*sheet)\s+(?:revision|rev\.?)\s*[:#]\s*(?P<rev>{_CODE})\.?$",
    re.IGNORECASE,
)
_GENERIC = re.compile(
    rf"^(?:revision|rev\.?)\b(?:[.\s]*[:#]\s*(?P<rev>{_CODE})|"
    r"[.\s]+(?P<bare>[A-Z]|[A-Z]{0,3}[0-9]{1,6}[A-Z]?))\.?$",
    re.IGNORECASE,
)
_METADATA = re.compile(rf"(?:(?:revision|rev\.?)\b[.\s:#]+)?(?P<rev>{_CODE})$", re.IGNORECASE)
_FIRST_PAGE_LINES = 12
_RUNNING_HEADER_LINES = 8
_MAX_CITATIONS = 8
_NON_CODE_LABELS = {"LOG", "NEW", "OLD", "TBD", "N/A", "NA", "SEE"}


@dataclass(frozen=True)
class _RevisionIssue:
    document: ParsedDocument
    uploaded: str | None
    printed: tuple[str, ...]
    evidence: tuple[Evidence, ...]

    @property
    def summary(self) -> str:
        labels = ", ".join(self.printed[:_MAX_CITATIONS])
        if len(self.printed) > _MAX_CITATIONS:
            labels += ", and additional labels"
        result = f"document prints revision labels {labels}" if len(self.printed) > 1 else f"document prints revision {labels}"
        if self.uploaded:
            result += f"; upload metadata labels it {self.uploaded}"
        return result


def _printed_revisions(doc: ParsedDocument) -> dict[str, Evidence]:
    if doc.kind not in {"text", "pdf"}:
        return {}
    versions: dict[str, Evidence] = {}
    for page in doc.pages:
        if page.status != "ok":
            continue
        line_cap = _FIRST_PAGE_LINES if page.number == 1 else _RUNNING_HEADER_LINES
        lines = (line.strip() for line in (page.raw_text or page.text).splitlines() if line.strip())
        for index, line in enumerate(lines):
            if index == line_cap:
                break
            if match := _EXPLICIT.fullmatch(line) or (page.number == 1 and _GENERIC.fullmatch(line)):
                revision = (match["rev"] or match.groupdict()["bare"]).upper()
                if revision not in versions and revision not in _NON_CODE_LABELS:
                    evidence = _evidence(doc, page.number, line)
                    if evidence.verified:
                        # The quote is verified; the disputed provenance label is not.
                        versions[revision] = evidence.model_copy(update={"revision": None})
    return versions


def _inspect(doc: ParsedDocument) -> _RevisionIssue | None:
    versions = _printed_revisions(doc)
    if not versions:
        return None
    uploaded = _METADATA.fullmatch(doc.revision.strip()) if doc.revision else None
    uploaded_label = uploaded["rev"].upper() if uploaded else None
    if uploaded_label in _NON_CODE_LABELS:
        uploaded_label = None
    if len(versions) == 1 and (uploaded_label is None or uploaded_label in versions):
        return None
    return _RevisionIssue(doc, uploaded_label, tuple(versions), tuple(versions.values())[:_MAX_CITATIONS])


def revision_reviewer(
    spec: ParsedDocument, candidate: ParsedDocument,
) -> Callable[[list[RequirementCheck]], list[RequirementCheck]]:
    """Read each source once per pair, even when a catalog contains many models."""
    issues = [issue for doc in (spec, candidate) if (issue := _inspect(doc))]
    return partial(_preserve_revision_review, issues)


def _preserve_revision_review(
    issues: list[_RevisionIssue], requirements: list[RequirementCheck],
) -> list[RequirementCheck]:
    """Show real revision labels, without inferring chronology or selecting a winner."""
    if not issues:
        return requirements
    by_source = {(issue.document.role, issue.document.sha256): issue for issue in issues}
    updated = []
    for item in requirements:
        impacted = dict.fromkeys(
            (ev.role, ev.sha256)
            for ev in (*item.requirement_evidence, *item.submittal_evidence)
            if ev.verified and (ev.role, ev.sha256) in by_source
        )
        if not impacted:
            updated.append(item)
            continue

        def withhold_label(evidence: list[Evidence]) -> list[Evidence]:
            return [
                ev.model_copy(update={"revision": None}) if (ev.role, ev.sha256) in by_source else ev
                for ev in evidence
            ]

        roles = ", ".join(sorted({role for role, _ in impacted}))
        notes = [*item.notes, f"Resolve the disputed revision before relying on the {roles} evidence."]
        changes = {
            "requirement_evidence": withhold_label(item.requirement_evidence),
            "submittal_evidence": withhold_label(item.submittal_evidence),
            "notes": notes,
        }
        if item.verdict in {"complies", "deviates"}:
            changes.update(
                verdict="needs_review", confidence=0.0,
                basis=f"Document revision review required ({roles}); provisional comparison: {item.basis}",
            )
        updated.append(item.model_copy(update=changes))
    for issue in issues:
        doc = issue.document
        updated.append(RequirementCheck(
            field=f"unassessed:revision:{doc.role}",
            label=f"Document revision conflict ({doc.role})",
            basis=issue.summary,
            verdict="needs_review",
            requirement_evidence=list(issue.evidence) if doc.role == "spec" else [],
            submittal_evidence=list(issue.evidence) if doc.role != "spec" else [],
            notes=["Confirm the issued revision and submit a consistent copy. No label was selected as current."],
        ))
    return updated
