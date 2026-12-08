from datetime import datetime, timedelta
from email.message import Message
import hashlib
import json
from unittest.mock import patch

import pytest

from pharos import vendor_contacts as contacts

_FIXTURE = b"""
<h1>General Contacts</h1>
<p class="blue-heading-14"><strong>USA &amp; Canada Sales, Parts, and Service</strong></p>
<h4>Customer Support Contacts</h4>
<table><tr>
<td><strong>Sales Support</strong><br>Tel: <a href="tel:800-555-0101">800-555-0101</a></td>
<td><strong>Warranty Support</strong><br>Email: <a href="mailto:mqwarranty@multiquip.com?subject=Warranty%20Support">mqwarranty@multiquip.com</a></td>
<td><strong>Employee Person</strong><br>Email: <a href="mailto:personal@example.test">personal@example.test</a><br>
Tel: <a href="tel:800-555-0199">800-555-0199</a></td>
</tr></table>
<h4>Sales Contacts</h4>
<table><tr>
<td><strong>Sales Department</strong><br>Email: <a href="mailto:sales@multiquip.com">sales@multiquip.com</a><br>
Fax: <a href="tel:800-555-0122">800-555-0122</a></td>
<td hidden><strong>Parts Department</strong><br>Tel: <a href="tel:800-555-0198">800-555-0198</a></td>
</tr></table>
<h4>Corporate Contacts</h4>
<table><tr><td><strong>Sales Department</strong><br>
Tel: <a href="tel:800-555-0197">800-555-0197</a></td></tr></table>
"""


def _lookup(body=_FIXTURE, final=contacts.URL, age=None):
    return contacts.lookup_vendor_contacts(fetch=lambda: (final, body, age))


def test_only_exact_corporate_roles_are_released_with_minimal_source_quotes():
    result = _lookup(age="3600")
    assert result["source_status"] == "published_channels_observed"
    assert result["source_url"] == contacts.URL
    assert result["source_sha256"] == hashlib.sha256(_FIXTURE).hexdigest()
    assert datetime.fromisoformat(result["recheck_after"]) - datetime.fromisoformat(
        result["retrieved_at"]) == timedelta(hours=23)
    by_kind = {(row["role"], row["kind"]): row for row in result["contacts"]}
    assert set(by_kind) == {("Sales Support", "phone"), ("Sales Department", "email"), ("Warranty Support", "email")}
    sales = by_kind["Sales Support", "phone"]
    assert sales["value"] == "+18005550101" and sales["quote"] == "Tel: 800-555-0101"
    assert sales["role_quote"] == "Sales Support" and sales["basis"] == "published_on_official_company_page"
    serialized = json.dumps(result)
    for withheld in ("personal@", "Employee Person", "subject=", "555-0199", "555-0198", "555-0197", "555-0122"):
        assert withheld not in serialized


@pytest.mark.parametrize("source", [
    "https://not-multiquip.example/multiquip/contactus.htm",
    "https://www.multiquip.com/multiquip/contactus.htm#somewhere",
    "http://www.multiquip.com/multiquip/contactus.htm",
])
def test_alternate_sources_never_supply_contacts(source):
    result = _lookup(final=source)
    assert result["source_status"] == "unavailable" and result["contacts"] == []


def test_stale_or_invalid_cache_age_is_not_current_contact_evidence():
    for age in ("86400", "-1", "invalid"):
        result = _lookup(age=age)
        assert result["source_status"] == "needs_review"
        assert result["contacts"] == []
        assert result["source_sha256"] == hashlib.sha256(_FIXTURE).hexdigest()


def test_visible_value_conflicting_with_protocol_link_or_second_contact_is_withheld():
    body = _FIXTURE.replace(b"tel:800-555-0101", b"tel:800-555-0102").replace(
        b'Tel: <a href="tel:800-555-0102">800-555-0101</a>',
        b'Tel: <a href="tel:800-555-0102">800-555-0101</a><br>'
        b'Tel: <a href="tel:800-555-0101">800-555-0101</a>',
    ).replace(b"mailto:sales@multiquip.com", b"mailto:staff@multiquip.com")
    result = _lookup(body)
    assert result["conflicts"] == [
        {"role": "Sales Department", "kind": "email"}, {"role": "Sales Support", "kind": "phone"},
    ]
    assert {row["role"] for row in result["contacts"]} == {"Warranty Support"}
    assert "staff@" not in json.dumps(result)
    second = _lookup(_FIXTURE.replace(
        b"800-555-0101</a></td>",
        b'800-555-0101</a><br>Tel: <a href="tel:800-555-0102">800-555-0102</a></td>',
    ))
    assert {"role": "Sales Support", "kind": "phone"} in second["conflicts"]


def test_changed_heading_or_generic_official_footer_is_not_contact_evidence():
    result = _lookup(_FIXTURE.replace(b"<h1>General Contacts", b"<h1>Temporary landing page"))
    assert result["source_status"] == "needs_review" and result["contacts"] == []
    result = _lookup(_FIXTURE.replace(b"Customer Support Contacts", b"International Sales").replace(
        b"Sales Contacts", b"Named representatives",
    ))
    assert result["source_status"] == "needs_review" and result["contacts"] == []


def test_transport_uses_one_fixed_get_without_buyer_payload():
    class Response:
        status = 200
        headers = Message()

        def geturl(self):
            return contacts.URL

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, size):
            assert size == contacts.MAX_BYTES + 1
            return _FIXTURE

    response = Response()
    response.headers["Content-Type"] = "text/html"
    with patch.object(contacts, "build_opener") as factory:
        factory.return_value.open.return_value = response
        result = contacts.lookup_vendor_contacts()
        request = factory.return_value.open.call_args.args[0]
        assert request.get_method() == "GET" and request.full_url == contacts.URL
        assert request.data is None and request.get_header("Cache-control") == "no-cache"
        assert result["contacts"]
