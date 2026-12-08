"""Check kernel network isolation or exercise the pinned local API in that isolation."""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
import socket
import struct
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener


def interfaces():
    return [line.split(":", 1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]


def isolated(parent):
    child = os.readlink("/proc/self/ns/net")
    assert child != parent, "network namespace was not isolated"
    assert interfaces() == ["lo"], "non-loopback interface present"

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        state = struct.pack("16sh22x", b"lo", 0)
        name, flags = struct.unpack("16sh22x", fcntl.ioctl(sock, 0x8913, state))  # SIOCGIFFLAGS
        fcntl.ioctl(sock, 0x8914, struct.pack("16sh22x", name, flags | 1))  # SIOCSIFFLAGS / IFF_UP

    assert interfaces() == ["lo"]
    routes4 = [line.split() for line in Path("/proc/net/route").read_text().splitlines()[1:] if line.strip()]
    routes6 = [line.split() for line in Path("/proc/net/ipv6_route").read_text().splitlines() if line.strip()]
    assert all(row[0] == "lo" and row[1] != "00000000" for row in routes4)
    assert all(row[-1] == "lo" for row in routes6)
    # A possible IPv6 default reject rule is interface lo and has RTF_REJECT;
    # a usable default route is prohibited.
    assert all(row[1] != "00" or int(row[-2], 16) & 0x200 for row in routes6)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        with socket.create_connection(listener.getsockname(), timeout=1):
            listener.accept()[0].close()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as egress:
        egress.settimeout(1)
        code = egress.connect_ex(("192.0.2.1", 443))  # TEST-NET-1; namespace has no egress interface.
    assert code == errno.ENETUNREACH, f"expected kernel ENETUNREACH; got {code}"
    print(json.dumps({
        "separate_linux_user_network_namespace": True,
        "interfaces": ["lo"],
        "non_loopback_routes": 0,
        "usable_default_routes": 0,
        "loopback_socket_round_trip": True,
        "reserved_ipv4_route_probe": "ENETUNREACH",
    }))


def compare(port):
    body = {"case_id": "offline-fixture", "documents": [
        {"role": "spec", "name": "specification.txt", "text": "Fictional transformer specification.\nRated power: at least 1600 kVA."},
        {"role": "original", "name": "baseline.txt", "text": "Fictional transformer baseline.\nRated power: 1600 kVA.\nLead time: 30 weeks ARO."},
        {"role": "alternate", "name": "candidate.txt", "text": "Fictional transformer alternate.\nRated power: 1600 kVA.\nStandard dispatch interval: 19 weeks.\nTotal thermal dissipation: 7300 W."},
    ]}
    payload = json.dumps(body, separators=(",", ":")).encode()
    request = Request(f"http://127.0.0.1:{port}/api/tools/compare", data=payload,
                      headers={"Content-Type": "application/json"}, method="POST")
    with build_opener(ProxyHandler({})).open(request, timeout=90) as response:
        result = json.load(response)
        assert response.status == 200
    meta = result["meta"]
    events = meta["guardrail_log"]
    assert meta["model_calls"] > 0 and meta["tokens"] > 0 and meta["cost_usd"] == 0
    assert "model_provider_error" not in events and "model_invalid_response" not in events
    fields = {row["field"]: row["alternate"] for row in result["fields"]}
    assert fields["rated_kva"]["status"] == "documented" and fields["rated_kva"]["value"] == 1600
    review = []
    for name in ("lead_time_weeks", "heat_loss_kw"):
        assert fields[name]["status"] == "not_stated" and fields[name]["value"] is None
        if lead := (fields[name]["detail"] or {}).get("review_candidate"):
            assert lead["status"] == "needs_review" and lead["evidence"]["verified"]
            review.append({"field": name, "value": lead["value"], "status": lead["status"]})
    print(json.dumps({
        "endpoint": "POST /api/tools/compare",
        "synthetic_request_sha256": hashlib.sha256(payload).hexdigest(),
        "provider_calls": meta["model_calls"],
        "reported_tokens": meta["tokens"],
        "third_party_model_api_fees_usd": meta["cost_usd"],
        "guardrail_events": events,
        "authoritative_rated_kva": fields["rated_kva"]["value"],
        "authoritative_dispatch_and_thermal_values": [None, None],
        "verified_review_only_candidates": review,
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--parent-netns")
    mode.add_argument("--compare-port", type=int)
    args = parser.parse_args()
    if args.parent_netns is not None:
        isolated(args.parent_netns)
    else:
        compare(args.compare_port)


if __name__ == "__main__":
    main()
