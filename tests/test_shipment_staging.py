import json
import subprocess
import sys
from pathlib import Path

import pytest

from pharos.shipment_staging import Request, assess_shipments


def _case():
    return {
        "project_start": "2026-12-07",
        "calendar": {"shutdowns": ["2026-12-14"]},
        "order_lines": [{"id": "switchgear", "unit": "section", "ordered_quantity": 5, "source": "PO-1 line 1"}],
        "shipments": [
            {"id": "truck-1", "line_id": "switchgear", "unit": "section", "quantity": 2,
             "arrival": "2026-12-10", "status": "stated", "source": "Supplier packing list 1"},
            {"id": "truck-2", "line_id": "switchgear", "unit": "section", "quantity": 3,
             "arrival": "2026-12-14", "status": "stated", "source": "Supplier packing list 2"},
        ],
        "stages": [
            {"id": "a", "duration": 2, "source": "Reviewed work plan A",
             "allocations": [{"shipment_id": "truck-1", "quantity": 2, "source": "Installation takeoff A"}]},
            {"id": "b", "duration": 1, "source": "Reviewed work plan B", "predecessors": ["a"],
             "allocations": [{"shipment_id": "truck-2", "quantity": 3, "source": "Installation takeoff B"}]},
            {"id": "c", "duration": 1, "source": "Commissioning prerequisite", "predecessors": ["b"]},
        ],
    }


def _run(case):
    return assess_shipments(Request.model_validate(case))


def test_actual_cli_allows_early_stage_but_waits_for_final_quantity_and_dependencies(tmp_path):
    path = tmp_path / "shipments.json"
    path.write_text(json.dumps(_case()))
    reply = subprocess.check_output([sys.executable, "-m", "pharos.shipment_staging", str(path)],
                                    text=True, cwd=Path(__file__).resolve().parents[1])
    proposed = json.loads(reply)
    assert proposed["status"] == "full_quantity_scenario"
    assert proposed["quantity_coverage"]["switchgear"]["scheduled_install_quantity"] == 5
    a, b, c = (entry["schedule"] for entry in proposed["stages"])
    assert a["start"] == "2026-12-10" and a["finish_boundary"] == "2026-12-15"
    assert b["start"] == "2026-12-15" and c["start"] == "2026-12-16"
    assert proposed["handoff_finish_boundary"] == "2026-12-17"
    assert proposed["stages"][0]["allocation_evidence"][0]["shipment_source"] == "Supplier packing list 1"


@pytest.mark.parametrize(("amend", "gaps"), [
    ({"status": "conditional"}, ["conditional"]),
    ({"status": "withdrawn", "arrival": None}, ["withdrawn", "unknown_arrival"]),
    ({"quantity": None}, ["unknown_quantity"]),
    ({"arrival": None}, ["unknown_arrival"]),
])
def test_unknown_or_uncommitted_remaining_quantity_never_gets_a_handoff(amend, gaps):
    case = _case()
    case["shipments"][1].update(amend)
    result = _run(case)
    assert result["status"] == "incomplete_handoff" and result["handoff_finish_boundary"] is None
    assert result["quantity_coverage"]["switchgear"]["scheduled_install_quantity"] == 2
    stages = result["stages"]
    assert stages[0]["status"] == "scheduled_scenario"
    assert stages[1]["schedule"] is None
    assert stages[1]["blockers"]["shipment_gaps"] == [{"shipment_id": "truck-2", "reasons": gaps}]
    assert stages[2]["blockers"]["blocked_predecessors"] == ["b"]


def test_all_stages_can_be_scheduled_while_unallocated_remainder_blocks_full_handoff():
    case = _case()
    case["stages"][1]["allocations"][0]["quantity"] = 2
    result = _run(case)
    assert all(stage["schedule"] for stage in result["stages"])
    assert result["quantity_coverage"]["switchgear"]["ordered_quantity"] == 5
    assert result["quantity_coverage"]["switchgear"]["allocated_quantity"] == 4
    assert result["handoff_finish_boundary"] is None


def test_cross_stage_double_allocation_overorder_and_mixed_units_fail_closed():
    case = _case()
    case["stages"][1]["allocations"].append({"shipment_id": "truck-1", "quantity": 1, "source": "duplicate"})
    with pytest.raises(ValueError, match="exceed shipment"):
        _run(case)
    case = _case()
    case["shipments"][1]["quantity"] = 4
    with pytest.raises(ValueError, match="exceed ordered"):
        _run(case)
    case = _case()
    case["shipments"][1]["unit"] = "box"
    with pytest.raises(ValueError, match="exact unit"):
        _run(case)


def test_reports_cycles_even_if_all_stages_would_be_blocked_and_strict_units():
    case = _case()
    case["shipments"][1]["status"] = "conditional"
    case["stages"][0]["predecessors"] = ["c"]
    with pytest.raises(ValueError, match="dependency cycle"):
        _run(case)
    case = _case()
    case["shipments"][0]["quantity"] = 2.0
    with pytest.raises(ValueError, match="valid integer"):
        _run(case)


def test_one_shipment_may_be_partitioned_without_double_counting():
    case = _case()
    case["stages"][0]["allocations"][0]["quantity"] = 1
    case["stages"][1]["allocations"].append({"shipment_id": "truck-1", "quantity": 1, "source": "Takeoff remainder"})
    result = _run(case)
    assert result["status"] == "full_quantity_scenario"
    assert result["quantity_coverage"]["switchgear"]["scheduled_install_quantity"] == 5
