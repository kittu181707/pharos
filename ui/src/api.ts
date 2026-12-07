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
export type AwardReason = { rank: number; summary: string; evidence: BidEvidence[] };
export type AwardFinding = {
  vendor: string;
  kind: string;
  severity: string;
  summary: string;
  evidence: BidEvidence[];
};
export type AwardRanking = {
  vendor: string;
  comparable_total: string | null;
  planning_total: string | null;
  completeness: string;
  holds_count: number;
};
export type AwardRecommendation = {
  decision: "award" | "no_award_until_resolved";
  headline: string;
  recommended_vendor: string | null;
  runner_up: string | null;
  runner_up_reason: string | null;
  no_award_conditions: string[];
  reasons: AwardReason[];
  ranking: AwardRanking[];
  findings: AwardFinding[];
  clarifications: Record<string, string[]>;
  currency: string;
  comparison_basis: string;
  cost_gap: string | null;
  uncertainty_band: string | null;
  needs_human: boolean;
  needs_human_reasons: string[];
  confidence: number;
  confidence_basis: string;
};
export type BidResult = {
  requirements: { id: string; item: string; evidence: BidEvidence }[];
  reviews: BidReview[];
  award?: AwardRecommendation | null;
};

export type PipelineSource = {
  document?: string;
  page?: number | null;
  quote?: string;
  source_url?: string;
  retrieved_at?: string;
  source?: string;
};

export type PipelineStepResult = {
  tool: string;
  derived_from: string[];
  status: string;
  confidence: number | null;
  needs_human: string[];
  latency_ms?: number;
  sources: PipelineSource[];
  output?: Record<string, unknown>;
};

export type PipelineRunResult = {
  scenario?: { id?: string; title?: string; target_weeks?: number; description?: string };
  thin_evidence?: boolean;
  steps: PipelineStepResult[];
  decision: {
    status?: string;
    vendor?: string;
    offered_model?: string;
    comparable_subtotal?: string | number | null;
    currency?: string;
    baseline_milestone_week?: number | null;
    proposed_milestone_week?: number | null;
    potential_recovery_weeks?: number | null;
    recovery_target_status?: string | null;
    confidence?: number;
    confidence_basis?: string;
    needs_human?: string[];
    limitations?: string[];
    sources?: PipelineSource[];
    [key: string]: unknown;
  };
  hold?: unknown;
};

export type PublicVendorCandidate = {
  rank?: number;
  legal_name: string;
  website?: string | null;
  wikidata_id?: string | null;
  region?: string[];
  region_match?: boolean;
  sources?: { url: string; kind: string; retrieved_at?: string | null }[];
  matched_capabilities: VendorClaim[];
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
};

export type PublicVendorDiscoveryResult = {
  status: string;
  summary: string;
  confidence: number;
  confidence_basis: string;
  notice?: string;
  needs_human: string[];
  candidates: PublicVendorCandidate[];
  excluded?: { legal_name?: string | null; source_url?: string | null; reason: string }[];
  mode?: string;
};

export type LeadTimeSampleAndResult = {
  status: string;
  estimate_days: number | null;
  interval_days: [number, number] | null;
  eligible_orders: number;
  category_median_days: number | null;
  fit: string | null;
  interval_target_coverage: number | null;
  interval_calibration_rows: number;
  interval_candidate_rows: number;
  interval_reason: string;
  confidence: number;
  confidence_basis: string;
  needs_human: string[];
  limitations: string[];
  calibration_source_records?: {
    order_id: string;
    source: string;
    order_date: string;
    outcome_observed_at: string;
    absolute_error_days: number;
  }[];
};

export type VideoTrackingResults = {
  hardware: string;
  clips: {
    id: string;
    filename: string;
    page_url: string;
    direct_url: string;
    license_name: string;
    license_url: string;
    author: string;
    download_date: string;
    file_size_bytes: number;
    sha256: string;
    duration_seconds: number;
    decode_backend: string;
    frame_count: number;
    elapsed_seconds: number;
    measured_fps: number;
    status: string;
    tracks: {
      track_id?: string;
      id?: string;
      label: string;
      first_timestamp?: number;
      last_timestamp?: number;
      first_timestamp_s?: number;
      last_timestamp_s?: number;
      frame_count: number;
    }[];
    findings: {
      kind?: string;
      severity?: string;
      timestamps?: string[];
      timestamp_s?: number;
      start_s?: number;
      end_s?: number;
      summary?: string;
      message?: string;
      reason?: string;
      label?: string;
    }[];
  }[];
};

export type ScmsOverall = {
  n: number;
  before_coverage: number;
  before_p50_mae_weeks: number;
  before_mean_width_weeks: number;
  after_coverage: number;
  after_p50_mae_weeks: number;
  after_mean_width_weeks: number;
  baseline_scheduled_mae_weeks: number;
};

export type LeadTimeScmsResults = {
  dataset: string;
  license: string;
  csv_sha256: string;
  eligible_shipments: number;
  holdout_start: string;
  evaluated_shipments: number;
  nominal_coverage: number;
  overall: ScmsOverall;
  by_product_group?: Record<string, ScmsOverall>;
  by_shipment_mode?: Record<string, ScmsOverall>;
};

export type ScoreboardSet = {
  name: string;
  source?: string;
  cases: number | null;
  passed: number | null;
  accuracy: number | null;
  citation_coverage?: number | null;
  false_approvals?: number | null;
  status: string;
  details?: Record<string, unknown>;
};

export type ScoreboardResults = {
  schema_version: number;
  ran_at_utc: string;
  mode: string;
  sets: ScoreboardSet[];
};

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
  pipelineSample: (): Promise<unknown> => req("/api/samples/pipeline").then(check),
  runPipeline: (data: unknown): Promise<PipelineRunResult> => req("/api/pipeline/run", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  discoverPublicVendorsRecorded: (data: { category: string; region?: string; limit?: number }): Promise<PublicVendorDiscoveryResult> =>
    req("/api/tools/discover-public-vendors-recorded", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
    }).then(check),
  leadTimeSample: (): Promise<unknown> => req("/api/samples/lead-time").then(check),
  forecastLeadTime: (data: unknown): Promise<LeadTimeSampleAndResult> => req("/api/tools/forecast-lead-time", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  }).then(check),
  videoTrackingResults: (): Promise<VideoTrackingResults> => req("/api/results/video-tracking").then(check),
  leadTimeScmsResults: (): Promise<LeadTimeScmsResults> => req("/api/results/lead-time-scms").then(check),
  scoreboardResults: (): Promise<ScoreboardResults> => req("/api/results/scoreboard").then(check),
};
