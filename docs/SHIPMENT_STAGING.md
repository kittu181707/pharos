# Split deliveries and staged installation

Run the reviewed shipment scenario locally (no supplier or scheduler
connection is made):

```sh
uv run --locked python -m pharos.shipment_staging buyer-reviewed.json
```

Supply `project_start`, optional `calendar`, and three explicit lists:

- `order_lines`: id, unit, positive whole ordered quantity, and PO source.
- `shipments`: id, line_id, the exact same unit, quantity and arrival
  (each explicitly null if unknown), status (`stated`, `conditional`, or
  `withdrawn`), and a source identifying the reviewed statement. A
  withdrawn shipment must have no active arrival date.
- `stages`: id, source, duration in working days, optional finish-to-start
  predecessor stage IDs, and allocations. Each allocation gives one
  shipment_id, a positive whole quantity consumed at that stage, and a
  source such as a reviewed temporary-work or installation takeoff.

For example, an order for five switchgear sections can reference two
separate shipments of two and three sections. Allocate the first shipment
to the first install stage and the second shipment to the remaining stage.
The first stage may start early; the second starts only after its own
shipment arrival and its predecessors finish. The shared project calendar
can move a start past a nonworking day. Add an explicit commissioning
stage requiring both install stages if it belongs in the handoff.

Any allocated shipment with a conditional or withdrawn status, unknown
quantity, or unknown arrival blocks its stage and dependent stages, while
the independent ready subgraph remains visible. The report distinguishes
ordered, allocated, and scheduled-install quantities. It produces no
whole-order handoff date unless every ordered unit is explicitly allocated
to a schedulable stage and every submitted stage is ready. Duplicate IDs,
cycles, wrong units, over-order shipment quantities and cross-stage
double-allocations are errors, not best-effort results. Allocation across
stages is allowed if the combined amount is within the reviewed shipment
and order quantities.

A result is a deterministic what-if, not a procurement or delivery
commitment. The local adapter handles whole, exact-unit quantities, a
single project calendar and explicit finish-to-start dependencies. It
does not infer quantities from messages, replace a withdrawal with a
superseded date, convert units, verify shipper claims, level crew capacity,
or update any production or enterprise schedule.
