"""Comprehensive tests for schedule import, simulation/Monte Carlo, empirical forecasting, and extended LD exposure."""

from __future__ import annotations

import random
from datetime import date
from time import perf_counter

import pytest

from pharos.exposure import add_delay_exposure
from pharos.forecasting import (
    DeliveryRecord,
    ForecastQuery,
    detect_supplier_drift,
    evaluate_forecast_vs_baseline,
    forecast_lead_time,
)
from pharos.schedule_import import parse_msp_xml, parse_p6_xer
from pharos.schedule_sim import (
    DurationDist,
    ResourceCapacity,
    ScheduleEvent,
    ShipmentLot,
    SimTask,
    TaskDependency,
    recalculate_on_event,
    run_monte_carlo,
    schedule_deterministic,
    sim_tasks_from_normalized,
)


SAMPLE_XER = """ERMHDR\t20.12\t2026-01-01\tProject\tpharos
%T\tPROJECT
%F\tproj_id\tproj_short_name\tplan_start_date\tlast_recalc_date
%R\t100\tSUBSTATION-A\t2026-01-05 08:00\t2026-01-05 08:00
%T\tCALENDAR
%F\tclndr_id\tclndr_name\tday_hr_cnt\tclndr_data
%R\t1\tStandard 5d\t8\t(0||2()(0||s|08:00|f|17:00))(0||3()(0||s|08:00|f|17:00))(0||4()(0||s|08:00|f|17:00))(0||5()(0||s|08:00|f|17:00))(0||6()(0||s|08:00|f|17:00))
%T\tTASK
%F\ttask_id\tproj_id\twbs_id\tclndr_id\ttask_code\ttask_name\ttask_type\ttarget_drtn_hr_cnt\tearly_start_date\tearly_end_date\ttotal_float_hr_cnt\tphys_complete_pct
%R\t10\t100\tW1\t1\tA100\tSwitchgear Fabrication\tTT_Task\t80\t2026-01-05 08:00\t2026-01-16 17:00\t0\t50
%R\t20\t100\tW1\t1\tA200\tSite Installation\tTT_Task\t40\t2026-01-19 08:00\t2026-01-23 17:00\t0\t0
%R\t30\t100\tW1\t1\tM100\tEnergization\tTT_FinMile\t0\t2026-01-23 17:00\t2026-01-23 17:00\t0\t0
%T\tTASKPRED
%F\ttask_pred_id\ttask_id\tpred_task_id\tpred_type\tlag_hr_cnt
%R\t1\t20\t10\tPR_FS\t0
%R\t2\t30\t20\tPR_FS\t8
%T\tTASKRSRC
%F\ttask_id\trsrc_id
%R\t20\tCRANE-1
%E
"""

SAMPLE_MSP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Project xmlns="http://schemas.microsoft.com/project">
  <Title>Switchgear Upgrade</Title>
  <StartDate>2026-02-02T08:00:00</StartDate>
  <MinutesPerDay>480</MinutesPerDay>
  <Calendars>
    <Calendar>
      <UID>1</UID>
      <Name>5-Day Workweek</Name>
      <WeekDays>
        <WeekDay><DayType>1</DayType><DayWorking>0</DayWorking></WeekDay>
        <WeekDay><DayType>7</DayType><DayWorking>0</DayWorking></WeekDay>
      </WeekDays>
      <Exceptions>
        <Exception>
          <DayWorking>0</DayWorking>
          <TimePeriod><FromDate>2026-02-16T00:00:00</FromDate></TimePeriod>
        </Exception>
      </Exceptions>
    </Calendar>
  </Calendars>
  <Tasks>
    <Task><UID>0</UID><ID>0</ID><Name>Project Summary</Name><Summary>1</Summary></Task>
    <Task>
      <UID>1</UID><ID>1</ID><Name>Transformer Delivery</Name><WBS>1.1</WBS>
      <CalendarUID>1</CalendarUID><Duration>PT80H0M0S</Duration>
      <Start>2026-02-02T08:00:00</Start><Finish>2026-02-13T17:00:00</Finish>
      <Milestone>0</Milestone><Critical>1</Critical><TotalSlack>0</TotalSlack>
    </Task>
    <Task>
      <UID>2</UID><ID>2</ID><Name>Rigging &amp; Set</Name><WBS>1.2</WBS>
      <CalendarUID>1</CalendarUID><Duration>PT40H0M0S</Duration>
      <Start>2026-02-16T08:00:00</Start><Finish>2026-02-20T17:00:00</Finish>
      <Milestone>0</Milestone><Critical>1</Critical><TotalSlack>0</TotalSlack>
      <PredecessorLink><PredecessorUID>1</PredecessorUID><Type>1</Type><LinkLag>4800</LinkLag></PredecessorLink>
    </Task>
    <Task>
      <UID>3</UID><ID>3</ID><Name>Ready for Energization</Name><WBS>1.3</WBS>
      <CalendarUID>1</CalendarUID><Duration>PT0H0M0S</Duration>
      <Start>2026-02-20T17:00:00</Start><Finish>2026-02-20T17:00:00</Finish>
      <Milestone>1</Milestone><Critical>1</Critical><TotalSlack>0</TotalSlack>
      <PredecessorLink><PredecessorUID>2</PredecessorUID><Type>1</Type><LinkLag>0</LinkLag></PredecessorLink>
    </Task>
  </Tasks>
  <Assignments>
    <Assignment><TaskUID>2</TaskUID><ResourceUID>99</ResourceUID></Assignment>
  </Assignments>
</Project>
"""


def test_p6_xer_and_msp_xml_importers_and_calendars():
    p6 = parse_p6_xer(SAMPLE_XER)
    assert p6.source_format == "p6_xer"
    assert p6.project_name == "SUBSTATION-A"
    assert len(p6.items) == 3
    assert len(p6.dependencies) == 2
    assert p6.dependencies[0].predecessor_id == "10"
    assert p6.dependencies[0].successor_id == "20"
    assert p6.dependencies[1].lag_days == 1.0
    assert len(p6.milestones) == 1
    assert p6.milestones[0].name == "Energization"
    assert p6.items[1].resource_ids == ["CRANE-1"]
    po_lines = p6.to_po_lines()
    assert len(po_lines) == 2

    msp = parse_msp_xml(SAMPLE_MSP_XML)
    assert msp.source_format == "msp_xml"
    assert msp.project_name == "Switchgear Upgrade"
    assert len(msp.items) == 3
    assert len(msp.dependencies) == 2
    assert msp.dependencies[0].rel_type == "FS"
    assert msp.dependencies[0].lag_days == 1.0
    cal = msp.calendars["1"]
    assert not cal.is_working_day(date(2026, 2, 16))  # Holiday exception
    assert not cal.is_working_day(date(2026, 2, 14))  # Saturday
    assert cal.add_working_days(date(2026, 2, 13), 1) == date(2026, 2, 17)  # Skips Sat, Sun, Mon holiday
    assert len(msp.milestones) == 1

    # Bridge into schedule_sim
    sim_tasks = sim_tasks_from_normalized(msp)
    det = schedule_deterministic(sim_tasks)
    assert det.completion_week > 0
    assert "3" in det.milestone_weeks


def test_resource_capacity_leveling_and_shared_mfg_logistics():
    # Two parallel 4-week installations sharing 1 crane -> leveled to 8 weeks
    tasks = [
        SimTask(task_id="A", duration_weeks=4.0, resource_requirements={"crane_1": 1}),
        SimTask(task_id="B", duration_weeks=4.0, resource_requirements={"crane_1": 1}),
        SimTask(task_id="M1", duration_weeks=0.0, predecessors=["A", "B"], is_milestone=True),
    ]
    res_1 = schedule_deterministic(tasks, resources=[ResourceCapacity(resource_id="crane_1", capacity=1, kind="installation")])
    assert res_1.completion_week == 8.0
    assert res_1.resource_peak_usage["crane_1"] == 1
    assert res_1.tasks["B"].delayed_by_resource is True

    # With 2 cranes, both run concurrently in 4 weeks
    res_2 = schedule_deterministic(tasks, resources=[ResourceCapacity(resource_id="crane_1", capacity=2, kind="installation")])
    assert res_2.completion_week == 4.0

    # Shared manufacturing & logistics groups serialize tasks in those groups
    shared_tasks = [
        SimTask(task_id="PO1", duration_weeks=3.0, mfg_group="bay_1"),
        SimTask(task_id="PO2", duration_weeks=3.0, mfg_group="bay_1"),
        SimTask(task_id="SHIP1", duration_weeks=2.0, predecessors=["PO1"], logistics_group="heavy_haul"),
        SimTask(task_id="SHIP2", duration_weeks=2.0, predecessors=["PO2"], logistics_group="heavy_haul"),
    ]
    shared_res = schedule_deterministic(shared_tasks)
    assert shared_res.tasks["PO2"].start_week == 3.0
    assert shared_res.tasks["SHIP2"].start_week >= 5.0
    assert shared_res.completion_week == 8.0


def test_split_shipments_and_staged_installation():
    # Single shipment: wait until week 10, then 4 weeks install = week 14
    single = [
        SimTask(task_id="SWGR", earliest_start_week=10.0, duration_weeks=4.0, is_milestone=True),
    ]
    # Split into 2 lots: Lot 1 ready week 6 (2w install -> 8), Lot 2 ready week 10 (2w install -> 12)
    split = [
        SimTask(
            task_id="SWGR",
            is_milestone=True,
            split_lots=[
                ShipmentLot(lot_id="L1", quantity_fraction=0.5, ready_week=6.0, install_duration_weeks=2.0),
                ShipmentLot(lot_id="L2", quantity_fraction=0.5, ready_week=10.0, install_duration_weeks=2.0),
            ],
        )
    ]
    r_single = schedule_deterministic(single)
    r_split = schedule_deterministic(split)
    assert r_single.completion_week == 14.0
    assert r_split.completion_week == 12.0


def test_monte_carlo_pert_triangular_empirical_percentiles():
    tasks = [
        SimTask(
            task_id="FAB",
            duration_dist=DurationDist(kind="pert", optimistic=6.0, mode=8.0, pessimistic=14.0),
        ),
        SimTask(
            task_id="TRANSIT",
            predecessors=["FAB"],
            duration_dist=DurationDist(kind="triangular", optimistic=1.0, mode=2.0, pessimistic=4.0),
        ),
        SimTask(
            task_id="SITE",
            dependencies=[TaskDependency(predecessor_id="TRANSIT", rel_type="FS", lag_weeks=0.5)],
            duration_dist=DurationDist(kind="empirical", samples=[2.0, 2.5, 3.0, 4.0]),
        ),
        SimTask(task_id="ENERGIZE", predecessors=["SITE"], duration_weeks=0.0, is_milestone=True),
    ]
    mc = run_monte_carlo(tasks, n_simulations=400, seed=123, deadline_week=18.0)
    c = mc.completion
    assert c.p10 <= c.p50 <= c.p80 <= c.p90 <= c.p95
    assert "ENERGIZE" in mc.milestones
    assert mc.prob_on_time is not None and 0.0 <= mc.prob_on_time <= 1.0
    assert mc.criticality_index.get("ENERGIZE", 0.0) > 0.9


def test_event_triggered_recalculation_and_recovery():
    tasks = [
        SimTask(task_id="XFMR", duration_weeks=10.0),
        SimTask(task_id="INSTALL", predecessors=["XFMR"], duration_weeks=4.0, resource_requirements={"crane": 1}),
        SimTask(task_id="COD", predecessors=["INSTALL"], duration_weeks=0.0, is_milestone=True),
    ]
    resources = [ResourceCapacity(resource_id="crane", capacity=1)]
    events = [ScheduleEvent(event_type="supplier_delay", target_id="XFMR", delta_weeks=4.0, description="Core steel delay")]
    recovery = {
        "expedite_xfmr": [ScheduleEvent(event_type="expedite", target_id="XFMR", delta_weeks=-3.0, description="Air/expedite")],
        "split_install": [ScheduleEvent(event_type="expedite", target_id="INSTALL", delta_weeks=-1.5, description="2nd shift")],
    }
    res = recalculate_on_event(tasks, events, resources=resources, deadline_week=15.0, recovery_options=recovery)
    assert res.baseline_completion_week == 14.0
    assert res.impacted_completion_week == 18.0
    assert res.slip_weeks == 4.0
    assert res.best_recovery_plan_id == "expedite_xfmr"
    assert res.recovery_plans[0].completion_week == 15.0
    assert res.recovery_plans[0].meets_deadline is True


def test_5000_po_line_performance_benchmark():
    n_lines = 5000
    tasks = [
        SimTask(
            task_id=f"PO-{i}",
            duration_dist=DurationDist(kind="pert", optimistic=4.0, mode=6.0, pessimistic=10.0),
            predecessors=[f"PO-{i - 1}"] if i % 10 != 0 else [],
        )
        for i in range(n_lines)
    ]
    t0 = perf_counter()
    det = schedule_deterministic(tasks)
    # Release work budget caps tasks x simulations at 200,000 (draft used 100 simulations).
    mc = run_monte_carlo(tasks, n_simulations=40, seed=7)
    elapsed = perf_counter() - t0
    assert len(det.tasks) == n_lines
    assert mc.completion.p50 > 0
    assert elapsed < 10.0, f"5,000-line benchmark took too long: {elapsed:.2f}s"


def _synthetic_delivery_records(n: int = 80, seed: int = 42) -> list[DeliveryRecord]:
    rng = random.Random(seed)
    records: list[DeliveryRecord] = []
    for i in range(n):
        sup = "SUP-A" if i % 2 == 0 else "SUP-B"
        quoted = 10.0 if sup == "SUP-A" else 14.0
        month = (i % 12) + 1
        cap = 0.70 if i % 4 != 0 else 0.95
        regime = "tight" if i % 5 == 0 else "normal"
        # True data-generating slip
        base_slip = 1.22 if sup == "SUP-A" else 1.12
        if regime == "tight":
            base_slip *= 1.10
        if cap > 0.80:
            base_slip += 0.5 * (cap - 0.80)
        if month in (11, 12):
            base_slip *= 1.06
        noise = rng.gauss(0.0, 0.45)
        actual = max(2.0, quoted * base_slip + noise)
        records.append(
            DeliveryRecord(
                record_id=f"REC-{i}",
                supplier_id=sup,
                quoted_weeks=quoted,
                actual_weeks=round(actual, 2),
                order_week=i,
                month=month,
                capacity_utilization=cap,
                regime=regime,
            )
        )
    return records


def test_empirical_forecasting_coverage_regime_capacity_and_benchmark():
    records = _synthetic_delivery_records(n=80, seed=42)
    q_normal = ForecastQuery(supplier_id="SUP-A", quoted_weeks=10.0, current_week=81, month=6, capacity_utilization=0.70, regime="normal")
    q_stressed = ForecastQuery(supplier_id="SUP-A", quoted_weeks=10.0, current_week=81, month=12, capacity_utilization=0.95, regime="disrupted", correlation_rho=0.6)

    fc_norm = forecast_lead_time(records, q_normal, nominal_coverage=0.90)
    fc_stress = forecast_lead_time(records, q_stressed, nominal_coverage=0.90)
    assert fc_stress.point_forecast_weeks > fc_norm.point_forecast_weeks
    assert fc_stress.upper_weeks - fc_stress.point_forecast_weeks > fc_norm.upper_weeks - fc_norm.point_forecast_weeks
    assert fc_stress.correlation_buffer_weeks > 0

    bench = evaluate_forecast_vs_baseline(records, nominal_coverage=0.90, min_train=20)
    assert bench.n_evaluated == 60
    assert bench.model_mae < bench.baseline_mae
    assert bench.mae_improvement_pct > 20.0
    assert bench.model_coverage >= 0.80
    assert bench.model_coverage > bench.baseline_coverage


def test_supplier_drift_monitoring():
    records: list[DeliveryRecord] = []
    for i in range(20):
        slip = 1.05 if i < 12 else 1.38
        records.append(
            DeliveryRecord(
                record_id=f"D-{i}",
                supplier_id="SUP-DRIFT",
                quoted_weeks=10.0,
                actual_weeks=10.0 * slip + (0.1 if i % 2 else -0.1),
                order_week=i * 2,
            )
        )
    report = detect_supplier_drift(records, supplier_id="SUP-DRIFT", recent_window=8)
    assert report.status == "deteriorating"
    assert report.shift_pct is not None and report.shift_pct > 20.0
    assert report.z_score is not None and report.z_score > 1.5


def test_exposure_capped_tiered_milestone_and_cost_ranges():
    # 1. Capped weekly LD
    capped_term = {
        "basis": "capped_per_late_week",
        "milestone": "Energization",
        "due_week": 80,
        "amount": 20000,
        "cap_amount": 50000,
        "currency": "USD",
        "source": "Contract Sec 9.1",
    }
    opts = [{"id": "opt1", "recovery_weeks_best": 4, "recovery_weeks_conservative": 2,
             "incremental_cost": {"low": 15000, "high": 25000, "currency": "USD", "source": "Quote Q2"}}]
    # Baseline completion = 85 -> 5 late weeks -> uncapped 100k, capped at 50k
    # Best recovery 4w -> completion 81 -> 1 late week -> 20k LD -> gross avoided = 30k
    add_delay_exposure(opts, capped_term, "Energization", baseline_completion=85, duration_known=True)
    exp = opts[0]["delay_exposure"]
    assert exp["status"] == "conditional_scenario"
    assert exp["baseline_ld_amount"] == 50000.0
    assert exp["best"]["gross_avoided"] == 30000.0
    # Release withholds a point net benefit when only a sourced cost range is given (honest ranges).
    assert exp["best"]["net_benefit"] is None
    assert exp["best"]["net_benefit_range"] == [5000.0, 15000.0]

    # 2. Tiered weekly LD: weeks 1-2 @ 10k, weeks 3+ @ 25k
    tiered_term = {
        "basis": "tiered_per_late_week",
        "milestone": "Energization",
        "due_week": 80,
        "tiers": [
            {"up_to_late_weeks": 2, "amount": 10000},
            {"up_to_late_weeks": None, "amount": 25000},
        ],
        "currency": "USD",
        "source": "Contract Sec 9.2",
    }
    opts2 = [{"id": "opt2", "recovery_weeks_best": 2, "recovery_weeks_conservative": 0, "incremental_cost": None}]
    # Baseline = 84 -> 4 late weeks -> 2*10k + 2*25k = 70k
    # Best = 82 -> 2 late weeks -> 2*10k = 20k -> gross avoided = 50k
    add_delay_exposure(opts2, tiered_term, "Energization", baseline_completion=84, duration_known=True)
    assert opts2[0]["delay_exposure"]["baseline_ld_amount"] == 70000.0
    assert opts2[0]["delay_exposure"]["best"]["gross_avoided"] == 50000.0

    # 3. Milestone-specific LD schedule
    ms_term = {
        "basis": "milestone_schedule",
        "milestones": [
            {"milestone": "Delivery", "due_week": 70, "amount": 5000},
            {"milestone": "Energization", "due_week": 80, "amount": 30000, "cap_amount": 90000},
        ],
        "currency": "USD",
        "source": "Contract Annex B",
    }
    opts3 = [{"id": "opt3", "recovery_weeks_best": 2, "recovery_weeks_conservative": 1, "incremental_cost": None}]
    add_delay_exposure(opts3, ms_term, "Energization", baseline_completion=83, duration_known=True)
    assert opts3[0]["delay_exposure"]["baseline_ld_amount"] == 90000.0
    assert opts3[0]["delay_exposure"]["best"]["gross_avoided"] == 60000.0
