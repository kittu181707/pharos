import assert from "node:assert/strict";
import { baselineHandoffMetric } from "./src/decisionMetrics.ts";

assert.deepEqual(baselineHandoffMetric(73), { label: "Baseline handoff week", value: 73 });
assert.equal(baselineHandoffMetric(0).value, 0);
assert.equal(baselineHandoffMetric(null).value, "—");
assert.equal(baselineHandoffMetric(undefined).value, "—");
console.log("Baseline handoff metric checks passed.");
