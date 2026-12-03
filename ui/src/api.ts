import type { CompareResult, Decision, PageText, Sample, SavedCase, SubmittalCheck } from "./types";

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
  bidSample: (): Promise<unknown> => fetch("/api/samples/commercial-bids").then(check),
  levelBids: (data: unknown): Promise<BidResult> => fetch("/api/tools/level-bids", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  vendorDiscoverySample: (): Promise<unknown> => fetch("/api/samples/vendor-discovery").then(check),
  discoverVendors: (data: unknown): Promise<VendorDiscoveryResult> => fetch("/api/tools/discover-vendors", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  vendorPrequalificationSample: (): Promise<unknown> => fetch("/api/samples/vendor-prequalification").then(check),
  prequalifyVendor: (data: unknown): Promise<VendorPrequalification> => fetch("/api/tools/prequalify-vendor", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  previewExpedite: (quote: PastedQuote): Promise<QuotePreview> => fetch("/api/tools/preview-expedite", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(quote),
  }).then(check),
  importExpedite: (id: string, quote: PastedQuote, version: number, asOf: string): Promise<Decision> =>
    fetch(`/api/cases/${encodeURIComponent(id)}/expedites`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ ...quote, expected_version: version, decision_as_of: asOf, reviewed_full_quote: true }),
    }).then(check),
  samples: (): Promise<Sample[]> => fetch("/api/samples").then(check),
  cases: (): Promise<SavedCase[]> => fetch("/api/cases").then(check),
  openCase: (id: string): Promise<{ decision: Decision }> => fetch(`/api/cases/${encodeURIComponent(id)}`).then(check),
  fromSample: (sampleId: string, caseId: string, target: string, facts: string): Promise<Decision> => {
    const f = new FormData();
    f.set("sample_id", sampleId);
    f.set("case_id", caseId);
    if (target !== "") f.set("recovery_target_weeks", target);
    if (facts.trim()) f.set("project_facts_json", facts);
    return fetch("/api/cases/from-sample", { method: "POST", body: f }).then(check);
  },
  applySampleRevision: (caseId: string, sampleId: string, label: string, expectedVersion: number): Promise<Decision> => {
    const f = new FormData();
    f.set("sample_id", sampleId);
    f.set("label", label);
    f.set("expected_version", String(expectedVersion));
    return fetch(`/api/cases/${caseId}/apply-sample-revision`, { method: "POST", body: f }).then(check);
  },
  upload: (files: { file: File; role: string; revision: string }[], target: string, facts: string): Promise<Decision> => {
    const f = new FormData();
    files.forEach((x) => f.append("files", x.file));
    f.set("roles", files.map((x) => x.role).join(","));
    f.set("revisions", files.map((x) => x.revision).join(","));
    if (target) f.set("recovery_target_weeks", target);
    if (facts.trim()) f.set("project_facts_json", facts);
    return fetch("/api/upload", { method: "POST", body: f }).then(check);
  },
  revise: (caseId: string, file: File, role: string, revision: string, expectedVersion: number): Promise<Decision> => {
    const f = new FormData();
    f.set("file", file);
    f.set("role", role);
    f.set("expected_version", String(expectedVersion));
    if (revision) f.set("revision", revision);
    return fetch(`/api/cases/${caseId}/revise`, { method: "POST", body: f }).then(check);
  },
  setTarget: (caseId: string, target: number, expectedVersion: number): Promise<Decision> =>
    fetch("/api/tools/decide", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ case_id: caseId, recovery_target_weeks: target, expected_version: expectedVersion }),
    }).then(check),
  submittal: (caseId: string): Promise<SubmittalCheck> =>
    fetch("/api/tools/check-submittal", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ case_id: caseId }) }).then(check),
  compare: (caseId: string): Promise<CompareResult> => fetch(`/api/cases/${caseId}/compare`).then(check),
  page: (caseId: string, sha: string, page: number): Promise<PageText> =>
    fetch(`/api/cases/${caseId}/page?sha=${sha}&page=${page}`).then(check),
  clarifications: (caseId: string): Promise<{ qkey: string; party: string; question: string; sent: boolean }[]> =>
    fetch(`/api/cases/${caseId}/clarifications`).then(check),
  setClarification: (caseId: string, question: string, party: string, sent: boolean) =>
    fetch(`/api/cases/${caseId}/clarifications`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question, party, sent }),
    }).then(check),
  version: (caseId: string, v: number): Promise<Decision> => fetch(`/api/cases/${encodeURIComponent(caseId)}/versions/${v}`).then(check),
};
