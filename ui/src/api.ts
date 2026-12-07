import type { CompareResult, Decision, Evidence, PageText, Sample, SavedCase, SubmittalCheck } from "./types";

async function check(r: Response) {
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const body = await r.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(msg);
  }
  return r.json();
}

// Vercel Functions do not share /tmp. These hints let a fresh instance rebuild
// the bundled sample before it answers a follow-up request. Local builds ignore them.
let demoSample = "";
let demoTarget = "";
function demoHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  if (demoSample) headers["X-Pharos-Sample"] = demoSample;
  if (demoTarget !== "") headers["X-Pharos-Target"] = demoTarget;
  return headers;
}
function req(input: RequestInfo | URL, init: RequestInit = {}) {
  return fetch(input, {
    ...init,
    headers: { ...(init.headers as Record<string, string> | undefined), ...demoHeaders() },
  });
}

export type BidEvidence = { document: string; page: number; quote: string };
export type BidReview = {
  bid: { vendor: string; currency: string; quoted_subtotal: string; subtotal_evidence: BidEvidence };
  rows: Record<string, { status: string; line?: { evidence: BidEvidence } | null; planning_plug?: string | null; plug_sources: BidEvidence[] }>;
  repriced_subtotal: string | null;
  planning_total: string | null;
  comparable_subtotal: string | null;
  holds: string[];
};
export type BidResult = { requirements: { id: string; item: string; evidence: BidEvidence }[]; reviews: BidReview[] };

export type PastedQuote = { source: string; line_id: string; text: string };
export type QuotePreview = {
  status: "ready_for_review" | "needs_data";
  citations: Record<string, { document: string; line: number; quote: string; sha256: string }>;
  issues: Record<string, string>;
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
  limitations: string[];
};

export type VendorClaim = { value: string; quote: string; source_url?: string | null; retrieved_at?: string | null };
export type VendorCandidate = {
  legal_name: string;
  website?: string | null;
  location: string;
  source_url?: string | null;
  retrieved_at?: string | null;
  matched_capabilities: VendorClaim[];
  matched_certifications: VendorClaim[];
  location_match: boolean;
  evidence_coverage?: number;
  score: number;
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
};
export type VendorDiscoveryResult = {
  status: "candidates_found" | "none_found" | "needs_data";
  request: { category: string };
  candidates: VendorCandidate[];
  excluded: { legal_name?: string | null; source_url?: string | null; reason: string }[];
  none_found: boolean;
  summary: string;
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
  limitations: string[];
  notice: string;
};
export type VendorCriterion = {
  key: string;
  label: string;
  status: "pass" | "flag" | "fail" | "needs_data";
  finding: string;
  evidence: { document: string; page?: number | null; quote: string }[];
  confidence: number;
};
export type VendorPrequalification = {
  vendor: string;
  packet_source: string;
  packet_sha256: string;
  as_of: string;
  status: "pass" | "pass_with_flags" | "fail" | "needs_data";
  criteria: VendorCriterion[];
  counts: Record<string, number>;
  summary: string;
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
  limitations: string[];
  notice: string;
};

export const api = {
  bidSample: (): Promise<unknown> => req("/api/samples/commercial-bids").then(check),
  levelBids: (data: unknown): Promise<BidResult> => req("/api/tools/level-bids", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  vendorDiscoverySample: (): Promise<unknown> => req("/api/samples/vendor-discovery").then(check),
  discoverVendors: (data: unknown): Promise<VendorDiscoveryResult> => req("/api/tools/discover-vendors", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  vendorPrequalificationSample: (): Promise<unknown> => req("/api/samples/vendor-prequalification").then(check),
  prequalifyVendor: (data: unknown): Promise<VendorPrequalification> => req("/api/tools/prequalify-vendor", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  previewExpedite: (quote: PastedQuote): Promise<QuotePreview> => req("/api/tools/preview-expedite", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(quote),
  }).then(check),
  importExpedite: (id: string, quote: PastedQuote, version: number, asOf: string): Promise<Decision> =>
    req(`/api/cases/${encodeURIComponent(id)}/expedites`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ ...quote, expected_version: version, decision_as_of: asOf, reviewed_full_quote: true }),
    }).then(check),
  samples: (): Promise<Sample[]> => req("/api/samples").then(check),
  cases: (): Promise<SavedCase[]> => req("/api/cases").then(check),
  openCase: (id: string): Promise<{ decision: Decision }> => {
    demoSample = "";
    demoTarget = "";
    return req(`/api/cases/${encodeURIComponent(id)}`).then(check);
  },
  fromSample: (sampleId: string, caseId: string, target: string, facts: string): Promise<Decision> => {
    demoSample = sampleId;
    demoTarget = target;
    const f = new FormData();
    f.set("sample_id", sampleId);
    f.set("case_id", caseId);
    if (target !== "") f.set("recovery_target_weeks", target);
    if (facts.trim()) f.set("project_facts_json", facts);
    return req("/api/cases/from-sample", { method: "POST", body: f }).then(check);
  },
  applySampleRevision: (caseId: string, sampleId: string, label: string, expectedVersion: number): Promise<Decision> => {
    demoSample = sampleId;
    const f = new FormData();
    f.set("sample_id", sampleId);
    f.set("label", label);
    f.set("expected_version", String(expectedVersion));
    return req(`/api/cases/${caseId}/apply-sample-revision`, { method: "POST", body: f }).then(check);
  },
  upload: (files: { file: File; role: string; revision: string }[], target: string, facts: string): Promise<Decision> => {
    demoSample = "";
    demoTarget = target;
    const f = new FormData();
    files.forEach((x) => f.append("files", x.file));
    f.set("roles", files.map((x) => x.role).join(","));
    f.set("revisions", files.map((x) => x.revision).join(","));
    if (target) f.set("recovery_target_weeks", target);
    if (facts.trim()) f.set("project_facts_json", facts);
    return req("/api/upload", { method: "POST", body: f }).then(check);
  },
  revise: (caseId: string, file: File, role: string, revision: string, expectedVersion: number): Promise<Decision> => {
    const f = new FormData();
    f.set("file", file);
    f.set("role", role);
    f.set("expected_version", String(expectedVersion));
    if (revision) f.set("revision", revision);
    return req(`/api/cases/${caseId}/revise`, { method: "POST", body: f }).then(check);
  },
  setTarget: (caseId: string, target: number, expectedVersion: number): Promise<Decision> => {
    demoTarget = String(target);
    return req("/api/tools/decide", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ case_id: caseId, recovery_target_weeks: target, expected_version: expectedVersion }),
    }).then(check);
  },
  submittal: (caseId: string): Promise<SubmittalCheck> =>
    req("/api/tools/check-submittal", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ case_id: caseId }) }).then(check),
  compare: (caseId: string): Promise<CompareResult> => req(`/api/cases/${caseId}/compare`).then(check),
  page: (caseId: string, ev: Evidence): Promise<PageText> => {
    const query = new URLSearchParams({
      sha: ev.sha256, page: String(ev.page), document: ev.document,
      role: ev.role, revision: ev.revision ?? "",
    });
    return req(`/api/cases/${encodeURIComponent(caseId)}/page?${query}`).then(check).then((source: PageText) => {
      if (source.document !== ev.document || source.role !== ev.role || source.page !== ev.page ||
          (source.revision ?? null) !== (ev.revision ?? null)) {
        throw new Error("The returned page does not match the citation identity.");
      }
      return source;
    });
  },
  clarifications: (caseId: string): Promise<{ qkey: string; party: string; question: string; sent: boolean }[]> =>
    req(`/api/cases/${caseId}/clarifications`).then(check),
  setClarification: (caseId: string, question: string, party: string, sent: boolean) =>
    req(`/api/cases/${caseId}/clarifications`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question, party, sent }),
    }).then(check),
  version: (caseId: string, v: number): Promise<Decision> => req(`/api/cases/${encodeURIComponent(caseId)}/versions/${v}`).then(check),
};
