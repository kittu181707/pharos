import { useEffect, useRef, useState } from "react";
import type { CaptureMode } from "./captureMedia";
import { captureConstraints, kindsForMode, mimeFor, runCapture, stopDevices } from "./captureMedia";
import type { MediaCapability, MediaResult, UploadKind } from "./nativeMediaApi";
import { ACCEPTED_MEDIA, analyzeMedia, mediaCapability, trackLabel, trackToMedia, uploadToMedia } from "./nativeMediaApi";

const MAX_RESULTS = 8;
type State = "idle" | "permission" | "recording" | "backpressure" | "draining" | "upload";
type EvidenceItem = {
  id: number; label: string; blob: Blob; result: MediaResult; start?: number; end?: number;
};

function time(value: number | null, places = 2) {
  return value === null ? "Unknown" : `${value.toFixed(places)} s`;
}

function pretty(status: string) {
  return status.replace(/_/g, " ");
}

function MediaPlayback({ blob }: { blob: Blob }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const next = URL.createObjectURL(blob);
    setFailed(false);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  if (!url) return null;
  if (failed) return <p className="muted">This browser could not play the original. Review it in a player that supports its format.</p>;
  const family = blob.type.split("/")[0];
  if (family === "audio") return <audio controls src={url} preload="none" onError={() => setFailed(true)} aria-label="Original audio recording" />;
  if (family === "video") return <video controls playsInline src={url} preload="none" onError={() => setFailed(true)} aria-label="Original video recording" />;
  if (family === "image") return <img src={url} onError={() => setFailed(true)} alt="Original jobsite photo" />;
  return <p className="muted">This browser does not identify this original format for playback.</p>;
}

function ClipEvidence({ item }: { item: EvidenceItem }) {
  const { result } = item;
  const [frameIndex, setFrameIndex] = useState(0);
  const frame = result.visual_evidence[frameIndex];
  const coverage = result.visual_coverage;
  const clipStatus = "Review only";
  return <article className="media-evidence card" aria-label={item.label}>
    <header className="media-row media-spread">
      <div><h3>{item.label}</h3>
        {item.start !== undefined && item.end !== undefined &&
          <p className="muted">Capture range approximately {time(item.start / 1000)} to {time(item.end / 1000)} into this session</p>}
      </div>
      <span className="media-pill">{clipStatus}</span>
    </header>
    <p><strong>{pretty(result.processing_status)}</strong> · Clip duration {time(result.duration_sec)}</p>
    <p>{result.human_handoff_reason}</p>
    {coverage && <p>{coverage.sampled_frames} sampled frames · {coverage.anonymous_track_count} anonymous clip-only tracks
      {coverage.longest_sample_gap_sec !== null && <> · longest gap {time(coverage.longest_sample_gap_sec, 3)}</>}</p>}
    {frame && <section aria-label="Timestamped frame evidence" className="media-frame">
      <label className="media-field">Evidence frame
        <select value={frameIndex} onChange={event => setFrameIndex(Number(event.target.value))}>
          {result.visual_evidence.map((row, i) => <option key={i} value={i}>
            {row.timestamp_sec === null ? "Still image" : time(row.timestamp_sec, 3)}{row.frame_index !== null && ` · frame ${row.frame_index}`}
          </option>)}
        </select>
      </label>
      {frame.annotated_preview_base64 && /^[A-Za-z0-9+/]+={0,2}$/.test(frame.annotated_preview_base64) &&
        <img src={`data:image/jpeg;base64,${frame.annotated_preview_base64}`}
          alt={`Analyzed evidence frame at ${time(frame.timestamp_sec, 3)} with available local overlays`} />}
      <p>OCR {pretty(frame.ocr_status)} · Objects {pretty(frame.objects_status)} · Pose {pretty(frame.pose_status)}</p>
      {(frame.withheld_objects > 0 || frame.withheld_poses > 0) &&
        <p>{frame.withheld_objects} uncertain objects and {frame.withheld_poses} uncertain poses withheld.</p>}
      {(frame.text_boxes.length > 0 || frame.object_boxes.length > 0 || frame.body_poses.length > 0) &&
        <ul className="media-findings">
          {frame.text_boxes.length > 0 && <li>Visible text (unverified): {frame.text_boxes.map(row => row.text).join(" ")}</li>}
          {frame.object_boxes.length > 0 && <li>Objects (estimates): {frame.object_boxes.map(row =>
            row.track_id ? `${row.category} [${row.track_id}]` : row.category).join(", ")}</li>}
          {frame.body_poses.length > 0 && <li>{frame.body_poses.length} estimated body poses</li>}
        </ul>}
      {frame.frame_sha256 && <details><summary>Frame source fingerprint</summary><code>{frame.frame_sha256}</code></details>}
    </section>}
    {!!result.nameplate_facts?.length && <section aria-label="Nameplate fields for review">
      <h4>Nameplate fields for review</h4>
      <ul className="media-observations">
        {result.nameplate_facts.map(fact => <li key={fact.fact_id}>
          <strong>{pretty(fact.field)}: {fact.value}{fact.unit ? ` ${fact.unit}` : ""}</strong>
          <p className="muted">Photo OCR: {fact.quote}</p>
        </li>)}
      </ul>
    </section>}
    {result.observations.length > 0 && <section aria-label="Machine observations">
      <h4>Machine observations{result.speech_model_version ? ` · ${result.speech_model_version}` : ""}</h4>
      <ul className="media-observations">
        {result.observations.slice(0, 30).map((row, i) => <li key={i}>
          <span className="muted">{row.start_sec !== null ? `${time(row.start_sec)}–${time(row.end_sec)} in clip`
            : row.frame_index !== null ? `Frame ${row.frame_index}` : row.method}</span>
          <p>{row.text}{row.critical_readback_required && <strong> · Confirm critical words against {row.method === "tesseract" ? "the source frame" : "the audio"}</strong>}</p>
        </li>)}
      </ul>
      {result.observations.length > 30 && <p className="muted">Showing the first 30 observations.</p>}
    </section>}
    <details className="media-original">
      <summary>Play or inspect original</summary>
      <MediaPlayback blob={item.blob} />
      {result.sources.map(source => <p key={source.sha256}>
        {source.filename}<br /><code>{source.sha256}</code>
      </p>)}
    </details>
  </article>;
}

export default function JobsiteMedia() {
  const [key, setKey] = useState("");
  const [state, setState] = useState<State>("idle");
  const [capability, setCapability] = useState<MediaCapability | null>(null);
  const [checking, setChecking] = useState(true);
  const [mode, setMode] = useState<CaptureMode>("both");
  const [liveAnalysis, setLiveAnalysis] = useState<Partial<Record<CaptureMode, "timeline" | "tracking">>>({});
  const videoMode = liveAnalysis[mode] ?? (mode === "camera" ? "tracking" : "timeline");
  const [selectedFrame, setSelectedFrame] = useState("0");
  const [analysis, setAnalysis] = useState<"selected_frame" | "timeline" | "tracking">("timeline");
  const [visualModels, setVisualModels] = useState(true);
  const [preview, setPreview] = useState<MediaStream | null>(null);
  const [status, setStatus] = useState("");
  const [issue, setIssue] = useState("");
  const [gaps, setGaps] = useState<{ start: number; end: number }[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [uploadKind, setUploadKind] = useState<UploadKind>("auto");
  const [items, setItems] = useState<EvidenceItem[]>([]);
  const [evicted, setEvicted] = useState(0);
  const session = useRef<ReturnType<typeof runCapture> | null>(null);
  const action = useRef<AbortController | null>(null);
  const auth = useRef<AbortController | null>(null);
  const here = useRef(false);
  const id = useRef(0);
  const resultCount = useRef(0);
  const previewElement = useRef<HTMLVideoElement | null>(null);
  const fileElement = useRef<HTMLInputElement | null>(null);

  function addResult(item: Omit<EvidenceItem, "id">) {
    const current = ++id.current;
    if (++resultCount.current > MAX_RESULTS) setEvicted(resultCount.current - MAX_RESULTS);
    setItems(previous => [{ ...item, id: current }, ...previous].slice(0, MAX_RESULTS));
  }

  async function checkAccess(value = "") {
    auth.current?.abort();
    const job = new AbortController();
    auth.current = job;
    setChecking(true);
    setIssue("");
    setCapability(null);
    const timer = window.setTimeout(() => job.abort(), 7000);
    try {
      const reply = await mediaCapability(value.trim(), job.signal);
      if (!here.current || auth.current !== job) return;
      setCapability(reply);
      if (value.trim() && !reply.authorized && reply.mode === "private") setIssue("Access token not accepted.");
    } catch (error) {
      if (here.current && auth.current === job) {
        setIssue(job.signal.aborted ? "The media availability check timed out." : error instanceof TypeError ?
          "Could not reach the Pharos media service." : message(error));
      }
    } finally {
      window.clearTimeout(timer);
      if (here.current && auth.current === job) setChecking(false);
    }
  }

  useEffect(() => {
    here.current = true;
    void checkAccess();
    const onVisibility = () => {
      if (document.visibilityState !== "hidden") return;
      if (session.current) {
        session.current.stop("hidden");
        setState("draining");
        setStatus("Camera and microphone off. Finishing captured clips.");
      } else if (action.current?.signal && !action.current.signal.aborted) {
        action.current.abort();
      }
    };
    const onLeave = () => {
      action.current?.abort();
      session.current?.stop("cancel");
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onLeave);
    return () => {
      here.current = false;
      auth.current?.abort();
      onLeave();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", onLeave);
    };
  }, []);

  useEffect(() => {
    const video = previewElement.current;
    if (!video) return;
    video.srcObject = preview;
    return () => { video.srcObject = null; };
  }, [preview]);

  function stopCapture() {
    if (session.current) {
      session.current.stop();
      setState("draining");
      setStatus("Camera and microphone off. Finishing captured clips.");
    } else {
      action.current?.abort();
      action.current = null;
      setState("idle");
      setStatus("Device permission request canceled. A late permission grant won’t start capture.");
    }
  }

  async function startCapture() {
    if (!capability?.authorized || action.current) return;
    setIssue("");
    if ((mode !== "camera" && (capability.speech_configured === false || capability.audio_decoder_available === false)) ||
        (mode !== "microphone" && capability.video_decoder_available === false)) {
      setIssue("A required media engine is not configured. Choose another mode or ask the operator to enable it before recording.");
      return;
    }
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      setIssue("Live capture needs a secure context (HTTPS or localhost) and camera or microphone support.");
      return;
    }
    if (kindsForMode(mode).some(kind => {
      const mime = mimeFor(kind);
      return !mime || (mime.startsWith("audio/mp4") && !capability.audio_formats?.includes("mp4"));
    })) {
      setIssue("This browser and server do not share a supported recording format for this mode. Try another browser, microphone-only mode, or an upload.");
      return;
    }
    const job = new AbortController();
    action.current = job;
    setGaps([]);
    setState("permission");
    setStatus("Waiting for browser permission. Recording has not started.");
    try {
      const stream = await navigator.mediaDevices.getUserMedia(captureConstraints(mode));
      if (!here.current || job.signal.aborted || document.visibilityState === "hidden") {
        stopDevices(stream);
        if (here.current && action.current === job) setStatus("Capture did not start. Return to this tab and try again.");
        return;
      }
      const runner = runCapture(stream, mode, {
        onPreview: stream => { if (here.current && !job.signal.aborted) setPreview(stream); },
        onPhase: (phase, segment) => {
          if (!here.current || job.signal.aborted) return;
          setState(phase);
          if (phase === "recording") setStatus(`Recording segment ${segment}. Results appear as each short clip finishes.`);
          else if (phase === "backpressure") setStatus("Recording paused while analysis catches up. The current camera preview is not being analyzed.");
          else setStatus("Devices off. Finishing analysis of captured clips.");
        },
        onGap: (start, end) => {
          if (here.current && !job.signal.aborted) setGaps(previous => [...previous, { start, end }]);
        },
        sendSegment: async (segment, signal) => {
          for (const track of segment.tracks) {
            if (signal.aborted) return;
            const source = trackToMedia(track, segment.index, videoMode, visualModels);
            const result = await analyzeMedia(source, key.trim(), signal);
            if (here.current && !signal.aborted && !job.signal.aborted) {
              addResult({ label: `${trackLabel(track.kind)} clip ${segment.index}`, blob: track.blob, result,
                start: track.start, end: track.end });
            }
            if (result.processing_status === "busy") throw new Error("The analysis service is busy. Live capture stopped; start again when the service is ready.");
          }
        },
      });
      session.current = runner;
      const completion = await runner.done;
      if (here.current && !job.signal.aborted) {
        const end = completion.reason === "hidden" ? "Capture stopped when the tab was hidden."
          : completion.reason === "device" ? "Capture stopped because a device disconnected."
          : completion.reason === "limit" ? "Capture reached the two-minute safety limit."
          : "Capture stopped.";
        setStatus([end, `${completion.submitted} clips submitted.`, completion.discarded ? "Very short or empty clips were skipped." : "",
          completion.paused ? "Analysis fell behind in this session; recording has gaps." : ""].filter(Boolean).join(" "));
      }
    } catch (error) {
      if (here.current && !job.signal.aborted && action.current === job) {
        setIssue(error instanceof DOMException && error.name === "NotAllowedError"
          ? "Camera or microphone permission was denied. Allow it in browser settings, or upload a file."
          : error instanceof DOMException && error.name === "NotFoundError"
            ? "A required camera or microphone was not found. Choose a different capture mode or upload a file."
            : message(error));
        setStatus("No device is recording.");
      }
    } finally {
      if (action.current === job) {
        action.current = null;
        session.current = null;
        if (here.current) { setState("idle"); setPreview(null); }
      }
    }
  }

  async function analyzeUpload() {
    if (!file || !capability?.authorized || action.current) return;
    const job = new AbortController();
    action.current = job;
    setState("upload");
    setIssue("");
    setStatus("Analyzing your file.");
    try {
      const source = uploadToMedia(file, uploadKind, analysis, visualModels, selectedFrame === "" ? NaN : Number(selectedFrame));
      const result = await analyzeMedia(source, key.trim(), job.signal);
      if (here.current && !job.signal.aborted) {
        addResult({ label: `Upload: ${file.name}`, blob: source.blob, result });
        setStatus("Upload analysis finished. Review the result against the source.");
      }
    } catch (error) {
      if (here.current && !job.signal.aborted) {
        setIssue(message(error));
        setStatus("Upload analysis did not finish.");
      }
    } finally {
      if (action.current === job) {
        action.current = null;
        if (here.current) {
          setState("idle");
          if (job.signal.aborted) setStatus("Upload analysis canceled.");
        }
      }
    }
  }

  const enabled = capability?.authorized === true && !checking;
  const working = state !== "idle";
  return <section aria-label="Jobsite media workbench">
    <div className="page-heading">
      <h1>Jobsite media</h1>
      <p>Capture or upload clips to review speech, labels, objects and body poses with source evidence.</p>
    </div>
    <section className="card media-status" aria-label="Media service">
      {checking ? <p>Checking native media availability…</p>
        : enabled ? <p><strong>{capability.mode === "private" ? "Private server connected" : "Local Pharos connected"}</strong> · Clips go only to this Pharos origin.</p>
        : <p><strong>Native media unavailable</strong> · Use the local or authenticated private media profile.</p>}
      {enabled && <p className="muted">
        {[[capability.video_decoder_available, "Video decoder"], [capability.audio_decoder_available, "Audio decoder"], [capability.ocr_available, "OCR"],
          [capability.speech_configured, "Speech"], [capability.object_detection_configured, "Objects"],
          [capability.pose_configured, "Pose"]].filter(([ready]) => typeof ready === "boolean")
          .map(([ready, label]) => `${label}: ${ready ? "configured" : "not configured"}`).join(" · ")}
      </p>}
      {capability?.mode === "private" && !enabled && !checking && <form className="media-row" onSubmit={event => {
        event.preventDefault();
        void checkAccess(key);
      }}>
        <label className="media-field">Private access token
          <input type="password" autoComplete="off" value={key} onChange={event => setKey(event.target.value)} required />
        </label>
        <button type="submit">Connect private media</button>
      </form>}
      {capability?.mode === "private" && enabled &&
        <button type="button" disabled={working} onClick={() => {
          setKey(""); setItems([]); setEvicted(0); resultCount.current = 0; setFile(null); setStatus("");
          if (fileElement.current) fileElement.current.value = "";
          void checkAccess();
        }}>Disconnect private media</button>}
      {!capability && !checking && <button type="button" onClick={() => void checkAccess(key)}>Check service again</button>}
    </section>
    <p className="muted media-notice">Record only with permission. Recording begins only after you select Start and grant browser access. Results and originals are held in this tab until cleared or you leave. They do not enter a procurement decision.</p>
    <fieldset className="media-settings" disabled={!enabled || working}>
      <label><input type="checkbox" checked={visualModels} onChange={event => setVisualModels(event.target.checked)} /> Analyze objects and body pose (when configured)</label>
    </fieldset>
    <div className="media-layout">
      <section aria-label="Live capture" className="card">
        <h2>Live capture</h2>
        <p>Short clips are analyzed as you go, not a continuous stream. Camera and microphone use separate files. Track IDs reset each clip and never identify a person.</p>
        <fieldset className="media-settings" disabled={!enabled || working}>
          <label className="media-field">Capture mode
            <select value={mode} onChange={event => setMode(event.target.value as CaptureMode)}>
              <option value="both">Camera and microphone</option><option value="camera">Camera only</option>
              <option value="microphone">Microphone only</option>
            </select>
          </label>
          {mode !== "microphone" && <label className="media-field">Live video analysis
            <select value={videoMode} onChange={event => setLiveAnalysis(previous => ({ ...previous, [mode]: event.target.value as typeof videoMode }))}>
              <option value="tracking">Dense anonymous tracking</option><option value="timeline">Faster timeline</option>
            </select>
          </label>}
        </fieldset>
        <div className="media-row">
          {!working || state === "upload"
            ? <button type="button" className="primary" disabled={!enabled || working} onClick={() => void startCapture()}>Start live capture</button>
            : <button type="button" className="primary" disabled={state === "draining"} onClick={stopCapture}>Stop live capture</button>}
        </div>
        {preview && mode !== "microphone" && <figure className="media-live">
          <video ref={previewElement} autoPlay muted playsInline aria-label="Live camera preview" />
          <figcaption>Live camera preview only. Analysis is shown on timestamped evidence below, never on the current view.</figcaption>
        </figure>}
        {preview && mode !== "camera" && <p><span className="media-pill">Microphone on</span> No live playback.</p>}
      </section>
      <section aria-label="Upload media" className="card">
        <h2>Upload media</h2>
        <p>Audio: WAV, MP3, WebM/Opus, M4A/MP4 AAC. Video: MP4/MOV H.264, WebM VP8/VP9, IVF VP8. Photos: JPEG, PNG. For a video’s audio, upload it as a separate audio track.</p>
        <form onSubmit={event => { event.preventDefault(); void analyzeUpload(); }}>
          <fieldset className="media-settings" disabled={!enabled || working}>
            <label className="media-field">Media file
              <input ref={fileElement} type="file" accept={ACCEPTED_MEDIA} onChange={event => setFile(event.target.files?.[0] ?? null)} />
            </label>
            <label className="media-field">Upload format
              <select value={uploadKind} onChange={event => setUploadKind(event.target.value as UploadKind)}>
                <option value="auto">Detect from file</option><option value="camera">Video</option>
                <option value="microphone">Audio</option><option value="photo">Photo</option>
              </select>
            </label>
            {(uploadKind === "auto" || uploadKind === "camera") && <label className="media-field">Uploaded video analysis
              <select value={analysis} onChange={event => setAnalysis(event.target.value as typeof analysis)}>
                <option value="timeline">Timeline</option><option value="tracking">Dense tracking (up to 6 seconds)</option>
                <option value="selected_frame">Select a frame</option>
              </select>
            </label>}
            {analysis === "selected_frame" && (uploadKind === "auto" || uploadKind === "camera") &&
              <label className="media-field">Video frame index (0 starts at the first frame)
                <input type="number" min={0} max={11} value={selectedFrame}
                  onChange={event => setSelectedFrame(event.target.value)} />
              </label>}
          </fieldset>
          {state === "upload" ? <button type="button" onClick={() => action.current?.abort()}>Cancel upload analysis</button>
            : <button className="primary" type="submit" disabled={!enabled || working || !file}>Analyze upload</button>}
        </form>
      </section>
    </div>
    <p className="media-live-status" role="status">{status}</p>
    {issue && <div className="error" role="alert">{issue}</div>}
    {gaps.length > 0 && <details className="card" aria-label="Recording gaps">
      <summary>{gaps.length} recording {gaps.length === 1 ? "gap" : "gaps"} while analysis caught up</summary>
      <ul>{gaps.map(({ start, end }) => <li key={start}>Approximately {time(start / 1000)} to {time(end / 1000)} into this session</li>)}</ul>
    </details>}
    <section aria-label="Media review results">
      <div className="media-row media-spread">
        <h2>Review results</h2>
        {items.length > 0 && <button type="button" onClick={() => { setItems([]); resultCount.current = 0; setEvicted(0); }}>Clear results</button>}
      </div>
      {evicted > 0 && <p className="muted">Showing the latest {MAX_RESULTS} results. {evicted} earlier results were released.</p>}
      {items.length ? items.map(item => <ClipEvidence key={item.id} item={item} />)
        : <p className="muted">Captured and uploaded clips will appear here.</p>}
    </section>
  </section>;
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : "Capture or analysis could not finish.";
}
