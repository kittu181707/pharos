import assert from "node:assert/strict";
import { rememberCaseSample, savedCaseSample } from "./src/sampleResume.ts";

const values = new Map();
const storage = () => ({
  setItem: (key, value) => values.set(key, value),
  getItem: key => values.get(key) ?? null,
});
const denied = () => { throw new Error("localStorage unavailable"); };
const harbor = "acceptance/harbor-transformer";
const cases = [{ id: harbor }, { id: "dev/base" }];

rememberCaseSample(storage, "case-a", harbor);
assert.equal(savedCaseSample(storage, "case-a", cases), harbor);
assert.equal(savedCaseSample(storage, "case-a", [{ id: "dev/base" }]), null);
assert.equal(savedCaseSample(storage, "case-b", cases), null);
rememberCaseSample(storage, "case-b", null);
assert.equal(savedCaseSample(storage, "case-b", cases), null);
assert.doesNotThrow(() => rememberCaseSample(denied, "case-c", harbor));
assert.equal(savedCaseSample(denied, "case-c", cases), null);
console.log("Saved sample revision context checks passed.");
