"""Locally reconcile a supplier reply against one reviewed expedite quote."""
from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from .quote_intake import ExpediteIntake, LineId, QuoteCitation, QuoteText, SourceName, preview_expedite

_IDENTITY_LABELS = {"revision of", "po line", "quote status"}
_UNRESOLVED_PRIOR_SCOPE = re.compile(
    r"\b(?:partial(?:ly)? (?:shipment|delivery|dispatch|quantity|committed)|"
    r"split (?:shipment|delivery|dispatch)|(?:first|initial) (?:shipment|lot|batch) only|"
    r"only (?:the )?(?:first|initial)|(?:balance|remainder|remaining) .*?\b(?:ship|deliver|due|confirm|TBD)\w*|"
    r"(?:delivery|readiness|dispatch|shipment) (?:is |remains )?(?:tentative|provisional|pending)|"
    r"contingent (?:on|upon)|pending (?:approval|release|confirmation))\b",
    re.I,
)


class SupplierReply(BaseModel, extra="forbid"):
    source: SourceName
    text: QuoteText
    received_on: date  # Buyer-supplied receipt metadata, not authenticated by parsing.


class ReassessQuote(BaseModel, extra="forbid"):
    prior_quote_id: LineId
    prior_quote: ExpediteIntake
    prior_received_on: date
    reply: SupplierReply
    decision_as_of: date


class ReplyReassessment(BaseModel):
    status: Literal["revised_for_review", "withdrawal_for_review", "hold", "not_applied"]
    prior_quote_id: str
    line_id: str
    prior_document_sha256: str
    reply_document_sha256: str
    prior_status: Literal["suppressed_pending_review", "not_reassessed"]
    citations: dict[str, QuoteCitation]
    changed_terms: list[str] = Field(default_factory=list)
    review_option: dict | None = None
    reason: str


def reassess_supplier_reply(request: ReassessQuote) -> ReplyReassessment:
    """Return a review-only result; never import, award, send, or persist an option."""
    prior = request.prior_quote
    reply = request.reply
    digest = hashlib.sha256(reply.text.encode()).hexdigest()
    citations: dict[str, QuoteCitation] = {}
    values: dict[str, str] = {}
    repeats: set[str] = set()
    remainder: list[str] = []

    def result(status, reason, *, changed=(), option=None):
        return ReplyReassessment(
            status=status,
            prior_quote_id=request.prior_quote_id,
            line_id=prior.line_id,
            prior_document_sha256=hashlib.sha256(prior.text.encode()).hexdigest(),
            reply_document_sha256=digest,
            prior_status="not_reassessed" if status == "not_applied" else "suppressed_pending_review",
            citations=citations,
            changed_terms=list(changed),
            review_option=option,
            reason=reason,
        )

    historical = False
    for number, raw in enumerate(reply.text.splitlines(), 1):
        line = raw.strip()
        if re.match(r"^(?:>+|[-– ]*\s*(?:begin forwarded message|forwarded from|forwarded message|original message)\b|on .{1,200} wrote:\s*$)", line, re.I):
            historical = True
        label, colon, value = line.partition(":")
        key = label.strip().casefold()
        if not historical and colon and key in _IDENTITY_LABELS:
            if key in values:
                repeats.add(key)
            else:
                values[key] = value.strip()
                citations[key] = QuoteCitation(document=reply.source, sha256=digest, line=number, quote=raw)
            remainder.append("")
        else:
            remainder.append(raw)

    if repeats.intersection({"revision of", "po line"}) or values.get("revision of") != request.prior_quote_id or values.get("po line") != prior.line_id:
        return result("not_applied", "The current reply must identify exactly one matching prior quote and PO line.")
    if not request.prior_received_on < reply.received_on <= request.decision_as_of:
        return result("hold", "Receipt must be after the prior quote and no later than the assessment date; same-day order is unverified.")
    if historical or "quote status" in repeats:
        return result("hold", "Quoted history or multiple status statements prevent identifying a current commitment.")
    status = values.get("quote status", "").casefold()
    if status == "withdrawn":
        if any(line.strip() for line in remainder):
            return result("hold", "Confirm whether the withdrawal is unconditional; additional text was present.")
        return result("withdrawal_for_review", "The linked current reply explicitly withdraws the prior quote. Confirm sender and record withdrawal before use.")
    if status != "replacement":
        return result("hold", "The linked reply does not explicitly and unambiguously replace or withdraw the prior quote.")

    previous = preview_expedite(prior)
    if not previous.option:
        return result("hold", "The prior sourced quote could not be parsed, so changes cannot be verified.")
    updated = preview_expedite(ExpediteIntake(text=reply.text, source=reply.source, line_id=prior.line_id))
    citations.update(updated.citations)
    if not updated.option:
        return result("hold", "The replacement is incomplete, ambiguous, or qualified: " + " ".join(updated.issues.values()))
    # Strict allowlist: unknown prose may qualify an otherwise seemingly complete offer.
    used_lines = {citation.line for citation in updated.citations.values()}
    if any(raw.strip() and n not in used_lines for n, raw in enumerate(remainder, 1)):
        return result("hold", "The replacement contains additional unparsed text. Confirm all qualifications.")
    comparisons = {
        "on_site_weeks": lambda option: (option["new_week"], option["new_week_conservative"]),
        "premium": lambda option: (option["premium"]["currency"], option["premium"]["amount"]),
        "expiry": lambda option: option["valid_until"],
        "conditions": lambda option: [item["description"] for item in option["conditions"]],
    }
    changed = [term for term, get in comparisons.items() if get(previous.option) != get(updated.option)]
    if updated.option["conditions"]:
        return result("hold", "Replacement is conditional; resolve the cited conditions before relying on it.", changed=changed)
    if previous.option["conditions"]:
        citations["prior_conditions"] = previous.citations["conditions"]
        return result("hold", "The replacement does not establish that earlier sourced conditions were cleared; "
                              "confirm their resolution before using an unconditional date.", changed=changed)
    # The term parser reads four fields, not the complete prior commercial
    # scope. A clean replacement template cannot silently convert a prior
    # first lot or provisional statement into a full-line commitment.
    parsed_prior_lines = {citation.line for citation in previous.citations.values()}
    for number, raw in enumerate(prior.text.splitlines(), 1):
        if number not in parsed_prior_lines and _UNRESOLVED_PRIOR_SCOPE.search(raw):
            citations["prior_scope_qualification"] = QuoteCitation(
                document=prior.source, sha256=hashlib.sha256(prior.text.encode()).hexdigest(), line=number, quote=raw,
            )
            return result("hold", "The prior quote cites a partial or provisional scope that the replacement "
                                  "does not resolve; confirm the full-line commitment.", changed=changed)
    if date.fromisoformat(updated.option["valid_until"]) < request.decision_as_of:
        return result("hold", "The replacement has expired as of the assessment date.", changed=changed)
    return result("revised_for_review", "Reconciled explicit current terms; confirm sender and review before importing.", changed=changed, option=updated.option)
