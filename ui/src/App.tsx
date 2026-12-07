import { ArrowRight, ArrowUpRight, CalendarDays, CircleDollarSign, ClipboardList, Clock3, Command, FileText, GitBranch, Globe, LayoutPanelLeft, Moon, Search, ShieldCheck, Sun, TrendingUp, UsersRound, Video, X } from "lucide-react";
import type { RefObject } from "react";
import type { PlanAssessment, PlanFit } from "./types";
import type { BidEvidence, BidResult, PastedQuote, QuotePreview, VendorCandidate, VendorDiscoveryResult, VendorPrequalification } from "./api";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import JobsiteMedia from "./JobsiteMedia";
import { LeadTimeView, ProcurementPipelineView, PublicVendorDiscoveryView, SiteVideoView, TrustView } from "./Track03Views";
import { rememberCaseSample, savedCaseSample } from "./sampleResume";
import { baselineHandoffMetric } from "./decisionMetrics";
import type { BuyerSnapshot, SubmittalCheck, CompareResult, Decision, Evidence, FieldValue, Finding, Label, PageText, Sample, SavedCase } from "./types";

const LABELS: Record<Label, { text: string; icon: string; hint: string }> = {
  conclusive: { text: "Conclusive", icon: "●", hint: "A documented value breaks a documented project constraint" },
  cleared: { text: "Cleared", icon: "✓", hint: "Meets that one constraint only" },
  needs_engineer: { text: "Needs engineer", icon: "!", hint: "The change alters a study input; only a study settles it" },
  not_stated: { text: "Not stated", icon: "?", hint: "The readable submittal does not give the value" },
  could_not_read: { text: "Could not read", icon: "…", hint: "The relevant text could not be read reliably" },
};
const ANSWERS: Record<Decision["answer"], string> = {
  yes: "Yes",
  only_if: "Only if…",
  no_not_alone: "No, not from this swap alone",
  no: "No",
  needs_data: "Needs data",
  no_target: "No target set",
};
const KEY_NAMES: Record<string, string> = {
  "weight:elevator": "Heaviest shipping section vs freight elevator",
  "weight:slab": "Floor loading",
  "dims:door": "Overall dimensions vs door",
  "dims:ceiling": "Height vs overhead clearance",
  "heat:cooling": "Heat loss vs cooling allowance",
  "electrical:impedance": "Impedance (%Z)",
  "electrical:reactance": "Subtransient reactance",
  "spec:kva": "Rated kVA vs specification",
  "spec:primary_voltage": "Primary voltage vs specification",
  "spec:secondary_voltage": "Secondary voltage vs specification",
  "spec:winding": "Winding configuration",
};
const STATUS_TEXT: Record<FieldValue["status"], string> = {
  documented: "documented",
  not_stated: "not stated",
  could_not_read: "could not read",
  conflicting: "conflicting",
};

function storedTheme(): boolean {
  try {
    return window.localStorage.getItem("pharos-theme") === "dark";
  } catch {
    return false;
  }
}

function rememberTheme(dark: boolean): void {
  try {
    window.localStorage.setItem("pharos-theme", dark ? "dark" : "light");
  } catch {
    // Some embedded or private browsers block storage; the theme still applies for this page.
  }
}

function prefersCompactLayout(): boolean {
  try {
    return window.matchMedia("(max-width: 800px)").matches;
  } catch {
    return false;
  }
}

function Chip({ label }: { label: Label }) {
  const l = LABELS[label];
  return (
    <span className={`chip chip-${label}`} title={l.hint}>
      <span aria-hidden="true">{l.icon}</span> {l.text}
    </span>
  );
}

function fmtValue(v: unknown, unit?: string | null): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return `${Number.isInteger(v) ? v.toLocaleString() : Number(v.toFixed(2)).toLocaleString()}${unit ? " " + unit : ""}`;
  if (Array.isArray(v)) return v.join(" × ") + (unit ? " " + unit : "");
  if (typeof v === "object") {
    const o = v as Record<string, number>;
    if ("unordered" in o) return (o.unordered as unknown as number[]).map((n) => Math.round(n)).join(" × ") + " mm (order not labelled)";
    return Object.entries(o).map(([k, n]) => `${k[0].toUpperCase()} ${Math.round(Number(n))}`).join("  ") + " mm";
  }
  return String(v);
}

function EvidenceLine({ ev, caseId, onOpen }: { ev: Evidence; caseId: string; onOpen: (e: Evidence) => void }) {
  const isFact = ev.role === "facts";
  return (
    <div className="evidence">
      <div className="evidence-meta">
        {ev.document}
        {ev.revision ? `, rev ${ev.revision}` : ""}
        {isFact ? " (supplied project fact)" : `, p.${ev.page}`}
        {!ev.verified && <span className="warn"> · quote not verified</span>}
      </div>
      <blockquote>{ev.quote}</blockquote>
      {!isFact && (
        <button className="link" onClick={() => onOpen(ev)} aria-label={`Open page ${ev.page} of ${ev.document}`}>
          open page {ev.page}
        </button>
      )}
      <span hidden>{caseId}</span>
    </div>
  );
}

function PageViewer({ caseId, ev, onClose }: { caseId: string; ev: Evidence; onClose: () => void }) {
  const [page, setPage] = useState<PageText | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let active = true;
    api.page(caseId, ev).then((source) => {
      if (active) setPage(source);
    }).catch((e) => {
      if (active) setErr(String(e.message));
    });
    return () => { active = false; };
  }, [caseId, ev]);
  const norm = (s: string) => s.replace(/\s+/g, " ").trim().toLowerCase();
  const q = norm(ev.quote);
  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="Source page">
      <div className="modal-card">
        <div className="modal-head">
          <strong>{ev.document}</strong> · {ev.role}{ev.revision ? ` · rev ${ev.revision}` : ""} · page {ev.page}
          <button onClick={onClose} aria-label="Close">
            Close
          </button>
        </div>
        {err && <p className="warn">{err}</p>}
        {page?.ocr_text && <p className="warn">OCR transcription for manual review. Confirm ratings against the original scanned PDF.</p>}
        {!!page?.ocr_review_candidates?.length && <details className="card">
          <summary>Proposed fields to verify</summary>
          <ul>{page.ocr_review_candidates.map(candidate => <li key={candidate.field}>
            {candidate.label} · {fmtValue(candidate.value, candidate.unit)} <br /><q>{candidate.quotes.join(" · ")}</q>
          </li>)}</ul>
        </details>}
        {page && (
          <pre className="page-text">
            {(page.ocr_text ?? page.text).split("\n").map((line, i) => {
              const n = norm(line);
              const hit = q.length > 0 && n.length > 3 && (q.includes(n) || n.includes(q));
              return (
                <div key={i} className={hit ? "hit" : undefined}>
                  {line || " "}
                </div>
              );
            })}
          </pre>
        )}
      </div>
    </div>
  );
}

function FindingCard({ f, caseId, onOpen }: { f: Finding; caseId: string; onOpen: (e: Evidence) => void }) {
  const [open, setOpen] = useState(f.label === "conclusive");
  return (
    <article className={`card finding finding-${f.label}`}>
      <button type="button" className="finding-head" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        <Chip label={f.label} />
        <span className="finding-title">{f.title}</span>
        <span className="muted">{f.topic}</span>
        <span className="muted">{open ? "▾" : "▸"}</span>
      </button>
      <p className="summary">{f.summary}</p>
      {open && (
        <div className="finding-body">
          <div className="side-by-side">
            <section>
              <h4>Requirement</h4>
              {f.constraint && (
                <p className="constraint">
                  {f.constraint.name.replace(/\s*\([^)]*\)\s*$/, "")}: <strong>{fmtValue(f.constraint.value, f.constraint.unit)}</strong>
                </p>
              )}
              {f.requirement_evidence.length === 0 && <p className="muted">No requirement cited for this finding.</p>}
              {f.requirement_evidence.map((e, i) => (
                <EvidenceLine key={i} ev={e} caseId={caseId} onOpen={onOpen} />
              ))}
            </section>
            <section>
              <h4>Supplier support</h4>
              {f.supplier_evidence.length === 0 && <p className="muted">The supplier documents give nothing to cite.</p>}
              {f.supplier_evidence.map((e, i) => (
                <EvidenceLine key={i} ev={e} caseId={caseId} onOpen={onOpen} />
              ))}
            </section>
          </div>
          {f.formula && (
            <p className="formula">
              <code>{f.formula}</code>
            </p>
          )}
          {f.scope_note && <p className="scope">{f.scope_note}</p>}
          {f.follow_up.question && (
            <p className="followup">
              <strong>
                {f.follow_up.kind === "engineer" ? "Ask the engineer of record" : f.follow_up.kind === "readable_copy" ? "Request a readable copy" : "Ask the vendor"}:
              </strong>{" "}
              {f.follow_up.question}
            </p>
          )}
          <p className="muted">Finding evidence score {f.confidence.toFixed(2)} · key {f.key}</p>
        </div>
      )}
    </article>
  );
}

function BidDesk() {
  const [data, setData] = useState("");
  const [result, setResult] = useState<BidResult | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (sample: boolean) => {
    setBusy(true);
    setErr("");
    setResult(null);
    try {
      const payload = sample ? await api.bidSample() : JSON.parse(data);
      if (sample) setData(JSON.stringify(payload, null, 2));
      setResult(await api.levelBids(payload));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not evaluate bids.");
    } finally {
      setBusy(false);
    }
  };
  const citation = (ev: BidEvidence) => <span className="muted">{ev.document}, p. {ev.page}. <q>{ev.quote}</q></span>;
  const money = (amount: string | null, currency: string) =>
    amount == null ? "—" : `${Number(amount).toLocaleString(undefined, { maximumFractionDigits: 3 })} ${currency}`;
  return <section aria-label="Commercial bid leveling">
    <div className="card">
      <h2>Bid award &amp; commercial leveling</h2>
      <p>Compare itemized bids against one buyer scope. Review award recommendation, exclusions, hidden clauses, scope plugs and FX before choosing a vendor.</p>
      <button type="button" className="primary" disabled={busy} onClick={() => void run(true)}>Load sample</button>
      <details>
        <summary>Use your own structured bids</summary>
        <label className="field">Bid request JSON
          <textarea rows={9} value={data} onChange={e => setData(e.target.value)} disabled={busy} />
        </label>
        <button type="button" disabled={busy || !data.trim()} onClick={() => void run(false)}>Level bids</button>
      </details>
      {err && <p className="warn" role="alert">{err}</p>}
    </div>
    {result?.award && <div className="card">
      <h3>
        Award recommendation:{" "}
        <span className="chip">{result.award.decision === "award" ? "Award" : "No award until resolved"}</span>
      </h3>
      <p><strong>{result.award.headline}</strong></p>
      <p className="muted">
        {result.award.recommended_vendor ? <>Recommended: <strong>{result.award.recommended_vendor}</strong> · </> : null}
        {result.award.runner_up ? <>Runner-up: <strong>{result.award.runner_up}</strong>{result.award.runner_up_reason ? ` (${result.award.runner_up_reason})` : ""} · </> : null}
        Confidence: {Math.round(result.award.confidence * 100)}% ({result.award.comparison_basis})
      </p>
      {result.award.no_award_conditions.length > 0 && (
        <div>
          <h4>Conditions before award</h4>
          <ul>{result.award.no_award_conditions.map((cond, i) => <li key={i}>{cond}</li>)}</ul>
        </div>
      )}
      {result.award.reasons.length > 0 && (
        <div>
          <h4>Numbered reasons</h4>
          <ol>
            {result.award.reasons.map(reason => (
              <li key={reason.rank}>
                <strong>{reason.summary}</strong>
                {reason.evidence.map((ev, idx) => <div key={idx}>{citation(ev)}</div>)}
              </li>
            ))}
          </ol>
        </div>
      )}
      {result.award.findings.length > 0 && (
        <div>
          <h4>Hidden clauses, scope plugs &amp; FX findings ({result.award.findings.length})</h4>
          <ul>
            {result.award.findings.map((finding, idx) => (
              <li key={idx}>
                <strong>{finding.vendor}</strong> [{finding.kind} / {finding.severity}]: {finding.summary}
                {finding.evidence.map((ev, eIdx) => <div key={eIdx}>{citation(ev)}</div>)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>}
    {result && <div className="card table-scroll">
      <h3>Compare required scope</h3>
      <table className="data-table">
        <thead><tr><th>Requirement</th>{result.reviews.map(r => <th key={r.bid.vendor}>{r.bid.vendor}</th>)}</tr></thead>
        <tbody>
          {result.requirements.map(item => <tr key={item.id}>
            <th scope="row"><details><summary>{item.item}</summary>{citation(item.evidence)}</details></th>
            {result.reviews.map(r => {
              const cell = r.rows[item.id];
              return <td key={r.bid.vendor}>
                <details><summary>{cell.status}</summary>
                  {cell.line ? citation(cell.line.evidence) : "Ask the supplier to confirm whether this is included."}
                  {cell.planning_plug != null && <p>Planning plug {money(cell.planning_plug, r.bid.currency)}
                    {cell.plug_sources.map((ev, index) => <span key={index}><br />{citation(ev)}</span>)}</p>}
                </details>
              </td>;
            })}
          </tr>)}
          <tr><th scope="row">Quoted subtotal</th>{result.reviews.map(r => <td key={r.bid.vendor}>
            <details><summary>{money(r.bid.quoted_subtotal, r.bid.currency)}</summary>{citation(r.bid.subtotal_evidence)}</details>
          </td>)}</tr>
          <tr><th scope="row">Re-added subtotal</th>{result.reviews.map(r => <td key={r.bid.vendor}>{money(r.repriced_subtotal, r.bid.currency)}</td>)}</tr>
          <tr><th scope="row">Comparable subtotal</th>{result.reviews.map(r => <td key={r.bid.vendor}>{money(r.comparable_subtotal, r.bid.currency)}</td>)}</tr>
          <tr><th scope="row">Planning total with plugs</th>{result.reviews.map(r => <td key={r.bid.vendor}>{money(r.planning_total, r.bid.currency)}</td>)}</tr>
          <tr><th scope="row">Buyer follow-up</th>{result.reviews.map(r => <td key={r.bid.vendor}>
            {r.holds.length > 0 ? <details><summary>{r.holds.length} to resolve</summary><ul>{r.holds.map(hold => <li key={hold}>{hold}</li>)}</ul></details> : "Scope and price comparable"}
          </td>)}</tr>
        </tbody>
      </table>
    </div>}
  </section>;
}

function StatusChip({ status }: { status: string }) {
  const text = status.replace(/_/g, " ");
  return <span className={`chip status-${status}`}>{text}</span>;
}

function VendorDesk() {
  const [discovery, setDiscovery] = useState<VendorDiscoveryResult | null>(null);
  const [prequal, setPrequal] = useState<VendorPrequalification | null>(null);
  const [discoveryJson, setDiscoveryJson] = useState("");
  const [prequalJson, setPrequalJson] = useState("");
  const [busy, setBusy] = useState<"discovery" | "prequal" | null>(null);
  const [err, setErr] = useState("");

  const runDiscovery = async (sample: boolean) => {
    setBusy("discovery"); setErr(""); setDiscovery(null);
    try {
      const payload = sample ? await api.vendorDiscoverySample() : JSON.parse(discoveryJson);
      if (sample) setDiscoveryJson(JSON.stringify(payload, null, 2));
      setDiscovery(await api.discoverVendors(payload));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not run vendor discovery.");
    } finally { setBusy(null); }
  };
  const runPrequal = async (sample: boolean) => {
    setBusy("prequal"); setErr(""); setPrequal(null);
    try {
      const payload = sample ? await api.vendorPrequalificationSample() : JSON.parse(prequalJson);
      if (sample) setPrequalJson(JSON.stringify(payload, null, 2));
      setPrequal(await api.prequalifyVendor(payload));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not run vendor pre-qualification.");
    } finally { setBusy(null); }
  };
  const source = (candidate: VendorCandidate) => candidate.source_url
    ? <a href={candidate.source_url} target="_blank" rel="noreferrer">{candidate.website ?? candidate.source_url}</a>
    : candidate.website ?? "—";

  return <section aria-label="Vendor discovery and pre-qualification">
    <div className="card">
      <h2>Vendor discovery</h2>
      <p>Ranks only vendors in a registry you supply. Every shortlist entry needs a source URL, a retrieval date and a quoted capability match. Pharos never searches the open market or generates a company.</p>
      <button type="button" disabled={busy !== null} onClick={() => void runDiscovery(true)}>Run sourced-registry sample</button>
      <details>
        <summary>Use your own registry JSON</summary>
        <label className="field">Discovery request JSON
          <textarea rows={9} value={discoveryJson} onChange={e => setDiscoveryJson(e.target.value)} disabled={busy !== null} />
        </label>
        <button type="button" disabled={busy !== null || !discoveryJson.trim()} onClick={() => void runDiscovery(false)}>Discover vendors</button>
      </details>
    </div>
    {discovery && <div className="card">
      <div className="answer-top">
        <h3>{discovery.summary}</h3>
        <StatusChip status={discovery.status} />
      </div>
      <p className="muted">Evidence completeness {discovery.confidence.toFixed(2)} · {discovery.confidence_basis}</p>
      {discovery.candidates.length > 0 && <div className="table-scroll"><table className="data-table">
        <thead><tr><th>Vendor</th><th>Location</th><th>Matched capabilities</th><th>Matched certifications</th><th>Criteria coverage</th></tr></thead>
        <tbody>{discovery.candidates.map(candidate => <tr key={candidate.legal_name}>
          <th scope="row">{candidate.legal_name}<br /><span className="muted small">{source(candidate)}</span></th>
          <td>{candidate.location}</td>
          <td>{candidate.matched_capabilities.map((claim, i) => <div key={i}><strong>{claim.value}</strong><br /><q>{claim.quote}</q></div>)}</td>
          <td>{candidate.matched_certifications.map((claim, i) => <div key={i}><strong>{claim.value}</strong><br /><q>{claim.quote}</q></div>)}</td>
          <td>{Math.round(100 * (candidate.evidence_coverage ?? candidate.confidence))}%<br /><span className="muted small">Registry excerpts</span></td>
        </tr>)}</tbody>
      </table></div>}
      {discovery.excluded.length > 0 && <details><summary>{discovery.excluded.length} excluded entr{discovery.excluded.length === 1 ? "y" : "ies"}</summary>
        <ul>{discovery.excluded.map((entry, i) => <li key={i}><strong>{entry.legal_name ?? "Unnamed entry"}</strong>: {entry.reason}</li>)}</ul>
      </details>}
      <h4>Needs human review</h4>
      <ul>{discovery.needs_human.map((item, i) => <li key={i}>{item}</li>)}</ul>
      <p className="notice">{discovery.notice}</p>
      <ul className="muted small">{discovery.limitations.map((item, i) => <li key={i}>{item}</li>)}</ul>
    </div>}

    <div className="card">
      <h2>Vendor pre-qualification</h2>
      <p>Scores a supplied evidence packet on legal registration, licensing, insurance, safety, financial standing, litigation and capacity. Missing evidence is a request, not a pass.</p>
      <button type="button" disabled={busy !== null} onClick={() => void runPrequal(true)}>Run example packet</button>
      <details>
        <summary>Use your own vendor packet JSON</summary>
        <label className="field">Pre-qualification request JSON
          <textarea rows={9} value={prequalJson} onChange={e => setPrequalJson(e.target.value)} disabled={busy !== null} />
        </label>
        <button type="button" disabled={busy !== null || !prequalJson.trim()} onClick={() => void runPrequal(false)}>Pre-qualify vendor</button>
      </details>
    </div>
    {prequal && <div className="card table-scroll">
      <div className="answer-top">
        <h3>{prequal.summary}</h3>
        <StatusChip status={prequal.status} />
      </div>
      <p className="muted">Packet {prequal.packet_sha256.slice(0, 12)} · as of {prequal.as_of} · evidence completeness {prequal.confidence.toFixed(2)}</p>
      <table className="data-table">
        <thead><tr><th>Criterion</th><th>Status</th><th>Finding</th><th>Evidence</th></tr></thead>
        <tbody>{prequal.criteria.map(criterion => <tr key={criterion.key}>
          <th scope="row">{criterion.label}</th>
          <td><StatusChip status={criterion.status} /></td>
          <td>{criterion.finding}</td>
          <td>{criterion.evidence.map((e, i) => <div key={i}><span className="muted">{e.document}{e.page ? `, p.${e.page}` : ""}</span><br /><q>{e.quote}</q></div>)}</td>
        </tr>)}</tbody>
      </table>
      <h4>Needs human review</h4>
      <ul>{prequal.needs_human.map((item, i) => <li key={i}>{item}</li>)}</ul>
      <p className="notice">{prequal.notice}</p>
      <ul className="muted small">{prequal.limitations.map((item, i) => <li key={i}>{item}</li>)}</ul>
    </div>}
    {err && <p className="warn" role="alert">{err}</p>}
  </section>;
}

function QuoteIntake({ d, onDecision }: { d: Decision; onDecision: (d: Decision) => void }) {
  const [quote, setQuote] = useState<PastedQuote>({ source: "", line_id: "", text: "" });
  const [preview, setPreview] = useState<QuotePreview | null>(null);
  const [asOf, setAsOf] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!d.ranking?.length) return null;
  const update = (field: keyof PastedQuote, value: string) => {
    setQuote({ ...quote, [field]: value });
    setPreview(null);
    setReviewed(false);
  };
  const run = async (apply: boolean) => {
    setBusy(true);
    setErr("");
    try {
      if (apply) onDecision(await api.importExpedite(d.case_id, quote, d.version, asOf));
      else setPreview(await api.previewExpedite(quote));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not process the quote.");
    } finally {
      setBusy(false);
    }
  };
  return <details className="card">
    <summary>Add a supplier expedite quote</summary>
    <form onSubmit={(e) => { e.preventDefault(); void run(false); }}>
      <p className="muted">Paste the supplier’s labeled terms. Pharos shows the exact lines for review before it adds a new offer.</p>
      <label className="field">PO line
        <select required value={quote.line_id} disabled={busy} onChange={e => update("line_id", e.target.value)}>
          <option value="">Select a line</option>
          {d.ranking.map(row => <option key={row.line_id} value={row.line_id}>{row.name} ({row.line_id})</option>)}
        </select>
      </label>
      <label className="field">Source name<input required maxLength={200} value={quote.source} disabled={busy} onChange={e => update("source", e.target.value)} /></label>
      <label className="field">Quote text<textarea required rows={6} maxLength={20000} value={quote.text} disabled={busy}
        placeholder={"On-site readiness: Week 77\nExpedite premium: USD 5,000.00\nValid through: 2026-12-06\nConditions: None"}
        onChange={e => update("text", e.target.value)} /></label>
      <button disabled={busy} type="submit">Preview terms</button>
    </form>
    {err && <p className="warn" role="alert">{err}</p>}
    {preview && <div aria-live="polite">
      <ul>{Object.entries(preview.citations).map(([key, e]) => <li key={key}>Line {e.line} · <q>{e.quote}</q></li>)}</ul>
      {Object.entries(preview.issues).map(([key, issue]) => <p className="warn" key={key}>{issue}</p>)}
      {preview.status === "ready_for_review" && <>
        <label className="field">Decision date<input type="date" value={asOf} onChange={e => setAsOf(e.target.value)} disabled={busy} /></label>
        <p><label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} disabled={busy} />
          {" "}I checked the full supplier quote, PO line, scope and all delivery conditions.</label></p>
        <button type="button" disabled={busy || !reviewed || !asOf} onClick={() => void run(true)}>Add quote and recalculate</button>
      </>}
    </div>}
  </details>;
}

const PLAN_STATUS: Record<PlanFit, string> = {
  not_set: "Unspecified", needs_data: "Needs evidence", not_met: "Misses", conditional: "Conditional", met: "Meets",
};

function planSummary(plan: PlanAssessment) {
  const handoff = plan.handoff_week_conservative;
  const when = handoff == null ? "Handoff undated" :
    plan.handoff_week_best === handoff ? `Handoff week ${handoff}` : `Handoff weeks ${plan.handoff_week_best}–${handoff}`;
  const hard = plan.hard_deadline_week == null ? "No hard handoff deadline supplied" :
    `Hard handoff deadline week ${plan.hard_deadline_week} · ${PLAN_STATUS[plan.hard_deadline_status]}`;
  const slack = plan.hard_deadline_slack_weeks;
  const margin = slack != null && plan.hard_deadline_status !== "needs_data" ?
    slack >= 0 ? ` (${slack} weeks of slack on conservative dates)` : ` (${-slack} weeks late on conservative dates)` : "";
  const wanted = plan.requested_recovery_weeks == null ? "No recovery target requested" :
    `Requested recovery ${plan.requested_recovery_weeks} weeks · ${PLAN_STATUS[plan.requested_target_status]}`;
  return [when, hard + margin, wanted];
}

function PlanDetails({ plan, lines = false }: { plan: PlanAssessment; lines?: boolean }) {
  return <>
    <ul>{planSummary(plan).map(text => <li key={text}>{text}</li>)}</ul>
    {plan.hard_deadline_source && <p className="muted small">{plan.hard_deadline_source}</p>}
    {lines && <div className="tablewrap"><table>
      <thead><tr><th>PO line</th><th>Ready week</th><th>Hard deadline margin</th><th>Recovery margin</th><th>Proposed action</th></tr></thead>
      <tbody>{plan.line_actions.map(row => <tr key={row.line_id}>
        <th scope="row">{row.name}</th><td>{row.ready_week ?? "—"}</td>
        <td>{row.hard_deadline_margin_weeks ?? "—"}</td><td>{row.recovery_target_margin_weeks ?? "—"}</td>
        <td>{row.instruction}{row.owner && <div className="muted">{row.owner}</div>}</td>
      </tr>)}</tbody>
    </table></div>}
  </>;
}

function Overview({ d, onTarget }: { d: Decision; onTarget: (n: number) => Promise<void> }) {
  const m = d.milestone;
  const baselineHandoff = baselineHandoffMetric(m?.baseline_week);
  const [t, setT] = useState(d.target_weeks != null ? String(d.target_weeks) : "");
  const [calculating, setCalculating] = useState(false);
  const [showAllOptions, setShowAllOptions] = useState(false);
  const allOptions = d.options ?? [];
  const selectedOptionId = d.buyer_plan_id ?? d.recommended_option_id;
  const plan = d.best_schedule_plan;
  const price = allOptions.find(option => option.id === plan?.option_id)?.incremental_cost;
  const best = plan?.recovery_weeks_best;
  const conservative = plan?.recovery_weeks_conservative;
  const recovery = best == null || conservative == null ? "Unconfirmed" :
    best === conservative ? `${best} weeks` : `${conservative}–${best} weeks`;
  const status = d.schedule_answer && d.schedule_answer !== "not_set" ? d.schedule_answer : null;
  const actions: Record<string, string> = {
    keep: "Keep the existing orders", switch: "Review the substitute", expedite: "Review the expedite",
    switch_and_expedite: "Review the combined plan", ask: "Clarify before committing",
  };
  const visibleOptions = allOptions.length <= 6 || showAllOptions ? allOptions : [...allOptions]
    .sort((a, b) => Number(b.id === selectedOptionId) - Number(a.id === selectedOptionId)
      || Number(!!b.meets_target) - Number(!!a.meets_target))
    .slice(0, 6);
  const recalculate = async () => {
    setCalculating(true);
    try { await onTarget(Number(t)); }
    finally { setCalculating(false); }
  };
  useEffect(() => setT(d.target_weeks != null ? String(d.target_weeks) : ""), [d.target_weeks, d.version]);
  return (
    <section aria-label="Decision">
      <dl className="decision-metrics">
        <div className="card"><dt>Schedule fit <CalendarDays size={15} aria-hidden="true" /></dt><dd>{status ? PLAN_STATUS[status] : "No target set"}</dd></div>
        <div className="card"><dt>Modeled recovery <Clock3 size={15} aria-hidden="true" /></dt><dd>{recovery}</dd></div>
        <div className="card"><dt>Schedule plan cost <CircleDollarSign size={15} aria-hidden="true" /></dt><dd>{price ? fmtValue(price.amount, price.currency) :
          plan?.option_id === "keep" ? "No new premium" : "Unconfirmed"}</dd></div>
        <div className="card"><dt>Buyer action <ArrowRight size={15} aria-hidden="true" /></dt><dd>{actions[d.buyer_action || "ask"] ?? d.buyer_action}</dd></div>
      </dl>
      <div className="decision-grid">
        <div className="card answer">
          <div className="answer-top">
            <h3>Schedule answer</h3>
            <form className="target" onSubmit={(e) => { e.preventDefault(); void recalculate(); }}>
              <label htmlFor="recovery-target">Weeks we need to recover</label>
              <input id="recovery-target" type="number" min={0} step="any" value={t} onChange={(e) => setT(e.target.value)} />
              <button type="submit" className="primary" disabled={calculating || t === "" || Number(t) < 0}>
                {calculating ? "Recalculating…" : "Recalculate"}
              </button>
            </form>
          </div>
          <h2 className="headline">{d.headline}</h2>
          {d.recommendation && <div className="buying-recommendation">
            <h3>Buying recommendation</h3><p>{d.recommendation}</p>
          </div>}
        </div>
        <div className="card nextcall">
          <h3>Next call</h3>
          {d.next_call ? <><strong>{d.next_call.party}</strong><p>{d.next_call.why}</p></>
            : <p className="muted">No follow-up call recorded for this decision.</p>}
        </div>
      </div>
      {allOptions.length > 0 && (
        <div className="card">
          <h3>Recovery options at the same milestone</h3>
          <div className="tablewrap"><table>
            <thead><tr><th>Option</th><th>Handoff week (best / conservative)</th><th>Weeks recovered (best / conservative)</th><th>Target</th><th>Cost</th></tr></thead>
            <tbody>{visibleOptions.map((o) => (
              <tr key={o.id} className={selectedOptionId === o.id ? "preferred-option" : undefined}>
                <td>{o.description}{o.owner ? <span className="muted"> · {o.owner}</span> : null}
                  {selectedOptionId === o.id && <strong className="option-label"> {d.buyer_action === "ask" ? " · Investigate first" : " · Selected for buyer review"}</strong>}
                  {o.conditions.length > 0 && <ul>{o.conditions.map((c, i) => <li key={i}>{c}</li>)}</ul>}
                  {o.next_action && <p className="muted">{o.next_action}</p>}
                  {o.scope_reviews?.length ? <details>
                    <summary>Scope and price sources</summary>
                    {o.scope_reviews.map(review => <div key={review.quote_id}>
                      <strong>{review.quote_id}</strong>
                      <p>{review.base_price ? `Quoted ${review.base_price.amount.toLocaleString()} ${review.base_price.currency}` : "Quoted price pending"}
                        {" · "}{review.incremental_cost != null ? `Leveled ${review.incremental_cost.toLocaleString()} ${review.currency}` : "Comparable cost pending"}</p>
                      <ul>{review.findings.map(row => <li key={row.requirement.id}>
                        <strong>{row.requirement.item}</strong> · {row.status.replace(/_/g, " ")}
                        {row.issue && <div>{row.issue}</div>}
                        <div className="muted small">{row.requirement.source}</div>
                        {row.offer && <div className="muted small">{row.offer.source}</div>}
                        {row.status === "priced_add_on" && row.offer?.add_on && <div className="muted small">
                          {row.offer.add_on.price.amount.toLocaleString()} {row.offer.add_on.price.currency} · {row.offer.add_on.price.source}
                        </div>}
                      </li>)}</ul>
                    </div>)}
                  </details> : null}</td>
                <td>{o.handoff_week_best ?? "—"} / {o.handoff_week_conservative ?? "—"}</td>
                <td>{o.recovery_weeks_best ?? "—"} / {o.recovery_weeks_conservative ?? "—"}</td>
                <td>{(o.target_status ?? "").replace(/_/g, " ")}</td>
                <td>{o.incremental_cost != null
                  ? <>{o.incremental_cost.amount.toLocaleString()} {o.incremental_cost.currency}
                    <div className="muted small">{o.incremental_cost.sources.join(" · ")}</div></>
                  : (o.cost_note || "Total unknown")}</td>
              </tr>))}</tbody>
          </table></div>
          {allOptions.length > 6 && <button type="button" onClick={() => setShowAllOptions(value => !value)}>
            {showAllOptions ? "Show fewer options" : `Show all ${allOptions.length} options`}
          </button>}
        </div>
      )}
      {d.requirements_to_hit_target.length > 0 && (
        <div className="card">
          <h3>To hit the target</h3>
          <ul>
            {d.requirements_to_hit_target.map((r, i) => (
              <li key={i}>
                <strong>{r.item}</strong> must be ready by week <strong>{r.must_be_ready_by_week}</strong> (now week {r.currently_week ?? "?"}
                {r.owner ? `, owner: ${r.owner}` : ""})
              </li>
            ))}
          </ul>
        </div>
      )}
      {d.baseline_plan && <details className="card detail-card">
        <summary>Existing orders</summary><PlanDetails plan={d.baseline_plan} />
      </details>}
      <details className="card detail-card">
        <summary>Substitution alone · {ANSWERS[d.answer]}</summary>
        {d.substitute_headline && <p>{d.substitute_headline}</p>}
        {d.substitute_plan && <PlanDetails plan={d.substitute_plan} lines={d.best_schedule_plan?.option_id !== "substitute"} />}
      </details>
      {d.best_schedule_plan && <details className="card detail-card">
        <summary>Schedule plan · {d.best_schedule_plan.description}</summary>
        <PlanDetails plan={d.best_schedule_plan} lines />
        {d.best_schedule_plan.next_call && <p><strong>Schedule follow-up</strong>{" "}
          {d.best_schedule_plan.next_call.party}. {d.best_schedule_plan.next_call.why}</p>}
      </details>}
      {visibleOptions.some(o => o.delay_exposure) && <details className="card detail-card">
        <summary>What the recovery is worth at the contractual milestone</summary>
        {visibleOptions.map(o => {
          const e = o.delay_exposure;
          if (!e) return null;
          if (!e.best || !e.conservative || !e.term) return <p key={o.id}>{o.description}: {e.reason}</p>;
          const range = (low: number | null, high: number | null, suffix: string) => {
            if (low === null || high === null) return "not established";
            return `${low.toLocaleString()}${low === high ? "" : ` to ${high.toLocaleString()}`} ${suffix}`;
          };
          return <section key={o.id}>
            <strong>{o.description}</strong>{o.eligible_for_recommendation === false && " · compliance hold"}
            <p>Incremental cost: {o.incremental_cost ? `${o.incremental_cost.amount.toLocaleString()} ${o.incremental_cost.currency} (${o.incremental_cost.sources.join("; ")})` : o.cost_note || "not documented"}.</p>
            <p>Conditional exposure avoided: {range(e.conservative.gross_avoided, e.best.gross_avoided, e.term.currency)}.
              {" "}Net benefit: {range(e.conservative.net_benefit, e.best.net_benefit, e.term.currency)}.
              {" "}Return on incremental cost: {range(e.conservative.roi_percent, e.best.roi_percent, "%")}.</p>
            <p className="muted">{e.term.milestone}, due week {e.term.due_week} · {e.term.source}. {e.reason}</p>
          </section>;
        })}
      </details>}
      {m && (
        <details className="card detail-card">
          <summary>Substitution milestone metrics</summary>
          <div className="grid4">
          <div className="stat"><span className="stat-n">{baselineHandoff.value}</span><span>{baselineHandoff.label}</span></div>
          <div className="stat"><span className="stat-n">{m.weeks_earlier_alternate_ships ?? "—"}</span><span>weeks earlier the alternate ships</span></div>
          <div className="stat"><span className="stat-n">{m.max_recoverable_weeks ?? "—"}</span><span>most weeks the project can recover</span></div>
          <div className="stat"><span className="stat-n">{m.controlling_item_alternate ?? "—"}</span><span>controls the milestone with the alternate</span></div>
          </div>
        </details>
      )}
      {d.ranking && d.ranking.length > 0 && (
        <div className="card">
          <h3>Existing PO lines by effect on the milestone</h3>
          <div className="tablewrap"><table>
            <thead><tr><th>Line</th><th>Ready week</th><th>Float</th><th>Margin to tighter cutoff</th><th>Action</th></tr></thead>
            <tbody>{d.ranking.map((r) => (
              <tr key={r.line_id}><td>{r.name}{r.owner ? <span className="muted"> · {r.owner}</span> : null}</td><td>{r.ready_week ?? "—"}</td><td>{r.float_to_handoff_weeks ?? "—"}</td><td>{r.margin_to_deadline_weeks ?? "—"}</td><td>{r.action.replace(/_/g, " ")}</td></tr>))}</tbody>
          </table></div>
        </div>
      )}
      <div className="card">
        <h3>Substitution conditions and missing inputs</h3>
        {d.conditions.length ? <ul>{d.conditions.map((c, i) => <li key={i}>{c}</li>)}</ul> : <p className="muted">None stated.</p>}
        {d.cost_note && <p className="costnote">{d.cost_note}</p>}
        {d.costs.map((c, i) => (
          <p key={i}>
            {c.item}: {c.amount.toLocaleString()} {c.currency} <span className="muted">(source: {c.source})</span>
          </p>
        ))}
        {d.missing_project_facts.length > 0 && (
          <>
            <h4>Project facts not provided</h4>
            <ul>{d.missing_project_facts.map((c, i) => <li key={i}>{c}</li>)}</ul>
          </>
        )}
      </div>
      <p className="notice">{d.notice}</p>
    </section>
  );
}

function CompareTable({ caseId }: { caseId: string }) {
  const [c, setC] = useState<CompareResult | null>(null);
  const [err, setErr] = useState("");
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    api.compare(caseId).then(setC).catch((e) => setErr(e.message));
  }, [caseId]);
  if (err) return <p className="warn">{err}</p>;
  if (!c) return <p className="muted">Loading comparison…</p>;
  const stated = (f: CompareResult["fields"][number]) => [f.spec, f.original, f.alternate].some((v) => v.status !== "not_stated" || v.detail?.review_candidate);
  const hiddenCount = c.fields.filter((f) => !stated(f)).length;
  const rows = showAll ? c.fields : c.fields.filter(stated);
  const cell = (fv: FieldValue) => (
    <td className={`cell cell-${fv.status}`}>
      <div>{fv.status === "documented" ? fmtValue(fv.value, fv.unit) : "—"}</div>
      <div className="muted small">
        {STATUS_TEXT[fv.status]}
        {fv.status === "documented" && fv.evidence[0] ? ` · p.${fv.evidence[0].page}` : ""}
        {fv.status === "documented" && fv.confidence ? ` · ${fv.confidence.toFixed(2)}` : ""}
      </div>
      {fv.detail?.review_candidate && <details className="small">
        <summary>Model lead for review</summary>
        <p>{fmtValue(fv.detail.review_candidate.value, fv.detail.review_candidate.unit)} · page {fv.detail.review_candidate.evidence.page}</p>
        <q>{fv.detail.review_candidate.evidence.quote}</q>
      </details>}
    </td>
  );
  return (
    <section>
      <p className="muted">{c.summary} Equipment type detected: {c.equipment_type}.</p>
      <label className="small">
        <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show fields that no document states ({hiddenCount})
      </label>
      <div className="tablewrap">
        <table>
          <thead>
            <tr><th>Field</th><th>Specification</th><th>Original equipment</th><th>Alternate</th><th>Result</th></tr>
          </thead>
          <tbody>
            {rows.map((f) => (
              <tr key={f.field}>
                <th scope="row">{f.label}</th>
                {cell(f.spec)}
                {cell(f.original)}
                {cell(f.alternate)}
                <td>
                  {f.changed_vs_original && <span className="tag tag-change">changed vs original</span>}
                  {f.deviates_from_spec && <span className="tag tag-dev">deviates from spec</span>}
                  {!f.changed_vs_original && !f.deviates_from_spec && f.alternate.status === "documented" && <span className="muted small">no difference found</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>Not supplied or unreadable</h3>
      {c.supplier_gaps.length === 0 ? <p className="muted">Nothing missing.</p> : <ul>{c.supplier_gaps.map((g, i) => <li key={i}><strong>{g.label}</strong>: {g.reason}</li>)}</ul>}
    </section>
  );
}

function SubmittalTab({ caseId }: { caseId: string }) {
  const [r, setR] = useState<SubmittalCheck | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.submittal(caseId).then(setR).catch((e) => setErr(e.message)); }, [caseId]);
  if (err) return <p className="warn">{err}</p>;
  if (!r) return <p className="muted">Checking the submittal…</p>;
  const ev = (e: Evidence[]) => e.slice(0, 1).map((x, i) => <span key={i} className="muted">{x.document} p.{x.page}: “{x.quote}”</span>);
  return (
    <section>
      <p>{r.summary}</p>
      {r.table_warnings.map((w, i) => <p key={i} className="warn">{w}</p>)}
      <div className="tablewrap"><table>
        <thead><tr><th>Requirement</th><th>Spec says</th><th>Submittal says</th><th>Verdict</th></tr></thead>
        <tbody>{r.requirements.map((q) => (
          <tr key={q.field}>
            <td>{q.label}</td>
            <td>{formatRequirement(q.requirement)} <small className="muted">({q.basis})</small><div>{ev(q.requirement_evidence)}</div></td>
            <td>{formatRequirement(q.submittal_value)}<div>{ev(q.submittal_evidence)}</div>
              {q.searched && <div className="muted">searched pages {q.searched.readable_pages.join(", ") || "none"} for {q.searched.looking_for}{q.searched.unreadable_pages.length ? `; unreadable: ${q.searched.unreadable_pages.join(", ")}` : ""}</div>}</td>
            <td><strong>{q.verdict}</strong></td>
          </tr>))}</tbody>
      </table></div>
    </section>
  );
}

function formatRequirement(value: unknown): string {
  if (value == null) return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function Queue({ d }: { d: Decision }) {
  const [items, setItems] = useState<{ qkey: string; party: string; question: string; sent: boolean }[]>([]);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.clarifications(d.case_id).then(setItems).catch((e) => setErr(e.message));
  }, [d.case_id, d.version]);
  const [copied, setCopied] = useState("");
  const copy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
    } catch {
      setErr("Clipboard unavailable. Select and copy the question text.");
    }
  };
  const toggle = (it: (typeof items)[number], sent: boolean) => {
    setItems(items.map((x) => (x.qkey === it.qkey ? { ...x, sent } : x)));
    api.setClarification(d.case_id, it.question, it.party, sent).catch((e) => setErr(e.message));
  };
  const parties = ["Vendor", "Engineer of record", "Readable copy"];
  return (
    <section>
      <p className="muted">Questions drafted from the open findings. Ticking one saves that it was sent; the state is kept with the case across versions.</p>
      {err && <p className="warn">{err}</p>}
      {copied && <p role="status">{copied}</p>}
      {parties.map((party) => {
        const qs = items.filter((i) => i.party === party);
        return (
          <div className="card" key={party}>
            <h3>{party === "Readable copy" ? "Readable copy requests" : party}</h3>
            {qs.some(q => !q.sent) && <button type="button" onClick={() => void copy(
              `Subject: Outstanding procurement clarifications for ${d.case_id}\n\nHello,\n\nCould you please confirm the following?\n\n${qs.filter(q => !q.sent).map(q => `- ${q.question}`).join("\n")}\n\nThank you.`, `${party} draft copied.`
            )}>Copy email draft</button>}
            {qs.length === 0 && <p className="muted">No open questions.</p>}
            {qs.map((it) => (
              <div className="question" key={it.qkey}>
                <label>
                  <input type="checkbox" checked={it.sent} onChange={(e) => toggle(it, e.target.checked)} /> <span className={it.sent ? "done" : undefined}>{it.question}</span>
                </label>
                <button className="link" onClick={() => void copy(it.question, "Question copied.")}>copy</button>
              </div>
            ))}
          </div>
        );
      })}
    </section>
  );
}

function BuyerChanges({ before, after }: { before: BuyerSnapshot; after: BuyerSnapshot }) {
  const price = (snapshot: BuyerSnapshot) => snapshot.price
    ? `${snapshot.price.amount.toLocaleString()} ${snapshot.price.currency}` : "—";
  const call = (snapshot: BuyerSnapshot) => snapshot.next_call
    ? `${snapshot.next_call.party}. ${snapshot.next_call.why}` : "—";
  const handoff = (snapshot: BuyerSnapshot) => snapshot.handoff_week_best == null
    ? "—" : `${snapshot.handoff_week_best} / ${snapshot.handoff_week_conservative ?? "—"}`;
  const rows = [
    ["Recovery target (weeks)", before.target_weeks, after.target_weeks],
    ["Buyer action", before.action.replace(/_/g, " "), after.action.replace(/_/g, " ")],
    ["Selected plan", before.option, after.option],
    ["Handoff week (best / conservative)", handoff(before), handoff(after)],
    ["Incremental cost", price(before), price(after)],
    ["Price sources", before.price?.sources.join(" / "), after.price?.sources.join(" / ")],
    ["Next call", call(before), call(after)],
  ].filter(([, old, current]) => old !== current);
  return rows.length > 0 && <div className="tablewrap">
    <table aria-label="Buyer decision changes">
      <thead><tr><th>Decision</th><th>Before</th><th>After</th></tr></thead>
      <tbody>{rows.map(([label, old, current]) => <tr key={label}>
        <th scope="row">{label}</th><td>{old ?? "—"}</td><td>{current ?? "—"}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function History({ d, sample, onDecision, onError }: { d: Decision; sample: Sample | null; onDecision: (d: Decision) => void; onError: (m: string) => void }) {
  const [role, setRole] = useState("alternate");
  const [rev, setRev] = useState("");
  const diff = d.diff;
  const title = (k: string) => d.findings.find((f) => f.key === k)?.title ?? KEY_NAMES[k] ?? k;
  const run = (p: Promise<Decision>) => p.then(onDecision).catch((e) => onError(e.message));
  return (
    <section>
      <div className="card">
        <h3>Add a revised document</h3>
        <p className="muted">The same decision updates and the history keeps both revisions.</p>
        <div className="row">
          <select value={role} onChange={(e) => setRole(e.target.value)} aria-label="Document role">
            {["alternate", "spec", "original", "logistics", "schedule"].map((r) => <option key={r}>{r}</option>)}
          </select>
          <input placeholder="revision (optional)" value={rev} onChange={(e) => setRev(e.target.value)} aria-label="Revision label" />
          <input type="file" aria-label="Revised document" onChange={(e) => e.target.files?.[0] && run(api.revise(d.case_id, e.target.files[0], role, rev, d.version))} />
        </div>
        {sample?.revisions.map((label) => (
          <button key={label} onClick={() => run(api.applySampleRevision(d.case_id, sample.id, label, d.version))}>Apply the sample's revision "{label}"</button>
        ))}
      </div>
      {diff && (
        <div className="card diff">
          <h3>What changed in version {diff.to_version} (from {diff.from_version})</h3>
          <p>
            Answer: <strong>{ANSWERS[diff.answer_before as Decision["answer"]] ?? diff.answer_before}</strong> → <strong>{ANSWERS[diff.answer_after as Decision["answer"]] ?? diff.answer_after}</strong>. Milestone {diff.milestone_moved ? "moved" : "did not move"} (most recoverable {diff.max_recoverable_before} → {diff.max_recoverable_after} weeks).
          </p>
          {diff.buyer_before && diff.buyer_after && <BuyerChanges before={diff.buyer_before} after={diff.buyer_after} />}
          {diff.changed.map((c) => <p key={c.key}><strong>{c.title}</strong>: {c.from.replace("_", " ")} → {c.to.replace("_", " ")}</p>)}
          {diff.updated.map((u) => <p key={u.key}><strong>{u.title}</strong>: still {u.label.replace("_", " ")}, but its details changed</p>)}
          {diff.removed.length > 0 && <p>No longer raised: {diff.removed.map(title).join("; ")}</p>}
          {diff.new.length > 0 && <p>Newly raised: {diff.new.map(title).join("; ")}</p>}
          {diff.still_open.length > 0 && <p>Still open: {diff.still_open.map(title).join("; ")}</p>}
          {diff.unchanged_settled.length > 0 && <p className="muted">Settled and unchanged: {diff.unchanged_settled.map(title).join("; ")}</p>}
        </div>
      )}
      <div className="card">
        <h3>Decision history</h3>
        <div className="tablewrap"><table>
          <thead><tr><th>Version</th><th>When</th><th>Answer</th><th>Most recoverable (weeks)</th><th>Brief</th></tr></thead>
          <tbody>
            {[...d.history].reverse().map((h) => (
              <tr key={h.version}><td>v{h.version}</td><td>{h.created.replace("T", " ").replace("+00:00", " UTC")}</td><td>{ANSWERS[h.answer as Decision["answer"]] ?? h.answer}</td><td>{h.max_recoverable ?? "—"}</td>
                <td><button type="button" aria-label={`Download brief v${h.version}`} onClick={() =>
                  api.version(d.case_id, h.version).then(downloadBrief).catch((e) => onError(e.message))
                }>Download</button></td>
              </tr>
            ))}
          </tbody>
        </table></div>
        <h4>Documents in this case</h4>
        <ul>{d.documents.map((x, i) => <li key={i}>{x.role}: {x.name}{x.revision ? ` (rev ${x.revision})` : ""} · {x.pages} page(s){x.unreadable_pages.length ? ` · unreadable: ${x.unreadable_pages.join(", ")}` : ""}</li>)}</ul>
      </div>
    </section>
  );
}

function openSample(sample: Sample, target = "", facts = "") {
  const id = `ui-${sample.name}-${crypto.getRandomValues(new Uint32Array(2)).join("-")}`;
  return api.fromSample(sample.id, id, target, facts);
}

function sampleTitle(sample: Sample) {
  return sample.title.replace(/^Buyer (demo|case): /i, "").replace(/^./, letter => letter.toUpperCase());
}

function Start({ onDecision, onError, samples, recent, activeSample, upload }: {
  onDecision: (d: Decision, sampleId: string | null) => void;
  onError: (m: string) => void;
  samples: Sample[];
  recent: SavedCase[];
  activeSample: string | null;
  upload: RefObject<HTMLDetailsElement>;
}) {
  const roles = [
    ["alternate", "Alternate submittal"],
    ["schedule", "Project schedule"],
    ["spec", "Buyer specification"],
    ["original", "Original equipment"],
    ["logistics", "Site and logistics constraints"],
  ];
  const [files, setFiles] = useState<Record<string, File | undefined>>({});
  const [target, setTarget] = useState("");
  const [facts, setFacts] = useState("");
  const [busy, setBusy] = useState(false);
  const otherSamples = useMemo(() => {
    const groups: Record<string, Sample[]> = {};
    samples.filter(s => s.set !== "buyer").forEach(s => (groups[s.set] = [...(groups[s.set] ?? []), s]));
    return groups;
  }, [samples]);
  const go = (p: Promise<Decision>, sampleId: string | null) => {
    setBusy(true);
    p.then((d) => onDecision(d, sampleId)).catch((e) => onError(e.message)).finally(() => setBusy(false));
  };
  const submit = () => {
    const list = roles.map(([role]) => role).filter(role => files[role])
      .map(role => ({ file: files[role]!, role, revision: "" }));
    if (!list.some(({ role }) => role === "alternate" || role === "schedule")) {
      return onError("Upload an alternate submittal or a schedule with required PO lines.");
    }
    go(api.upload(list, target, facts), null);
  };
  const sampleButton = (s: Sample) => (
    <button key={s.id} className="sample" title={s.name} aria-current={activeSample === s.id ? "true" : undefined}
      disabled={busy} onClick={() => go(openSample(s, target, facts), s.id)}>
      <strong>{sampleTitle(s)}</strong><ArrowUpRight size={14} aria-hidden="true" />
    </button>
  );
  return (
    <aside className="start" aria-label="Cases">
      <h2>Cases</h2>
      <details className="case-section" ref={upload}>
        <summary>Upload documents</summary>
        <p className="muted small">Start with an alternate submittal or a project schedule. Add the other files when available.</p>
        {roles.map(([role, label]) => (
          <label key={role} className="filerow">
            {label}
            <input type="file" onChange={(e) => setFiles({ ...files, [role]: e.target.files?.[0] })} />
          </label>
        ))}
        <button type="button" className="primary" disabled={busy} onClick={submit}>{busy ? "Working…" : "Run recovery brief"}</button>
      </details>
      {recent.length > 0 && <details className="case-section">
        <summary>Open a saved case</summary>
        {recent.map(({ id, title, version }) => <button key={id} className="sample saved-sample" disabled={busy}
          onClick={() => go(api.openCase(id).then(record => record.decision), savedCaseSample(() => window.localStorage, id, samples))}>
          <strong>{title || id}</strong><span>Version {version}</span>
        </button>)}
      </details>}
      <details className="case-section">
        <summary>Run settings</summary>
        <label className="filerow">Weeks to recover<input type="number" min={0} step="any" value={target} onChange={(e) => setTarget(e.target.value)} /></label>
        <label className="filerow">Project facts (JSON)<textarea rows={3} value={facts} onChange={(e) => setFacts(e.target.value)} placeholder='{"elevator_capacity_kg": 3600}' /></label>
      </details>
      {samples.length > 0 && <section className="sample-section">
        <h3>Sample packages</h3>
        <p className="muted small">Ready-to-run project packages.</p>
        {samples.filter(s => s.set === "buyer").map(sampleButton)}
        {Object.keys(otherSamples).length > 0 && <details className="case-section other-samples">
          <summary>More samples</summary>
          {Object.entries(otherSamples).map(([set, list]) => <div key={set}>
            <h4>{set}</h4>{list.map(sampleButton)}
          </div>)}
        </details>}
      </section>}
    </aside>
  );
}

function downloadBrief(decision: Decision) {
  const lines = [
    "# Pharos recovery brief",
    `Case ${decision.case_id}, version ${decision.version}`,
    decision.target_weeks == null ? "Recovery target unspecified" : `Recovery target: ${decision.target_weeks} weeks`,
    "",
    "## Schedule answer",
    decision.headline,
  ];
  if (decision.recommendation) lines.push("", "## Buying recommendation", decision.recommendation);
  if (decision.substitute_headline) lines.push("", "## Substitution alone", decision.substitute_headline);
  for (const [title, plan] of [["Existing orders", decision.baseline_plan], ["Proposed schedule plan", decision.best_schedule_plan ?? decision.substitute_plan]] as const) {
    if (!plan) continue;
    lines.push("", `## ${title}`, ...planSummary(plan));
    for (const row of plan.line_actions) lines.push(`- ${row.name} · ${row.instruction}`);
    if (title !== "Existing orders" && plan.next_call) lines.push(`- Schedule follow-up · ${plan.next_call.party}. ${plan.next_call.why}`);
  }
  if (decision.next_call) lines.push("", `**Next call** — ${decision.next_call.party}. ${decision.next_call.why}`);
  if (decision.options?.length) {
    lines.push("", "## Recovery options");
    for (const option of decision.options) {
      const price = option.incremental_cost;
      const cost = price ? `${price.amount.toLocaleString()} ${price.currency}. Sources: ${price.sources.join(" / ")}`
        : option.cost_note || "Complete price unavailable.";
      const range = `${option.recovery_weeks_conservative ?? "?"}–${option.recovery_weeks_best ?? "?"}`;
      lines.push("", `- ${option.description}: ${range} weeks recovered. ${cost}`);
      if (option.target_status === "quote_expired") lines.push(`  - ${option.next_action ?? "Quote expired."}`);
      else if (option.eligible_for_recommendation === false) lines.push("  - Compliance hold.");
      for (const condition of option.conditions) lines.push(`  - ${condition}`);
      for (const review of option.scope_reviews ?? []) {
        for (const row of review.findings) {
          const refs = [row.requirement.source, row.offer?.source, row.status === "priced_add_on" ? row.offer?.add_on?.price.source : null];
          lines.push(`  - ${review.quote_id}, ${row.requirement.item} — ${row.status.replace(/_/g, " ")}. ${refs.filter(Boolean).join(" / ")}`);
        }
      }
    }
  }
  lines.push("", "## Case documents");
  for (const doc of decision.documents) {
    lines.push(`- ${doc.role}: ${doc.name}${doc.revision ? ` (rev ${doc.revision})` : ""}`);
  }
  lines.push("", decision.notice, "");
  const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `pharos-${decision.case_id.replace(/[^a-z0-9_-]/gi, "-").slice(0, 80)}-v${decision.version}.md`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const WORKFLOWS = [
  { id: "recovery", label: "Recovery brief", Icon: CalendarDays },
  { id: "pipeline", label: "Procurement pipeline", Icon: GitBranch },
  { id: "bids", label: "Bid award", Icon: ClipboardList },
  { id: "vendor", label: "Vendor desk", Icon: UsersRound },
  { id: "public-vendors", label: "Public vendor discovery", Icon: Globe },
  { id: "media", label: "Jobsite media", Icon: Video },
  { id: "site-video", label: "Site video", Icon: Video },
  { id: "lead-time", label: "Lead-time", Icon: TrendingUp },
  { id: "trust", label: "Trust", Icon: ShieldCheck },
] as const;

type Workflow = typeof WORKFLOWS[number]["id"];

export default function App() {
  const [mode, setMode] = useState<Workflow>("recovery");
  const [samples, setSamples] = useState<Sample[]>([]);
  const [recent, setRecent] = useState<SavedCase[]>([]);
  const [d, setD] = useState<Decision | null>(null);
  const [sampleId, setSampleId] = useState<string | null>(null);
  const [tab, setTab] = useState<"overview" | "findings" | "submittal" | "compare" | "queue" | "history">("overview");
  const [err, setErr] = useState("");
  const [viewer, setViewer] = useState<Evidence | null>(null);
  const [openingDemo, setOpeningDemo] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [compact, setCompact] = useState(prefersCompactLayout);
  // Light is the first-visit default; a saved dark preference still wins.
  const [dark, setDark] = useState(storedTheme);
  const [search, setSearch] = useState("");
  const upload = useRef<HTMLDetailsElement>(null);
  const workspace = useRef<HTMLDivElement>(null);
  const navigationToggle = useRef<HTMLButtonElement>(null);
  const drawerClose = useRef<HTMLButtonElement>(null);
  const commandDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    rememberTheme(dark);
  }, [dark]);
  useEffect(() => {
    let query: MediaQueryList;
    try {
      query = window.matchMedia("(max-width: 800px)");
    } catch {
      return;
    }
    const change = (event: MediaQueryListEvent) => {
      setCompact(event.matches);
      if (!event.matches) setDrawerOpen(false);
    };
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    if (workspace.current) workspace.current.inert = drawerOpen;
    if (drawerOpen) drawerClose.current?.focus();
  }, [drawerOpen]);
  const closeDrawer = useCallback(() => {
    setDrawerOpen(false);
    requestAnimationFrame(() => navigationToggle.current?.focus());
  }, []);
  useEffect(() => {
    const onShortcut = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === "k" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        const dialog = commandDialog.current;
        if (dialog?.open) dialog.close();
        else dialog?.showModal();
      }
      if (event.key === "Escape" && drawerOpen) closeDrawer();
    };
    window.addEventListener("keydown", onShortcut);
    return () => window.removeEventListener("keydown", onShortcut);
  }, [closeDrawer, drawerOpen]);
  const refreshCases = useCallback(() => {
    api.cases().then(cases => setRecent(cases.filter(c => c.version != null).slice(0, 6))).catch(() => setRecent([]));
  }, []);
  useEffect(() => {
    api.samples().then(setSamples).catch((e) => setErr(e.message));
    refreshCases();
  }, [refreshCases]);
  const onDecision = useCallback((x: Decision, sid?: string | null) => {
    setD(x);
    if (sid !== undefined) {
      rememberCaseSample(() => window.localStorage, x.case_id, sid);
      setSampleId(sid);
      setViewer(null);
    }
    setErr("");
    refreshCases();
  }, [refreshCases]);
  const startDecision = (decision: Decision, sid: string | null) => {
    onDecision(decision, sid);
    setTab("overview");
    setMode("recovery");
    setDrawerOpen(false);
  };
  const selectWorkflow = (workflow: Workflow) => {
    setMode(workflow);
    setDrawerOpen(false);
  };
  const demonstration = samples.find(sample => sample.name === "target-tradeoff");
  const selectedSample = samples.find(sample => sample.id === sampleId);
  const title = selectedSample?.name === "target-tradeoff" ? "Transformer recovery" :
    (selectedSample && sampleTitle(selectedSample)) || recent.find(record => record.id === d?.case_id)?.title || "Recovery brief";
  const loadDemo = async (sample: Sample) => {
    setOpeningDemo(true);
    setMode("recovery");
    try { startDecision(await openSample(sample), sample.id); }
    catch (error) { setErr(error instanceof Error ? error.message : String(error)); }
    finally { setOpeningDemo(false); }
  };
  const loadSaved = async (id: string) => {
    try { startDecision((await api.openCase(id)).decision, savedCaseSample(() => window.localStorage, id, samples)); }
    catch (error) { setErr(error instanceof Error ? error.message : String(error)); }
  };
  const showUpload = () => {
    setSidebarCollapsed(false);
    if (compact) setDrawerOpen(true);
    requestAnimationFrame(() => {
      if (!upload.current) return;
      upload.current.open = true;
      upload.current.querySelector("summary")?.focus();
    });
  };
  const toggleSidebar = () => {
    if (compact) setDrawerOpen(open => !open);
    else setSidebarCollapsed(collapsed => !collapsed);
  };
  const shownCommands = [
    ...WORKFLOWS.map(workflow => ({ key: workflow.id, label: workflow.label, description: "Workspace", run: () => selectWorkflow(workflow.id) })),
    ...samples.map(sample => ({ key: sample.id, label: sampleTitle(sample), description: "Sample case", run: () => void loadDemo(sample) })),
    ...recent.map(record => ({ key: record.id, label: record.title || record.id, description: "Saved case", run: () => void loadSaved(record.id) })),
  ].filter(command => `${command.label} ${command.description} ${command.key}`.toLowerCase().includes(search.trim().toLowerCase()));
  const tabs: [typeof tab, string][] = [["overview", "Overview"], ["findings", "Findings"], ["submittal", "Submittal check"], ["compare", "Compare"], ["queue", "Clarification queue"], ["history", "History"]];
  const counts = d ? { questions: d.vendor_questions.length + d.engineer_questions.length + d.readable_copy_requests.length } : null;
  return (
    <div className={`app${sidebarCollapsed ? " sidebar-collapsed" : ""}${drawerOpen ? " drawer-open" : ""}`}>
      <a className="skip-link" href="#workspace-content">Skip to content</a>
      {drawerOpen && <button type="button" tabIndex={-1} className="drawer-backdrop" onClick={closeDrawer} aria-label="Close navigation" />}
      <aside id="workbench-sidebar" className="app-sidebar" aria-label="Workbench navigation"
        role={drawerOpen ? "dialog" : undefined} aria-modal={drawerOpen || undefined}>
        <div className="brand">
          <span className="brand-mark"><Command size={18} aria-hidden="true" /></span>
          <div><span className="wordmark">Pharos</span><span className="brand-label">Procurement workbench</span></div>
          {drawerOpen && <button type="button" className="icon-button close-drawer" ref={drawerClose} onClick={closeDrawer}
            aria-label="Close sidebar"><X size={18} aria-hidden="true" /></button>}
        </div>
        <nav className="workflow-nav" aria-label="Procurement workflow">
          <p>Workspace</p>
          {WORKFLOWS.map(({ id, label, Icon }) =>
            <button key={id} type="button" aria-current={mode === id ? "page" : undefined} onClick={() => selectWorkflow(id)}>
              <Icon size={16} aria-hidden="true" /> {label}
            </button>)}
        </nav>
        {mode === "recovery" && <Start samples={samples} recent={recent} activeSample={sampleId} upload={upload}
          onDecision={startDecision} onError={setErr} />}
      </aside>
      <div className="workspace" ref={workspace}>
        <header className="top">
          <button type="button" className="icon-button sidebar-toggle" ref={navigationToggle} aria-label="Toggle sidebar" aria-controls="workbench-sidebar"
            aria-expanded={compact ? drawerOpen : !sidebarCollapsed} onClick={toggleSidebar}><LayoutPanelLeft size={17} aria-hidden="true" /></button>
          <span className="top-label">{WORKFLOWS.find(workflow => workflow.id === mode)?.label}</span>
          <div className="toolbar-actions">
            <button type="button" className="search-button" aria-label="Search workbench" aria-keyshortcuts="Control+K Meta+K"
              onClick={() => commandDialog.current?.showModal()}><Search size={16} aria-hidden="true" /><span>Search</span><kbd>Ctrl K</kbd></button>
            <button type="button" className="icon-button" aria-label={dark ? "Use light theme" : "Use dark theme"}
              onClick={() => setDark(value => !value)}>{dark ? <Sun size={18} aria-hidden="true" /> : <Moon size={18} aria-hidden="true" />}</button>
          </div>
        </header>
        <main id="workspace-content" className="workspace-main" tabIndex={-1}>
          {mode !== "media" && err && <div className="error" role="alert">{err}</div>}
          {mode === "pipeline" && <ProcurementPipelineView />}
          {mode === "vendor" && <VendorDesk />}
          {mode === "public-vendors" && <PublicVendorDiscoveryView />}
          {mode === "media" && <JobsiteMedia />}
          {mode === "site-video" && <SiteVideoView />}
          {mode === "lead-time" && <LeadTimeView />}
          {mode === "trust" && <TrustView />}
          {mode === "bids" && <BidDesk />}
          {mode === "recovery" && !d && <>
            <div className="page-heading"><h1>Recovery brief</h1>
              <p>Compare equipment options against your deadline and budget.</p></div>
            <div className="launch-grid">
              <section className="card empty">
                <h2>Start a recovery case</h2>
                <p>Check how much time an option can recover, what it costs, and who to call before committing.</p>
                <div className="empty-actions">
                  <button type="button" className="primary" disabled={!demonstration || openingDemo}
                    onClick={() => demonstration && void loadDemo(demonstration)}>
                    {openingDemo ? "Opening case…" : "Try a sample case"}
                  </button>
                  <button type="button" onClick={showUpload}><FileText size={15} aria-hidden="true" /> Use your documents</button>
                </div>
              </section>
              <section className="card recent-card">
                <h2>Recent cases</h2>
                {recent.length ? recent.slice(0, 4).map(record => <button type="button" className="recent-row" key={record.id} onClick={() => void loadSaved(record.id)}>
                  <FileText size={16} aria-hidden="true" /><strong>{record.title || record.id}</strong><span>v{record.version}</span>
                </button>) : <p className="muted">Saved recovery briefs appear here after your first run.</p>}
              </section>
            </div>
          </>}
          {mode === "recovery" && d && (
            <>
              <div className="caseline">
                <div>
                  <h1>{title.charAt(0).toUpperCase() + title.slice(1)}</h1>
                  <p className="case-meta" title={d.case_id}>Version {d.version}<span aria-hidden="true">·</span>
                    <span title={d.evidence_score_basis ?? undefined}>Evidence score {d.confidence.toFixed(2)}</span></p>
                </div>
                <button type="button" className="primary" onClick={() => downloadBrief(d)}>Download brief</button>
              </div>
              <nav className="tabs" role="tablist" aria-label="Case details" onKeyDown={(event) => {
                const index = tabs.findIndex(([key]) => key === tab);
                const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 :
                  event.key === "ArrowRight" ? (index + 1) % tabs.length :
                  event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : null;
                if (next === null) return;
                event.preventDefault();
                setTab(tabs[next][0]);
                event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
              }}>
                {tabs.map(([k, label]) => (
                  <button key={k} id={`case-tab-${k}`} type="button" role="tab" aria-selected={tab === k}
                    aria-controls="case-panel" tabIndex={tab === k ? 0 : -1}
                    className={tab === k ? "active" : undefined} onClick={() => setTab(k)}>
                    {label}{k === "findings" ? ` (${d.findings.length})` : k === "queue" && counts ? ` (${counts.questions})` : ""}
                  </button>
                ))}
              </nav>
              <section id="case-panel" role="tabpanel" aria-labelledby={`case-tab-${tab}`}>
              {tab === "overview" && <>
                <Overview d={d} onTarget={(n) => api.setTarget(d.case_id, n, d.version).then((x) => onDecision(x)).catch((e) => setErr(e.message))} />
                {d.stage_path && <details className="card">
                  <summary>Completion critical path · {d.stage_path.weeks_after_handoff} weeks after handoff</summary>
                  <ul>{d.stage_path.stages.map(stage => <li key={stage.id}>
                    {stage.id} · weeks {stage.start_offset_weeks}–{stage.finish_offset_weeks} after handoff · {stage.float_weeks === 0 ? "critical" : `${stage.float_weeks} weeks float`} · {stage.source}
                  </li>)}</ul>
                </details>}
                {d.documents.some(doc => doc.ocr_review_pages?.length) && <details className="card">
                  <summary>Review scanned pages</summary>
                  <p className="muted">OCR can help locate terms. These pages still require confirmation from the original PDF.</p>
                  {d.documents.flatMap(doc => (doc.ocr_review_pages ?? []).map(page => (
                    <p key={JSON.stringify([doc.sha256, doc.name, doc.role, doc.revision ?? null, page])}><button type="button" className="link" onClick={() =>
                      setViewer({ document: doc.name, role: doc.role, revision: doc.revision, sha256: doc.sha256, page, quote: "", verified: false })
                    }>{doc.name} · page {page}</button></p>
                  )))}
                </details>}
                <QuoteIntake key={`${d.case_id}-${d.version}`} d={d} onDecision={onDecision} />
              </>}
              {tab === "findings" && (
                <section>
                  <p className="muted">Settled: {d.settled.length} · Open: {d.open.length}. Open a finding to see the requirement beside the supplier's support.</p>
                  {d.findings.length === 0 && <p>No findings. Provide site limits (project facts or a logistics document) to screen physical constraints.</p>}
                  {d.findings.map((f) => <FindingCard key={f.key} f={f} caseId={d.case_id} onOpen={setViewer} />)}
                </section>
              )}
              {tab === "submittal" && <SubmittalTab caseId={d.case_id} key={`${d.case_id}-${d.version}`} />}
              {tab === "compare" && <CompareTable caseId={d.case_id} key={`${d.case_id}-${d.version}`} />}
              {tab === "queue" && <Queue d={d} />}
              {tab === "history" && <History d={d} sample={selectedSample ?? null} onDecision={(x) => onDecision(x)} onError={setErr} />}
              </section>
              {d.meta && <footer className="muted small">Recovery brief: {d.meta.latency_ms.toLocaleString()} ms · {d.meta.model_calls} model calls
                {d.meta.models_used.length > 0 && ` (${d.meta.models_used.join(", ")})`} · {d.meta.tokens ?? "unknown"} tokens · model API fees: {d.meta.cost_usd == null ? "not reported" : `$${d.meta.cost_usd} USD`}
                {Object.entries(d.meta.guardrail_log ?? {}).map(([key, count]) => (
                  <span key={key}> · {key.replace(/_/g, " ")} {count}</span>
                ))}
              </footer>}
            </>
          )}
        </main>
      </div>
      <dialog className="command-dialog" ref={commandDialog} aria-label="Search workbench" onClose={() => setSearch("")}>
        <div className="command-input"><Search size={17} aria-hidden="true" />
          <input type="search" aria-label="Search cases and workflows" placeholder="Search cases and workflows…" value={search} onChange={event => setSearch(event.target.value)} />
          <button type="button" className="icon-button" onClick={() => commandDialog.current?.close()}>Close</button>
        </div>
        <div className="command-results">
          {shownCommands.length === 0 && <p>No matching cases or workflows.</p>}
          {shownCommands.map(command => <button type="button" key={command.key} onClick={() => {
            commandDialog.current?.close();
            command.run();
          }}><strong>{command.label}</strong><span>{command.description}</span></button>)}
        </div>
      </dialog>
      {viewer && d && mode === "recovery" && <PageViewer key={JSON.stringify([d.case_id, viewer.sha256, viewer.page, viewer.document, viewer.role, viewer.revision ?? null])} caseId={d.case_id} ev={viewer} onClose={() => setViewer(null)} />}
    </div>
  );
}
