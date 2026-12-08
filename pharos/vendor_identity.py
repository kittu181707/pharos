"""Conservative, in-window grouping of historical award leads by reported ID."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

IdentifierScheme = Literal["GB-COH", "US-UEI"]
# Accept common company-number shapes without "correcting" case, prefixes or zeros.
_COMPANY_NUMBER = re.compile(r"(?:[0-9]{8}|[A-Z]{2}[0-9]{6})", re.ASCII)
_UEI = re.compile(r"[A-Z0-9]{12}", re.ASCII)


class AwardIdentityCitation(BaseModel):
    award_id: str | None = None
    notice_id: str | None = None
    source_url: str
    reported_name: str
    reported_legal_name: str | None = None


class AwardIdentityGroup(BaseModel):
    publisher_identifier: str
    reported_names: list[str]
    reported_legal_names: list[str]
    distinct_award_count: int
    evidence: list[AwardIdentityCitation]


class AwardIdentityReport(BaseModel):
    identifier_scheme: IdentifierScheme
    entity_verification: Literal["publisher_reported_not_registry_verified"] = "publisher_reported_not_registry_verified"
    returned_lead_count: int
    leads_without_supported_identifier: int
    leads_without_award_key: int
    distinct_publisher_identifiers: int
    identified_award_entity_pairs: int
    highest_award_count_for_one_identifier: int
    highest_share_of_identified_pairs: float | None = Field(default=None, ge=0, le=1)
    basis: str = (
        "Counts unique (publisher award key, reported entity identifier) pairs in the returned window only. "
        "The share excludes unidentified leads and is not spend, ownership, or market concentration."
    )
    groups: list[AwardIdentityGroup]


@dataclass(frozen=True)
class _Observation:
    identifier: str | None
    award_key: tuple[str, ...] | None
    citation: AwardIdentityCitation


def _uk_observation(row: dict) -> _Observation:
    evidence = row["evidence"]
    identifier = row.get("publisher_company_id")
    if (row.get("publisher_company_id_scheme") != "GB-COH" or not isinstance(identifier, str)
            or not _COMPANY_NUMBER.fullmatch(identifier) or identifier == "00000000"):
        identifier = None
    notice_id, award_id = evidence["notice_id"], evidence.get("award_id")
    return _Observation(identifier, (notice_id, award_id) if notice_id and award_id else None, AwardIdentityCitation(
        award_id=award_id, notice_id=notice_id, source_url=evidence["source_url"], reported_name=row["display_name"],
        reported_legal_name=row.get("publisher_legal_name"),
    ))


def _us_observation(row: dict) -> _Observation:
    evidence = row["evidence"]
    identifier = row.get("publisher_recipient_uei")
    if not isinstance(identifier, str) or not _UEI.fullmatch(identifier) or len(set(identifier)) == 1:
        identifier = None
    award_id = evidence.get("publisher_award_id")
    return _Observation(identifier, (award_id,) if award_id else None, AwardIdentityCitation(
        award_id=award_id, source_url=evidence["source_url"], reported_name=row["recipient_name"],
    ))


def summarize_award_identity(leads: list[dict], scheme: IdentifierScheme) -> AwardIdentityReport:
    """Group only explicitly identified records; never infer a link by supplier name."""
    observe = _uk_observation if scheme == "GB-COH" else _us_observation
    groups: dict[str, list[_Observation]] = defaultdict(list)
    unresolved = missing_award = 0
    for row in leads:
        item = observe(row)
        if item.award_key is None:
            missing_award += 1
        if item.identifier is None:
            unresolved += 1
        else:
            groups[item.identifier].append(item)

    grouped = []
    for identifier, items in sorted(groups.items()):
        evidence = {
            (item.citation.notice_id or "", item.citation.award_id or "", item.citation.source_url,
             item.citation.reported_name, item.citation.reported_legal_name or ""): item.citation
            for item in items
        }
        grouped.append(AwardIdentityGroup(
            publisher_identifier=identifier,
            reported_names=sorted({item.citation.reported_name for item in items}),
            reported_legal_names=sorted({item.citation.reported_legal_name for item in items
                                         if item.citation.reported_legal_name}),
            distinct_award_count=len({item.award_key for item in items if item.award_key is not None}),
            evidence=[evidence[key] for key in sorted(evidence)],
        ))
    pairs = sum(group.distinct_award_count for group in grouped)
    highest = max((group.distinct_award_count for group in grouped), default=0)
    return AwardIdentityReport(
        identifier_scheme=scheme, returned_lead_count=len(leads), leads_without_supported_identifier=unresolved,
        leads_without_award_key=missing_award, distinct_publisher_identifiers=len(grouped),
        identified_award_entity_pairs=pairs, highest_award_count_for_one_identifier=highest,
        highest_share_of_identified_pairs=highest / pairs if pairs else None, groups=grouped,
    )
