export interface Evidence {
  document: string;
  role: string;
  revision?: string | null;
  sha256: string;
  page: number;
  quote: string;
  verified: boolean;
}
export interface FollowUp {
  kind: "vendor" | "engineer" | "readable_copy" | "route" | "none";
  question?: string | null;
}
export type Label = "conclusive" | "cleared" | "needs_engineer" | "not_stated" | "could_not_read";
export interface Finding {
  key: string;
  topic: string;
  label: Label;
  title: string;
  summary: string;
  constraint?: { name: string; value: unknown; unit?: string } | null;
  requirement_evidence: Evidence[];
  supplier_evidence: Evidence[];
  formula?: string | null;
  computed: Record<string, unknown>;
  scope_note?: string | null;
  follow_up: FollowUp;
  confidence: number;
}
export interface Milestone {
  name: string;
  baseline_week?: number | null;
  alternate_week_best?: number | null;
  alternate_week_conservative?: number | null;
  max_recoverable_weeks?: number | null;
  conservative_recoverable_weeks?: number | null;
  weeks_earlier_alternate_ships?: number | null;
  controlling_item_baseline?: string | null;
  controlling_item_alternate?: string | null;
}
export interface Requirement {
  item: string;
  currently_week?: number | null;
  must_be_ready_by_week: number;
  owner?: string | null;
}
export interface BuyerSnapshot {
  target_weeks?: number | null;
  action: string;
  option?: string | null;
  price?: { amount: number; currency: string; sources: string[] } | null;
  handoff_week_best?: number | null;
  handoff_week_conservative?: number | null;
  next_call?: { party: string; why: string } | null;
}
export interface Diff {
  from_version: number;
  to_version: number;
  changed: { key: string; title: string; from: string; to: string }[];
  updated: { key: string; title: string; label: string; note: string }[];
  still_open: string[];
  unchanged_settled: string[];
  new: string[];
  removed: string[];
  milestone_moved: boolean;
  answer_before?: string | null;
  answer_after?: string | null;
  max_recoverable_before?: number | null;
  max_recoverable_after?: number | null;
  buyer_before?: BuyerSnapshot | null;
  buyer_after?: BuyerSnapshot | null;
}
export interface DocRef {
  role: string;
  name: string;
  revision?: string | null;
  sha256: string;
  pages: number;
  unreadable_pages: number[];
  ocr_review_pages?: number[];
}
export type PlanFit = "not_set" | "needs_data" | "not_met" | "conditional" | "met";
export interface PlanAssessment {
  option_id: string;
  description: string;
  hard_deadline_week?: number | null;
  hard_deadline_source?: string | null;
  requested_recovery_weeks?: number | null;
  handoff_week_best?: number | null;
  handoff_week_conservative?: number | null;
  recovery_weeks_best?: number | null;
  recovery_weeks_conservative?: number | null;
  hard_deadline_status: PlanFit;
  requested_target_status: PlanFit;
  hard_deadline_slack_weeks?: number | null;
  conditions: string[];
  line_actions: {
    line_id: string;
    name: string;
    ready_week?: number | null;
    hard_deadline_margin_weeks?: number | null;
    recovery_target_margin_weeks?: number | null;
    owner?: string | null;
    instruction: string;
  }[];
  next_call?: { party: string; why: string } | null;
}

export interface Decision {
  meta?: { latency_ms: number; model_calls: number; models_used: string[]; tokens: number | null; cost_usd: number | null; guardrail_log?: Record<string, number> } | null;
  case_id: string;
  version: number;
  target_weeks?: number | null;
  answer: "yes" | "only_if" | "no_not_alone" | "no" | "needs_data" | "no_target";
  headline: string;
  schedule_answer?: PlanFit | null;
  buyer_plan_id?: string | null;
  substitute_headline?: string | null;
  baseline_plan?: PlanAssessment | null;
  substitute_plan?: PlanAssessment | null;
  best_schedule_plan?: PlanAssessment | null;
  milestone?: Milestone | null;
  conditions: string[];
  requirements_to_hit_target: Requirement[];
  next_call?: { party: string; why: string } | null;
  settled: string[];
  open: string[];
  costs: { item: string; amount: number; currency: string; source: string }[];
  cost_note: string;
  findings: Finding[];
  vendor_questions: string[];
  engineer_questions: string[];
  readable_copy_requests: string[];
  missing_project_facts: string[];
  confidence: number;
  documents: DocRef[];
  evidence_score_basis?: string | null;
  diff?: Diff | null;
  options?: RecoveryOption[];
  ranking?: RankedLine[];
  recommendation?: string | null;
  recommended_option_id?: string | null;
  stage_path?: { weeks_after_handoff: number; critical_stage_ids: string[]; stages: {
    id: string; start_offset_weeks: number; finish_offset_weeks: number; float_weeks: number; source: string;
  }[] } | null;
  buyer_action?: string | null;
  history: { version: number; created: string; answer: string; max_recoverable?: number | null }[];
  notice: string;
}

export interface SavedCase {
  id: string;
  title?: string | null;
  version: number | null;
}
export interface FieldValue {
  field: string;
  status: "documented" | "not_stated" | "could_not_read" | "conflicting";
  value: unknown;
  unit?: string | null;
  evidence: Evidence[];
  confidence: number;
  notes: string[];
  detail?: { review_candidate?: { value: unknown; unit?: string | null; evidence: Evidence } } | null;
}
export interface FieldComparison {
  field: string;
  label: string;
  spec: FieldValue;
  original: FieldValue;
  alternate: FieldValue;
  changed_vs_original?: boolean | null;
  deviates_from_spec?: boolean | null;
}
export interface CompareResult {
  equipment_type: string;
  fields: FieldComparison[];
  differences: { field: string; label: string; kind: string; from_value: unknown; to_value: unknown; unit?: string | null }[];
  supplier_gaps: { field: string; label: string; status: string; reason: string }[];
  summary: string;
  documents: DocRef[];
}
export interface Sample {
  id: string;
  set: string;
  name: string;
  title: string;
  recovery_target_weeks?: number | null;
  documents: string[];
  revisions: string[];
}
export interface PageText {
  document: string;
  role: string;
  revision?: string | null;
  page: number;
  status: string;
  reason?: string | null;
  text: string;
  ocr_text?: string | null;
  ocr_review_candidates?: { field: string; label: string; value: unknown; unit?: string | null; quotes: string[] }[];
}

export interface RecoveryOption {
  eligible_for_recommendation?: boolean;
  delay_exposure?: {
    status: "conditional_scenario" | "needs_data"; reason: string;
    term?: { currency: string; source: string; milestone: string; due_week: number };
    best?: ExposureBound; conservative?: ExposureBound;
  };
  id: string;
  type: string;
  description: string;
  line?: string;
  ready_week?: number | null;
  handoff_week_best?: number | null;
  handoff_week_conservative?: number | null;
  recovery_weeks_best?: number | null;
  recovery_weeks_conservative?: number | null;
  target_status?: string;
  meets_target?: boolean;
  conditions: string[];
  incremental_cost?: { amount: number; currency: string; sources: string[] } | null;
  cost_note?: string;
  owner?: string | null;
  next_action?: string;
  scope_reviews?: {
    quote_id: string;
    base_price?: { amount: number; currency: string; source: string } | null;
    incremental_cost?: number | null;
    currency?: string | null;
    findings: {
      requirement: { id: string; item: string; source: string };
      offer?: { source: string; add_on?: { price: { amount: number; currency: string; source: string } } | null } | null;
      status: string;
      issue?: string | null;
    }[];
  }[];
}
interface ExposureBound {
  gross_avoided: number; net_benefit: number | null; roi_percent: number | null;
}
export interface RankedLine {
  line_id: string;
  name: string;
  ready_week?: number | null;
  float_to_handoff_weeks?: number | null;
  margin_to_deadline_weeks?: number | null;
  action: string;
  owner?: string | null;
}
export interface RequirementCheck {
  field: string;
  label: string;
  requirement?: unknown;
  submittal_value?: unknown;
  basis?: string;
  verdict: "complies" | "deviates" | "missing" | "unreadable" | "conflicting" | "needs_review";
  requirement_evidence: Evidence[];
  submittal_evidence: Evidence[];
  notes: string[];
  searched?: { document: string; looking_for: string; readable_pages: number[]; unreadable_pages: number[] } | null;
}
export interface SubmittalCheck {
  summary: string;
  counts: Record<string, number>;
  requirements: RequirementCheck[];
  table_warnings: string[];
}
