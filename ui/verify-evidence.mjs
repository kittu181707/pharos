import assert from "node:assert/strict";
import { api } from "./src/api.ts";

const base = {
  document: "vendor + revised.pdf", role: "alternate", revision: "B",
  page: 2, sha256: "a".repeat(64), quote: "example", verified: true,
};
let reply;
let request;
const original = globalThis.fetch;
globalThis.fetch = async (input) => {
  request = new URL(input, "http://localhost");
  return new Response(JSON.stringify(reply), { status: 200 });
};
try {
  reply = { document: base.document, role: base.role, revision: "B", page: 2 };
  assert.equal((await api.page("reference-case", base)).revision, "B");
  assert.equal(request.searchParams.get("document"), base.document);
  assert.equal(request.searchParams.get("role"), "alternate");
  assert.equal(request.searchParams.get("revision"), "B");

  reply = { ...reply, revision: "A" };
  await assert.rejects(api.page("reference-case", base), /does not match the citation identity/);

  reply = { ...reply, revision: null };
  await api.page("reference-case", { ...base, revision: null });
  assert.equal(request.searchParams.get("revision"), "");
} finally {
  globalThis.fetch = original;
}
console.log("Workbench evidence identity checks passed.");
