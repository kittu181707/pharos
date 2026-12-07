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
