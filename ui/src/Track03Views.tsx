import { useEffect, useState } from "react";
import {
  api,
  type LeadTimeSampleAndResult,
  type LeadTimeScmsResults,
  type PipelineRunResult,
  type PipelineSource,
  type PublicVendorDiscoveryResult,
  type ScoreboardResults,
  type VideoTrackingResults,
} from "./api";

function renderSource(src: PipelineSource, idx: number) {
  const label = src.document
    ? `${src.document}${src.page != null ? `, p. ${src.page}` : ""}`
    : src.source || src.source_url || "Source";
  return (
    <div key={idx} className="evidence">
      <div className="evidence-meta">
        {src.source_url ? (
          <a href={src.source_url} target="_blank" rel="noreferrer">{label}</a>
        ) : (
          label
        )}
        {src.retrieved_at ? ` · retrieved ${src.retrieved_at}` : ""}
      </div>
      {src.quote && <blockquote>“{src.quote}”</blockquote>}
    </div>
  );
}

export function ProcurementPipelineView() {
  const [payloadText, setPayloadText] = useState("");
  const [result, setResult] = useState<PipelineRunResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const run = async (useSample: boolean) => {
    setBusy(true);
    setErr("");
    try {
      const payload = useSample ? await api.pipelineSample() : JSON.parse(payloadText);
      if (useSample) setPayloadText(JSON.stringify(payload, null, 2));
      setResult(await api.runPipeline(payload));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not run procurement pipeline.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Procurement pipeline">
      <div className="page-heading">
        <h1>Procurement pipeline</h1>
        <p>End-to-end chain: discover vendors → prequalify → level bids → submittal check → delivery risk → decision brief.</p>
      </div>
      <div className="card">
        <div className="empty-actions" style={{ marginTop: 0 }}>
          <button type="button" className="primary" disabled={busy} onClick={() => void run(true)}>
            {busy ? "Running pipeline…" : "Load sample"}
          </button>
        </div>
        <details style={{ marginTop: 12 }}>
          <summary>Run with custom pipeline package JSON</summary>
          <label className="field">
            Pipeline package JSON
            <textarea rows={8} value={payloadText} onChange={e => setPayloadText(e.target.value)} disabled={busy} />
          </label>
          <button type="button" disabled={busy || !payloadText.trim()} onClick={() => void run(false)}>
            Run pipeline
          </button>
        </details>
        {err && <p className="warn" role="alert">{err}</p>}
      </div>

      {result && (
        <>
          <div className="card">
            <h2>Final decision brief</h2>
            <p>
              <strong>Status:</strong> <span className="chip">{String(result.decision.status ?? "complete")}</span>{" "}
              {result.decision.vendor && <>· <strong>Vendor:</strong> {result.decision.vendor} </>}
              {result.decision.offered_model && <>({result.decision.offered_model})</>}
            </p>
            <p className="muted">
              Confidence: {result.decision.confidence != null ? `${Math.round(result.decision.confidence * 100)}%` : "—"}
              {result.decision.comparable_subtotal != null && ` · Comparable subtotal: ${result.decision.comparable_subtotal} ${result.decision.currency ?? ""}`}
              {result.decision.potential_recovery_weeks != null && ` · Potential recovery: ${result.decision.potential_recovery_weeks} weeks`}
            </p>
            {result.decision.confidence_basis && <p className="muted">{result.decision.confidence_basis}</p>}
            {Array.isArray(result.decision.needs_human) && result.decision.needs_human.length > 0 && (
              <>
                <h3>Needs human review</h3>
                <ul>
                  {result.decision.needs_human.map((item, i) => <li key={i}>{item}</li>)}
                </ul>
              </>
            )}
          </div>

          {result.steps.map((step, index) => (
            <div key={`${step.tool}-${index}`} className="card">
              <h3>
                Step {index + 1}: <code>{step.tool}</code>{" "}
                <span className="chip">{step.status.replace(/_/g, " ")}</span>
              </h3>
              <p className="muted">
                <strong>Fed from prior:</strong> {step.derived_from.length ? step.derived_from.join(", ") : "initial input"} ·{" "}
                <strong>Confidence:</strong> {step.confidence != null ? `${Math.round(step.confidence * 100)}%` : "—"}
                {step.latency_ms != null ? ` · ${step.latency_ms.toFixed(1)} ms` : ""}
              </p>
              {step.needs_human.length > 0 && (
                <div>
                  <strong>Needs human ({step.needs_human.length})</strong>
                  <ul>
                    {step.needs_human.map((n, i) => <li key={i}>{n}</li>)}
                  </ul>
                </div>
              )}
              {step.sources.length > 0 && (
                <details>
                  <summary>Evidence quotes &amp; sources ({step.sources.length})</summary>
                  <div style={{ marginTop: 8 }}>
                    {step.sources.slice(0, 8).map((src, i) => renderSource(src, i))}
                  </div>
                </details>
              )}
            </div>
          ))}
        </>
      )}
    </section>
  );
}

export function PublicVendorDiscoveryView() {
  const [category, setCategory] = useState("liquid-filled transformer");
  const [region, setRegion] = useState("Malaysia");
  const [result, setResult] = useState<PublicVendorDiscoveryResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const run = async (cat = category, reg = region) => {
    setBusy(true);
    setErr("");
    try {
      setResult(await api.discoverPublicVendorsRecorded({ category: cat, region: reg }));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not run public vendor discovery.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Public vendor discovery">
      <div className="page-heading">
        <h1>Public vendor discovery</h1>
        <p>Discover candidate suppliers from recorded Wikidata and manufacturer catalogue snapshots with source citations.</p>
      </div>
      <div className="card">
        <div className="launch-grid">
          <label className="field">
            Equipment category
            <input type="text" value={category} onChange={e => setCategory(e.target.value)} disabled={busy} />
          </label>
          <label className="field">
            Region
            <input type="text" value={region} onChange={e => setRegion(e.target.value)} disabled={busy} />
          </label>
        </div>
        <div className="empty-actions">
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              setCategory("liquid-filled transformer");
              setRegion("Malaysia");
              void run("liquid-filled transformer", "Malaysia");
            }}
          >
            {busy ? "Searching recorded sources…" : "Load sample"}
          </button>
          <button type="button" disabled={busy || !category.trim()} onClick={() => void run()}>
            Search recorded records
          </button>
        </div>
        {err && <p className="warn" role="alert">{err}</p>}
      </div>

      {result && (
        <>
          <div className="card">
            <h2>
              {result.summary}{" "}
              <span className="chip">{result.status.replace(/_/g, " ")}</span>
            </h2>
            <p className="muted">
              Confidence: {Math.round(result.confidence * 100)}% — {result.confidence_basis}
            </p>
            <p className="muted">{result.notice}</p>
            {result.needs_human.length > 0 && (
              <>
                <h3>Needs human verification</h3>
                <ul>
                  {result.needs_human.map((item, i) => <li key={i}>{item}</li>)}
                </ul>
              </>
            )}
          </div>

          <div className="card table-scroll">
            <h3>Candidates ({result.candidates.length})</h3>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Rank / Legal name</th>
                  <th>Region</th>
                  <th>Confidence</th>
                  <th>Matched capabilities</th>
                  <th>Sources</th>
                  <th>Needs human</th>
                </tr>
              </thead>
              <tbody>
                {result.candidates.map((c, idx) => {
                  const primarySource = c.sources?.[0];
                  return (
                    <tr key={`${c.legal_name}-${idx}`}>
                      <th scope="row">
                        {c.rank != null ? `#${c.rank} ` : ""}{c.legal_name}
                        {c.website && (
                          <div>
                            <a href={c.website} target="_blank" rel="noreferrer" className="muted">{c.website}</a>
                          </div>
                        )}
                      </th>
                      <td>{c.region?.length ? c.region.join(", ") : "—"}</td>
                      <td>{Math.round(c.confidence * 100)}%</td>
                      <td>
                        {c.matched_capabilities.map((m, i) => (
                          <div key={i}>
                            <strong>{m.value}</strong>
                            {m.quote && <div className="muted">“{m.quote}”</div>}
                          </div>
                        ))}
                      </td>
                      <td>
                        {primarySource ? (
                          <a href={primarySource.url} target="_blank" rel="noreferrer">{c.wikidata_id ?? primarySource.kind}</a>
                        ) : "—"}
                        {primarySource?.retrieved_at && <div className="muted">{primarySource.retrieved_at}</div>}
                      </td>
                      <td>
                        <ul>
                          {c.needs_human.map((n, i) => <li key={i}>{n}</li>)}
                        </ul>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

export function SiteVideoView() {
  const [data, setData] = useState<VideoTrackingResults | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = async () => {
    setBusy(true);
    setErr("");
    try {
      setData(await api.videoTrackingResults());
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not load recorded video tracking results.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  return (
    <section aria-label="Site video tracking">
      <div className="page-heading">
        <h1>Site video</h1>
        <p>Recorded MediaPipe object + pose tracking results on real licensed job-site and warehouse clips.</p>
      </div>
      <div className="card">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
          <div>
            <strong>Recorded run on this hardware</strong>
            {data && <p className="muted" style={{ margin: "4px 0 0" }}>{data.hardware}</p>}
          </div>
          <button type="button" disabled={busy} onClick={() => void load()}>
            {busy ? "Loading…" : "Reload recorded run"}
          </button>
        </div>
        {err && <p className="warn" role="alert">{err}</p>}
      </div>

      {data && data.clips.map(clip => (
        <div key={clip.id} className="card">
          <h3>
            {clip.filename} <span className="chip">{clip.measured_fps.toFixed(2)} fps</span>
          </h3>
          <p className="muted">
            <strong>Author:</strong> {clip.author} · <strong>License:</strong>{" "}
            <a href={clip.license_url} target="_blank" rel="noreferrer">{clip.license_name}</a> ·{" "}
            <strong>Source:</strong>{" "}
            <a href={clip.page_url} target="_blank" rel="noreferrer">Clip page</a>
          </p>
          <p className="muted">
            Duration: {clip.duration_seconds}s · Frames processed: {clip.frame_count} · Backend: {clip.decode_backend}
          </p>

          {clip.tracks.length > 0 && (
            <div className="table-scroll" style={{ marginTop: 10 }}>
              <h4>Tracks timeline ({clip.tracks.length})</h4>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Track ID</th>
                    <th>Label</th>
                    <th>First timestamp</th>
                    <th>Last timestamp</th>
                    <th>Frames</th>
                  </tr>
                </thead>
                <tbody>
                  {clip.tracks.map((tr, idx) => {
                    const t0 = tr.first_timestamp ?? tr.first_timestamp_s;
                    const t1 = tr.last_timestamp ?? tr.last_timestamp_s;
                    return (
                      <tr key={`${tr.track_id ?? tr.id ?? idx}`}>
                        <td>{tr.track_id ?? tr.id ?? `T-${idx + 1}`}</td>
                        <td>{tr.label}</td>
                        <td>{t0 != null ? `${t0.toFixed(2)}s` : "—"}</td>
                        <td>{t1 != null ? `${t1.toFixed(2)}s` : "—"}</td>
                        <td>{tr.frame_count}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {clip.findings.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <h4>Findings with timestamps ({clip.findings.length})</h4>
              <ul>
                {clip.findings.map((f, idx) => {
                  const ts = f.timestamps?.length
                    ? f.timestamps.join(", ")
                    : f.timestamp_s != null
                      ? `${f.timestamp_s.toFixed(2)}s`
                      : f.start_s != null && f.end_s != null
                        ? `${f.start_s.toFixed(2)}s–${f.end_s.toFixed(2)}s`
                        : "—";
                  return (
                    <li key={idx}>
                      <code>{ts}</code>{" "}
                      <strong>{f.kind ?? f.label ?? "finding"}</strong>:{" "}
                      {f.summary ?? f.message ?? JSON.stringify(f)}
                      {f.reason ? <div className="muted">{f.reason}</div> : null}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

export function LeadTimeView() {
  const [forecast, setForecast] = useState<LeadTimeSampleAndResult | null>(null);
  const [scms, setScms] = useState<LeadTimeScmsResults | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    void api.leadTimeScmsResults().then(setScms).catch(() => {});
  }, []);

  const runSample = async () => {
    setBusy(true);
    setErr("");
    try {
      const sample = await api.leadTimeSample();
      const res = await api.forecastLeadTime(sample);
      setForecast(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not run lead-time forecast.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Lead-time forecast and SCMS calibration">
      <div className="page-heading">
        <h1>Lead-time</h1>
        <p>Conformal supplier lead-time interval forecasting and USAID SCMS walk-forward calibration.</p>
      </div>

      <div className="card">
        <h2>Supplier lead-time forecast</h2>
        <p className="muted">Compute chronological split-conformal intervals from historical PO delivery receipts.</p>
        <button type="button" className="primary" disabled={busy} onClick={() => void runSample()}>
          {busy ? "Forecasting…" : "Load sample"}
        </button>
        {err && <p className="warn" role="alert">{err}</p>}

        {forecast && (
          <div style={{ marginTop: 14 }}>
            <p>
              <strong>Point estimate (P50):</strong>{" "}
              {forecast.estimate_days != null ? `${forecast.estimate_days.toFixed(1)} days (${(forecast.estimate_days / 7).toFixed(1)} weeks)` : "—"} ·{" "}
              <strong>Calibrated band (P10–P90):</strong>{" "}
              {forecast.interval_days
                ? `${forecast.interval_days[0]}–${forecast.interval_days[1]} days (${(forecast.interval_days[0] / 7).toFixed(1)}–${(forecast.interval_days[1] / 7).toFixed(1)} weeks)`
                : forecast.interval_reason}
            </p>
            <p className="muted">
              Fit level: {forecast.fit ?? "—"} · Eligible orders: {forecast.eligible_orders} · Calibration residuals:{" "}
              {forecast.interval_calibration_rows} (target coverage{" "}
              {forecast.interval_target_coverage != null ? `${Math.round(forecast.interval_target_coverage * 100)}%` : "—"})
            </p>
            <p className="muted">{forecast.confidence_basis}</p>
            {forecast.needs_human.length > 0 && (
              <ul>
                {forecast.needs_human.map((n, i) => <li key={i}>{n}</li>)}
              </ul>
            )}
          </div>
        )}
      </div>

      {scms && (
        <div className="card">
          <h2>SCMS walk-forward calibration ({scms.overall.n.toLocaleString()} holdout shipments)</h2>
          <p className="muted">
            Dataset: {scms.dataset} · License: {scms.license} · Holdout start: {scms.holdout_start} · Target coverage:{" "}
            {Math.round(scms.nominal_coverage * 100)}%
          </p>

          <div className="launch-grid" style={{ marginTop: 12 }}>
            <div className="card" style={{ marginBottom: 0 }}>
              <h3>Uncalibrated coverage</h3>
              <p style={{ fontSize: 22, fontWeight: 700, margin: "4px 0" }}>
                {(scms.overall.before_coverage * 100).toFixed(1)}% ({scms.overall.before_coverage.toFixed(2)})
              </p>
              <div style={{ height: 10, background: "var(--line)", borderRadius: 999, overflow: "hidden" }}>
                <div style={{ width: `${Math.min(100, scms.overall.before_coverage * 100)}%`, height: "100%", background: "var(--amber)" }} />
              </div>
              <p className="muted" style={{ marginTop: 8 }}>
                Mean width: {scms.overall.before_mean_width_weeks.toFixed(2)} wks · P50 MAE: {scms.overall.before_p50_mae_weeks.toFixed(2)} wks
              </p>
            </div>
            <div className="card" style={{ marginBottom: 0 }}>
              <h3>Conformal calibrated coverage</h3>
              <p style={{ fontSize: 22, fontWeight: 700, margin: "4px 0" }}>
                {(scms.overall.after_coverage * 100).toFixed(1)}% ({scms.overall.after_coverage.toFixed(2)})
              </p>
              <div style={{ height: 10, background: "var(--line)", borderRadius: 999, overflow: "hidden" }}>
                <div style={{ width: `${Math.min(100, scms.overall.after_coverage * 100)}%`, height: "100%", background: "var(--green)" }} />
              </div>
              <p className="muted" style={{ marginTop: 8 }}>
                Mean width: {scms.overall.after_mean_width_weeks.toFixed(2)} wks · P50 MAE: {scms.overall.after_p50_mae_weeks.toFixed(2)} wks
              </p>
            </div>
          </div>

          {scms.by_shipment_mode && (
            <div className="table-scroll" style={{ marginTop: 14 }}>
              <h3>Breakdown by shipment mode</h3>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Mode</th>
                    <th>Shipments</th>
                    <th>Before coverage</th>
                    <th>After coverage</th>
                    <th>P50 MAE (wks)</th>
                    <th>Calibrated width (wks)</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(scms.by_shipment_mode).map(([mode, row]) => (
                    <tr key={mode}>
                      <th scope="row">{mode}</th>
                      <td>{row.n}</td>
                      <td>{(row.before_coverage * 100).toFixed(1)}%</td>
                      <td>{(row.after_coverage * 100).toFixed(1)}%</td>
                      <td>{row.after_p50_mae_weeks.toFixed(2)}</td>
                      <td>{row.after_mean_width_weeks.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export function TrustView() {
  const [data, setData] = useState<ScoreboardResults | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    void api.scoreboardResults().then(setData).catch(e => {
      setErr(e instanceof Error ? e.message : "Could not load evaluation scoreboard.");
    });
  }, []);

  const measuredSets = data?.sets.filter(s => s.cases != null || s.accuracy != null) ?? [];
  const adversarialNames = new Set([
    "false-approval-checks",
    "submittal-stress",
    "tracking-stress",
    "tracking-occlusion",
    "round1-failure-disposition",
    "independent-round1",
    "independent-round2",
    "blind-outcome-audit",
  ]);
  const adversarialSets = measuredSets.filter(s => adversarialNames.has(s.name));

  return (
    <section aria-label="Evaluation scoreboard and trust">
      <div className="page-heading">
        <h1>Trust &amp; evaluation</h1>
        <p>Verified deterministic benchmark scoreboard and adversarial safety checks.</p>
      </div>
      {err && <p className="warn" role="alert">{err}</p>}

      {data && (
        <>
          <div className="card">
            <h2>Adversarial &amp; false-approval summary</h2>
            <p className="muted">
              Run mode: {data.mode} · Ran at: {data.ran_at_utc}
            </p>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Suite</th>
                    <th>Cases / Checks</th>
                    <th>Passed</th>
                    <th>Accuracy</th>
                    <th>False approvals</th>
                  </tr>
                </thead>
                <tbody>
                  {adversarialSets.map(s => (
                    <tr key={s.name}>
                      <th scope="row">{s.name}</th>
                      <td>{s.cases ?? "—"}</td>
                      <td>{s.passed ?? "—"}</td>
                      <td>{s.accuracy != null ? `${(s.accuracy * 100).toFixed(2)}%` : "—"}</td>
                      <td>{s.false_approvals != null ? s.false_approvals : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card table-scroll">
            <h2>Full benchmark scoreboard ({measuredSets.length} measured sets)</h2>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Benchmark set</th>
                  <th>Cases</th>
                  <th>Passed</th>
                  <th>Accuracy</th>
                  <th>False approvals</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {measuredSets.map(s => (
                  <tr key={s.name}>
                    <th scope="row">{s.name}</th>
                    <td>{s.cases ?? "—"}</td>
                    <td>{s.passed ?? "—"}</td>
                    <td>{s.accuracy != null ? `${(s.accuracy * 100).toFixed(2)}%` : "—"}</td>
                    <td>{s.false_approvals != null ? s.false_approvals : "—"}</td>
                    <td><span className="chip">{s.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
