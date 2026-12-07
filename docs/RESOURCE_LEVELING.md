# Optional resource leveling

Offline Python operation: construct `pharos.schedule_leveling.LevelingRequest`
from the same activity, calendar, and capacity records used by the network
scheduler, then call `level_resources(request)`. The same bounded operation is available as `python -m pharos.procurement_planning level-resources INPUT.json` and `POST /api/planning/level-resources`; it does not add a registered MCP tool. Use the fixed `resource-leveling` operation in the [local durable job CLI](SQLITE_OPERATIONS.md) to checkpoint a bounded planning request. It does not change CPM dates,
float, criticality, or capacity findings in the original assessment.

This serial heuristic considers activities in lexical topological order and
places each in the earliest contiguous sequence of project workdays that
satisfies releases, finish-to-start precedence and all declared resource
capacities. Activities occupy their full demand every workday from start up to
(but not including) the finish boundary; milestones occupy no capacity.
Weekends and shutdown days are skipped according to the one shared calendar.
Resources renew each working day. The result is a feasible candidate, not an
optimal plan, confidence statement, or delivery commitment. The lower bound
is the larger of resource-free CPM and the largest per-resource minimum total
workdays (total unit-days divided by capacity, rounded up). A positive
heuristic gap is not proof that this much schedule can be recovered.

Unknown resources, cycles, and unsupported fields are invalid input. No
alternative or risk case is accepted by this operation. A positive-duration
task demanding more than its resource's full capacity yields
`impossible_declared_demand`; a budget limit yields `not_scheduled` without
partial dates or a claim of infeasibility. Limits include 2,000 activities,
50,000 edges, 100 resources, 10,000 working-day indices to the final boundary,
80,000 calendar days and 2 million capacity checks. There is no shift-level,
multi-calendar, variable-capacity, or split-task optimization. This operation
has not been independently validated by a professional planner.
