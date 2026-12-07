from datetime import date

import pytest

from pharos.schedule_network import Activity, Calendar, Change, Delay, NetworkRequest, Plan, assess_network


def test_holiday_split_installation_and_shared_delay_apply_to_whole_network():
    dates = assess_network(NetworkRequest(project_start=date(2026, 12, 4),
        calendar=Calendar(shutdowns={date(2026, 12, 7)}),
        activities=[Activity(id="lot-a", duration=1, source="first shipment"),
                    Activity(id="lot-b", duration=2, source="second shipment"),
                    Activity(id="stage-a", duration=2, predecessors=["lot-a"], source="staged install"),
                    Activity(id="commission", duration=1, predecessors=["lot-b", "stage-a"], source="logic export")],
        plans=[Plan(id="combined", changes=[Change(activity="stage-a", duration=1, source="crew plan")],
                    delays=[Delay(activities=["lot-a", "lot-b"], days=1, source="shared carrier event")])]))
    baseline = dates["baseline"]
    assert baseline["finish_boundary"] == "2026-12-11"
    assert baseline["critical_activity_ids"] == ["commission", "lot-a", "stage-a"]
    alternative = dates["plans"][0]
    assert alternative["finish_boundary"] == "2026-12-11"
    assert alternative["calendar_days_recovered"] == 0
    assert "shared carrier event" in next(x["sources"] for x in alternative["activities"] if x["id"] == "lot-b")


def test_cycle_fails_and_large_wide_network_is_deterministic():
    start = date(2026, 12, 7)
    with pytest.raises(ValueError, match="cycle"):
        assess_network(NetworkRequest(project_start=start, activities=[
            Activity(id="A", duration=1, source="x", predecessors=["B"]),
            Activity(id="B", duration=1, source="x", predecessors=["A"])]))
    result = assess_network(NetworkRequest(project_start=start, activities=[
        Activity(id=f"PO-{x}", duration=x % 5, source="synthetic load test") for x in range(2500)]))
    assert len(result["baseline"]["activities"]) == 2500
    assert len(result["baseline"]["critical_activity_ids"]) == 500


def test_weighted_joint_case_carries_correlation_and_reports_criticality():
    from pharos.schedule_network import RiskCase

    request = NetworkRequest(project_start=date(2026, 12, 7), required_finish=date(2026, 12, 10),
        activities=[Activity(id="A", duration=3, source="PO A"), Activity(id="B", duration=2, source="PO B")],
        risk_cases=[
            RiskCase(id="ordinary", probability="0.7", probability_source="explicit planner scenario"),
            RiskCase(id="port", probability="0.3", probability_source="explicit planner scenario",
                     delays=[Delay(activities=["A", "B"], days=3, source="shared port event")]),
        ])
    risk = assess_network(request)["risk_distribution"]
    assert risk["finish_p50_boundary"] == "2026-12-10"
    assert risk["finish_p90_boundary"] == "2026-12-15"
    assert risk["late_probability"] == 0.3
    assert risk["activity_critical_probability"] == {"A": 1.0, "B": 0.0}
    with pytest.raises(ValueError, match="sum to 1"):
        assess_network(request.model_copy(update={"risk_cases": request.risk_cases[:1]}))


def test_project_xml_import_is_traceable_and_rejects_unsupported_semantics():
    from pharos.schedule_project_xml import import_project_xml

    xml = b'''<Project xmlns="http://schemas.microsoft.com/project">
      <ScheduleFromStart>1</ScheduleFromStart><MinutesPerDay>480</MinutesPerDay>
      <StartDate>2026-12-07T08:00:00</StartDate><Tasks>
      <Task><UID>1</UID><Duration>PT8H0M0S</Duration></Task>
      <Task><UID>2</UID><Duration>PT16H0M0S</Duration><PredecessorLink>
      <PredecessorUID>1</PredecessorUID><Type>1</Type><LinkLag>0</LinkLag>
      </PredecessorLink></Task></Tasks></Project>'''
    request = import_project_xml(xml, "planning.xml", Calendar(shutdowns={date(2026, 12, 8)}))
    assert assess_network(request)["baseline"]["finish_boundary"] == "2026-12-11"
    assert "Task UID 2 sha256:" in request.activities[1].source
    with pytest.raises(ValueError, match="fractional"):
        import_project_xml(xml.replace(b"PT8H0M0S", b"PT1H0M0S"), "planning.xml", Calendar())
    with pytest.raises(ValueError, match="zero lag"):
        import_project_xml(xml.replace(b"<LinkLag>0", b"<LinkLag>20"), "planning.xml", Calendar())
    with pytest.raises(ValueError, match="entity declarations"):
        import_project_xml(b"<!DOCTYPE foo [<!ENTITY custom 'value'>]>" + xml, "planning.xml", Calendar())


def test_resource_overload_is_detected_without_changing_cpm_and_cleared_by_plan():
    from pharos.schedule_network import ResourceCapacity, RiskCase

    friday = date(2026, 12, 4)
    monday_shutdown = date(2026, 12, 7)
    tuesday = date(2026, 12, 8)
    resources = [ResourceCapacity(id="crew", units=2, source="Reviewed weekly roster")]
    tasks = [
        Activity(id="task-a", duration=1, source="BOQ A", resource_demand={"crew": 2}),
        Activity(id="task-b", duration=3, source="BOQ B", resource_demand={"crew": 1}),
        Activity(id="milestone", duration=0, source="Sourced milestone", resource_demand={"crew": 20}),
    ]
    offset = Change(activity="task-b", release=tuesday, source="Planner's staggered start")
    request = NetworkRequest(project_start=friday, calendar=Calendar(shutdowns={monday_shutdown}), activities=tasks,
        resources=resources, plans=[Plan(id="staggered", changes=[offset])],
        risk_cases=[RiskCase(id="overlap", probability="0.6", probability_source="Assumption"),
                    RiskCase(id="nonoverlap", probability="0.4", probability_source="Assumption", changes=[offset])])
    value = assess_network(request)
    before = value["baseline"]["resource_capacity"]
    assert value["baseline"]["finish_boundary"] == assess_network(request.model_copy(update={
        "resources": [], "activities": [a.model_copy(update={"resource_demand": {}}) for a in tasks],
    }))["baseline"]["finish_boundary"]
    assert before["status"] == "over_capacity"
    conflict, = before["conflicts"]
    assert (conflict["start"], conflict["end_boundary"], conflict["shortfall_units"]) == ("2026-12-04", "2026-12-08", 1)
    assert conflict["activity_ids_sample"] == ["task-a", "task-b"]
    assert before["resources"][0]["capacity_source"] == "Reviewed weekly roster"
    assert value["plans"][0]["resource_capacity"]["status"] == "within_declared_capacity"
    assert value["risk_distribution"]["resource_over_capacity_case_weight"] == 0.6


def test_resource_detection_rejects_unknowns_and_cannot_hide_truncated_overloads():
    from pharos.schedule_capacity import MAX_DETAILS
    from pharos.schedule_network import ResourceCapacity

    request = NetworkRequest(project_start=date(2026, 12, 7), activities=[
        Activity(id=f"task-{number}", duration=number + 1, source="Test scope", resource_demand={"crew": 1})
        for number in range(MAX_DETAILS + 3)
    ])
    with pytest.raises(ValueError, match="no capacity supplied"):
        assess_network(request)
    checked = assess_network(request.model_copy(update={
        "resources": [ResourceCapacity(id="crew", units=1, source="Test crew")],
    }))["baseline"]["resource_capacity"]
    assert checked["overloaded_intervals"] == MAX_DETAILS + 2
    assert len(checked["conflicts"]) == MAX_DETAILS
    assert checked["omitted_interval_details"] == 2
    assert checked["resources"][0]["peak_demand_units"] == MAX_DETAILS + 3


def test_resource_ids_cannot_be_silently_collapsed_during_validation():
    from pydantic import ValidationError
    from pharos.schedule_network import ResourceCapacity

    with pytest.raises(ValidationError, match="cannot repeat after trimming"):
        Activity(id="task", duration=1, source="Test", resource_demand={" crew": 1, "crew": 2})
    task = Activity(id="task", duration=1, source="Test", resource_demand={"crew": 1})
    request = NetworkRequest(project_start=date(2026, 12, 7), activities=[task], resources=[
        ResourceCapacity(id="crew", units=1, source="Roster A"),
        ResourceCapacity(id=" crew ", units=2, source="Roster B"),
    ])
    with pytest.raises(ValueError, match="Resource IDs must be unique"):
        assess_network(request)
