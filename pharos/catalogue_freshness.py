"""Time-bound catalogue claims without upgrading them to verified offers."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

MAX_CLAIM_AGE_HOURS = 24
_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", re.ASCII,
)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_AVAILABILITY = {"listed_in_stock", "listed_out_of_stock", "listed_backorder", "listed_preorder", "listed_discontinued"}
_LIFECYCLE = {"manufacturer_listed_discontinued"}


def _instant(value: object, *, allow_date: bool = False) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        if allow_date and _DATE.fullmatch(value):
            # Unknown seller timezone and time: do not present a date-only
            # expiry as an offer still valid on that UTC day.
            return datetime.combine(date.fromisoformat(value), time.min, tzinfo=timezone.utc)
        if _TIMESTAMP.fullmatch(value):
            return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None
    return None


def _snapshot(product: dict) -> dict:
    existing = product.get("manufacturer_observation")
    if isinstance(existing, dict):
        return {key: existing.get(key) for key in ("availability", "price", "lifecycle", "offer_validity", "lifecycle_from_offer")}
    availability = product.get("availability")
    lifecycle = product.get("lifecycle")
    lifecycle_from_offer = not lifecycle and availability == "listed_discontinued"
    if lifecycle_from_offer:
        lifecycle = "manufacturer_listed_discontinued"
    evidence = product.get("evidence")
    return {
        "availability": availability,
        "price": product.get("price"),
        "lifecycle": lifecycle,
        "offer_validity": evidence.get("offer_validity") if isinstance(evidence, dict) else None,
        "lifecycle_from_offer": lifecycle_from_offer,
    }


def _supported_price(price: object) -> bool:
    if not isinstance(price, dict) or price.get("kind") != "manufacturer_listed_price":
        return False
    amount, currency = price.get("amount"), price.get("currency")
    if not isinstance(amount, str) or len(amount) > 40 or not isinstance(currency, str):
        return False
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", amount) or not re.fullmatch(r"[A-Z]{3}", currency):
        return False
    try:
        value = Decimal(amount)
        return value.is_finite() and 0 < value <= Decimal("1000000000000") and value.as_tuple().exponent >= -6
    except InvalidOperation:
        return False


def _claim_state(present: bool, window_state: str, now: datetime, validity: dict, keys: tuple[str, ...]) -> str:
    if not present:
        return "not_stated"
    if window_state != "within_retrieval_window":
        return window_state
    limits = [_instant(validity[key], allow_date=True) for key in keys if key in validity]
    if any(limit is None for limit in limits):
        return "invalid_advertised_validity"
    if any(now >= limit for limit in limits):
        return "advertised_validity_expired"
    return "manufacturer_claim_only"


def review_catalogue_freshness(report: dict, *, max_claim_age_hours: int = MAX_CLAIM_AGE_HOURS,
                               as_of: datetime | None = None) -> dict:
    """Return a projection of current listing claims; preserve the underlying observation."""
    if type(max_claim_age_hours) is not int or not 1 <= max_claim_age_hours <= MAX_CLAIM_AGE_HOURS:
        raise ValueError(f"Claim age must be 1 to {MAX_CLAIM_AGE_HOURS} hours.")
    if not isinstance(report, dict) or not isinstance(report.get("products"), list) or any(
        not isinstance(product, dict) for product in report["products"]
    ):
        raise ValueError("Expected a catalogue report containing a products list.")
    prior = report.get("claim_review")
    prior_hours = prior.get("max_claim_age_hours") if isinstance(prior, dict) else None
    if type(prior_hours) is int and 1 <= prior_hours <= MAX_CLAIM_AGE_HOURS:
        max_claim_age_hours = min(max_claim_age_hours, prior_hours)
    now = as_of if as_of is not None else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("A timezone-aware review time is required.")
    now = now.astimezone(timezone.utc)
    evaluated_at = now.isoformat()
    products = []
    for record in report["products"]:
        product = dict(record)
        observation = _snapshot(product)
        retrieved_at = _instant(product.get("retrieved_at"))
        window_expiry = None
        age_seconds = None
        if retrieved_at is None:
            status = "invalid_retrieval_timestamp"
        elif retrieved_at > now:
            status = "retrieved_after_review_time"
        else:
            age = now - retrieved_at
            age_seconds = age.total_seconds()
            window = timedelta(hours=max_claim_age_hours)
            try:
                window_expiry = (retrieved_at + window).isoformat()
            except OverflowError:
                pass
            status = "retrieval_window_expired" if age >= window else "within_retrieval_window"

        raw_availability = observation["availability"]
        raw_lifecycle = observation["lifecycle"]
        validity = observation["offer_validity"]
        validity_fields = (validity if isinstance(validity, dict)
                           else ({"validThrough": None} if validity is not None else {}))
        availability = isinstance(raw_availability, str) and raw_availability in _AVAILABILITY
        lifecycle = isinstance(raw_lifecycle, str) and raw_lifecycle in _LIFECYCLE
        availability_state = _claim_state(availability, status, now, validity_fields, ("validThrough",))
        price_state = _claim_state(_supported_price(observation["price"]), status, now, validity_fields,
                                   ("validThrough", "priceValidUntil"))
        lifecycle_keys = ("validThrough",) if observation["lifecycle_from_offer"] is True else ()
        lifecycle_state = _claim_state(lifecycle, status, now, validity_fields, lifecycle_keys)
        product.update(
            manufacturer_observation=observation,
            availability=raw_availability if availability_state == "manufacturer_claim_only" else "unknown",
            price=observation["price"] if price_state == "manufacturer_claim_only" else None,
            lifecycle=raw_lifecycle if lifecycle_state == "manufacturer_claim_only" else "unknown",
            claim_freshness={
                "retrieval_status": status, "age_seconds": age_seconds, "retrieval_window_expires_at": window_expiry,
                "availability_status": availability_state, "price_status": price_state,
                "lifecycle_status": lifecycle_state,
                "warehouse_stock_verification": "not_verified", "executable_offer_verification": "not_verified",
            },
        )
        products.append(product)
    return {**report, "products": products, "claim_review": {
        "reviewed_at": evaluated_at, "max_claim_age_hours": max_claim_age_hours,
        "verification": "retrieval_window_only_not_current_supplier_verification",
    }}
