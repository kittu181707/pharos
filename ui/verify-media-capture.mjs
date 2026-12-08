import assert from "node:assert/strict";
import { captureConstraints, mimeFor, runCapture } from "./src/captureMedia.ts";
import { analyzeMedia, mediaCapability, trackToMedia, uploadToMedia } from "./src/nativeMediaApi.ts";

let now = 0;
let clockId = 0;
let failStop = false;
let support = type => type.includes("webm");
let starts = [];
const timers = new Map();
const setTimer = (fn, delta) => { const id = ++clockId; timers.set(id, [now + delta, fn]); return id; };
const clearTimer = id => timers.delete(id);
Object.defineProperty(globalThis, "performance", { value: { now: () => now }, configurable: true });
globalThis.window = { setTimeout: setTimer, clearTimeout: clearTimer };
class Track extends EventTarget {
  constructor(kind) { super(); this.kind = kind; this.readyState = "live"; }
  stop() { this.readyState = "ended"; }
}
class Stream {
  constructor(tracks) { this.tracks = tracks; }
  getTracks() { return this.tracks; }
}
class Recorder {
  static isTypeSupported(type) { return support(type); }
  constructor(stream, options) {
    assert.equal(stream.getTracks().length, 1);
    this.track = stream.getTracks()[0];
    this.mimeType = options.mimeType;
    this.state = "inactive";
  }
  start(...args) {
    assert.deepEqual(args, [], "must produce a standalone file, not timeslice fragments");
    starts.push([now, this.track.kind, this.mimeType]);
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    if (failStop) return;
    queueMicrotask(() => {
      this.ondataavailable({ data: new Blob(["fake container"]) });
      this.onstop();
    });
  }
}
globalThis.MediaStream = Stream;
globalThis.MediaRecorder = Recorder;
const flush = async () => { for (let i = 0; i < 18; i++) await Promise.resolve(); };
async function advance(amount) {
  const target = now + amount;
  for (;;) {
    const next = [...timers].filter(([, [due]]) => due <= target).sort((a, b) => a[1][0] - b[1][0])[0];
    if (!next) break;
    timers.delete(next[0]);
    now = next[1][0];
    next[1][1]();
    await flush();
  }
  now = target;
  await flush();
}
const tracks = mode => new Stream(({ both: ["audio", "video"], camera: ["video"], microphone: ["audio"] })[mode].map(type => new Track(type)));
function reset() {
  assert.equal(timers.size, 0);
  now = 0;
  starts = [];
  failStop = false;
}
function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function observe(sendSegment = async () => {}) {
  const preview = [], phases = [], segments = [], gaps = [];
  return {
    preview, phases, segments, gaps,
    callback: {
      onPreview: stream => preview.push(stream),
      onPhase: phase => phases.push(phase),
      onGap: (start, end) => gaps.push([start, end]),
      sendSegment: async (segment, signal) => { segments.push(segment); await sendSegment(segment, signal); },
    },
  };
}

// No video permissions in microphone-only mode or audio permissions in camera-only mode.
assert.equal(captureConstraints("microphone").video, false);
assert.equal(captureConstraints("camera").audio, false);
assert.ok(captureConstraints("both").audio && captureConstraints("both").video);

// A slower consumer gets exactly one queued batch; real gaps are reported.
{
  reset();
  const gate = deferred();
  const sample = observe(async ({ index }) => { if (index === 1) await gate.promise; });
  const stream = tracks("both");
  const session = runCapture(stream, "both", sample.callback);
  await advance(10_000);
  assert.deepEqual(starts.map(row => row.slice(0, 2)), [[0, "audio"], [0, "video"], [4000, "audio"], [4000, "video"]]);
  assert.equal(sample.segments.length, 1);
  assert.deepEqual(sample.phases, ["recording", "recording", "backpressure"]);
  gate.resolve();
  await flush();
  assert.deepEqual(sample.gaps, [[8000, 10000]]);
  assert.equal(starts.length, 6);
  session.stop();
  assert.equal(sample.preview.at(-1), null);
  assert.ok(stream.getTracks().every(t => t.readyState === "ended"));
  const summary = await session.done;
  assert.deepEqual(summary, { reason: "manual", submitted: 4, discarded: 2, paused: true });
  assert.deepEqual(sample.segments.flatMap(x => x.tracks.map(y => y.kind)), ["microphone", "camera", "microphone", "camera"]);
}

// Hiding the tab stops hardware immediately but analyzes the finished partial clip.
{
  reset();
  const sample = observe();
  const stream = tracks("camera");
  const session = runCapture(stream, "camera", sample.callback);
  await advance(1500);
  session.stop("hidden");
  assert.equal(stream.getTracks()[0].readyState, "ended");
  assert.equal((await session.done).reason, "hidden");
  assert.deepEqual(sample.segments[0].tracks.map(t => [t.start, t.end]), [[0, 1500]]);
}

// Leaving the workbench aborts current network work and never submits queued recordings.
{
  reset();
  const sample = observe(async (_segment, signal) => new Promise(resolve => signal.addEventListener("abort", resolve)));
  const stream = tracks("microphone");
  const session = runCapture(stream, "microphone", sample.callback);
  await advance(9000);
  session.stop("cancel");
  assert.equal(stream.getTracks()[0].readyState, "ended");
  assert.equal((await session.done).reason, "cancel");
  assert.equal(sample.segments.length, 1);
}

// Unplugged input ends the session, including the other device in combined mode.
{
  reset();
  const sample = observe();
  const stream = tracks("both");
  const session = runCapture(stream, "both", sample.callback);
  await advance(100);
  stream.getTracks()[0].dispatchEvent(new Event("ended"));
  assert.ok(stream.getTracks().every(t => t.readyState === "ended"));
  assert.equal((await session.done).reason, "device");
  assert.equal(sample.segments.length, 0);
}

// A browser failing to emit the recorder finalization event cannot leave hardware on.
{
  reset();
  failStop = true;
  const stream = tracks("microphone");
  const session = runCapture(stream, "microphone", observe().callback);
  const rejected = assert.rejects(session.done, /did not finalize/);
  await advance(7000);
  await rejected;
  assert.equal(stream.getTracks()[0].readyState, "ended");
}

// Slow or unattended captures are bounded by a hardware stop deadline.
{
  reset();
  const stream = tracks("microphone");
  const sample = observe();
  const session = runCapture(stream, "microphone", sample.callback);
  await advance(120000);
  const outcome = await session.done;
  assert.equal(outcome.reason, "limit");
  assert.equal(outcome.submitted, 30);
  assert.equal(stream.getTracks()[0].readyState, "ended");
}

// Platform audio fallback uses the correct optional AAC contract.
{
  support = type => type.startsWith("audio/mp4");
  assert.match(mimeFor("microphone"), /^audio\/mp4/);
  assert.equal(mimeFor("camera"), undefined);
  const apple = trackToMedia({ kind: "microphone", blob: new Blob(["audio"], { type: "audio/mp4" }), start: 0, end: 1500 }, 5, "timeline", true);
  assert.deepEqual(apple.input, { kind: "audio_file", filename: "microphone-5.m4a", format: "mp4" });
  assert.equal(uploadToMedia(new File(["a"], "δοκιμή.m4a"), "auto", "tracking", false).input.filename, "jobsite.m4a");
  assert.equal(uploadToMedia(new File(["a"], "recording.webm", { type: "audio/webm" }), "auto", "tracking", true).input.kind, "audio_file");
  assert.throws(() => uploadToMedia(new File(["a"], "photo.svg"), "photo", "tracking", true), /JPEG or PNG/);
}

// No capture content in capability requests; live uploads never leave this origin or follow redirects.
{
  const calls = [];
  globalThis.fetch = async (path, init) => {
    calls.push([path, init]);
    if (path.endsWith("/capabilities")) return new Response(null, { status: 401 });
    return Response.json({ processing_status: "speech_transcribed", human_handoff_reason: "Review",
      sources: [], observations: [], visual_evidence: [] });
  };
  assert.deepEqual(await mediaCapability("", new AbortController().signal), { mode: "private", authorized: false });
  assert.equal(calls[0][1].body, undefined);
  const file = new File([Uint8Array.from([0, 128, 255])], "notes.wav", { type: "audio/wav" });
  const source = uploadToMedia(file, "auto", "timeline", false);
  assert.equal((await analyzeMedia(source, "session-key", new AbortController().signal)).processing_status, "speech_transcribed");
  assert.equal(calls[1][0], "/api/tools/ingest-jobsite-media");
  assert.equal(calls[1][1].mode, "same-origin");
  assert.equal(calls[1][1].redirect, "error");
  assert.equal(calls[1][1].headers.get("authorization"), "Bearer session-key");
  assert.equal(JSON.parse(calls[1][1].body).media.content_base64, "AID/");
  const cancel = new AbortController();
  cancel.abort();
  await assert.rejects(analyzeMedia(source, "", cancel.signal), { name: "AbortError" });
  assert.equal(calls.length, 2);
}
console.log("Eight media capture and transport stress checks passed.");
