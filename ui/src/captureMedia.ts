/** Browser capture segments are independent containers, never MediaRecorder timeslice fragments. */
export type CaptureMode = "both" | "camera" | "microphone";
export type TrackKind = "camera" | "microphone";
export type RecordedTrack = { kind: TrackKind; blob: Blob; start: number; end: number };
export type Segment = { index: number; tracks: RecordedTrack[] };
export const SEGMENT_MS = 4000;
export const SESSION_MS = 120_000;

const mimeTypes: Record<TrackKind, string[]> = {
  camera: ["video/webm;codecs=vp8", "video/webm;codecs=vp9"],
  microphone: ["audio/webm;codecs=opus", "audio/mp4;codecs=mp4a.40.2", "audio/mp4"],
};
const mediaTrackType: Record<TrackKind, "video" | "audio"> = { camera: "video", microphone: "audio" };

export function kindsForMode(mode: CaptureMode): TrackKind[] {
  return mode === "both" ? ["microphone", "camera"] : [mode];
}

export function mimeFor(kind: TrackKind): string | undefined {
  return typeof MediaRecorder === "undefined" ? undefined
    : mimeTypes[kind].find(type => MediaRecorder.isTypeSupported(type));
}

export function captureConstraints(mode: CaptureMode): MediaStreamConstraints {
  return {
    video: mode !== "microphone" && {
      width: { ideal: 640, max: 1280 }, height: { ideal: 480, max: 720 },
      frameRate: { ideal: 15, max: 24 }, facingMode: { ideal: "environment" },
    },
    audio: mode !== "camera" && { echoCancellation: true, noiseSuppression: true, channelCount: { ideal: 1 } },
  };
}

export function stopDevices(stream: MediaStream) {
  for (const track of stream.getTracks()) track.stop();
}

function startTrack(stream: MediaStream, kind: TrackKind, origin: number) {
  const knownMime = mimeFor(kind);
  const tracks = stream.getTracks().filter(track => track.kind === mediaTrackType[kind] && track.readyState === "live");
  if (!knownMime || tracks.length !== 1) throw new Error(`A supported ${kind} track is not available.`);
  const recorder = new MediaRecorder(new MediaStream(tracks), {
    mimeType: knownMime,
    bitsPerSecond: kind === "camera" ? 1_250_000 : 64_000,
  });
  const chunks: Blob[] = [];
  let start = 0;
  let end: number | undefined;
  let wanted = false;
  let finalizeTimer: number | undefined;
  let rejectStop: (error: Error) => void;
  const result = new Promise<RecordedTrack | null>((resolve, reject) => {
    rejectStop = reject;
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    recorder.onerror = () => reject(new Error(`The ${kind} recorder stopped unexpectedly.`));
    recorder.onstop = () => {
      if (!wanted) {
        reject(new Error(`The ${kind} recorder ended before the capture was stopped.`));
        return;
      }
      const blob = new Blob(chunks, { type: recorder.mimeType || knownMime });
      const finish = end ?? performance.now() - origin;
      resolve(blob.size && finish - start >= 450 ? { kind, blob, start, end: finish } : null);
    };
    try {
      recorder.start();
      start = performance.now() - origin;
    } catch (error) {
      reject(error);
    }
  }).finally(() => { if (finalizeTimer !== undefined) window.clearTimeout(finalizeTimer); });
  return {
    result,
    stop() {
      if (recorder.state !== "inactive") {
        wanted = true;
        end = performance.now() - origin;
        finalizeTimer = window.setTimeout(() => rejectStop(new Error(`The ${kind} recorder did not finalize the clip.`)), 2000);
        try { recorder.stop(); } catch { rejectStop(new Error(`Could not stop the ${kind} recorder cleanly.`)); }
      }
    },
  };
}

type RecorderEvents = {
  onPreview: (stream: MediaStream | null) => void;
  onPhase: (phase: "recording" | "backpressure" | "draining", segment: number) => void;
  sendSegment: (segment: Segment, signal: AbortSignal) => Promise<void>;
  onGap?: (start: number, end: number) => void;
};
type StopReason = "manual" | "hidden" | "limit" | "device" | "cancel" | "error";

export function runCapture(stream: MediaStream, mode: CaptureMode, events: RecorderEvents) {
  const abort = new AbortController();
  const origin = performance.now();
  let stopped: StopReason | undefined;
  let stoppedAt: number | undefined;
  let stopCurrent: (() => void) | undefined;
  let pending: Promise<void> | undefined;
  let discarded = 0;
  let submitted = 0;
  let serviceError: unknown;
  let paused = false;
  const deadline = window.setTimeout(() => stop("limit"), SESSION_MS);
  const watchTracks = stream.getTracks();
  function onDeviceEnded() { stop("device"); }
  for (const track of watchTracks) track.addEventListener("ended", onDeviceEnded);

  function stop(reason: StopReason = "manual") {
    if (stopped && reason !== "cancel") return;
    stopped = reason;
    stoppedAt ??= performance.now() - origin;
    if (reason === "cancel") abort.abort();
    stopCurrent?.();
    stopDevices(stream);
    events.onPreview(null);
  }
  events.onPreview(stream);

  async function record(index: number): Promise<Segment> {
    const recorders: ReturnType<typeof startTrack>[] = [];
    let timer: number | undefined;
    function finish() { for (const recorder of recorders) recorder.stop(); }
    stopCurrent = finish;
    try {
      for (const kind of kindsForMode(mode)) recorders.push(startTrack(stream, kind, origin));
      timer = window.setTimeout(finish, SEGMENT_MS);
      const tracks = (await Promise.all(recorders.map(recorder => recorder.result)))
        .filter((track): track is RecordedTrack => track !== null);
      discarded += recorders.length - tracks.length;
      return { index, tracks };
    } catch (error) {
      finish();
      await Promise.allSettled(recorders.map(recorder => recorder.result));
      throw error;
    } finally {
      if (timer !== undefined) window.clearTimeout(timer);
      stopCurrent = undefined;
    }
  }

  const done = (async () => {
    try {
      for (let index = 1; !stopped; index += 1) {
        events.onPhase("recording", index);
        const segment = await record(index);
        if (abort.signal.aborted) break;
        if (pending) {
          const gapStart = segment.tracks.length ? Math.max(...segment.tracks.map(track => track.end)) : performance.now() - origin;
          if (!stopped) events.onPhase("backpressure", index);
          await pending;
          const gapEnd = stoppedAt ?? performance.now() - origin;
          if (gapEnd - gapStart >= 100 && !abort.signal.aborted) {
            paused = true;
            events.onGap?.(gapStart, gapEnd);
          }
        }
        if (serviceError || abort.signal.aborted) break;
        if (segment.tracks.length) {
          const job = events.sendSegment(segment, abort.signal).catch(error => {
            if (!abort.signal.aborted) {
              serviceError = error;
              stop("error");
            }
          }).finally(() => { pending = undefined; });
          pending = job;
          submitted += segment.tracks.length;
        }
      }
      if (!abort.signal.aborted && pending) {
        events.onPhase("draining", 0);
        await pending;
      }
      if (serviceError) throw serviceError;
      return { reason: stopped ?? "manual", submitted, discarded, paused };
    } finally {
      window.clearTimeout(deadline);
      stop(stopped ?? "error");
      for (const track of watchTracks) track.removeEventListener("ended", onDeviceEnded);
    }
  })();

  return { stop, done };
}
