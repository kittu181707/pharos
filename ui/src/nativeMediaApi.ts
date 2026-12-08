import type { RecordedTrack, TrackKind } from "./captureMedia";

type Analysis = "selected_frame" | "timeline" | "tracking";
type AudioFormat = "wav" | "mp3" | "webm" | "mp4";
type Frame = {
  frame_index: number | null;
  timestamp_sec: number | null;
  frame_sha256: string;
  text_boxes: { text: string }[];
  object_boxes: { category: string; track_id: string | null }[];
  body_poses: { anonymous_track_id: string | null }[];
  withheld_objects: number;
  withheld_poses: number;
  objects_status: string;
  pose_status: string;
  ocr_status: string;
  annotated_preview_base64: string | null;
};
export type MediaResult = {
  processing_status: string;
  human_handoff_reason: string;
  sources: { filename: string; sha256: string }[];
  observations: {
    method: string; text: string; start_sec: number | null; end_sec: number | null;
    frame_index: number | null; critical_readback_required: boolean;
  }[];
  nameplate_facts?: { fact_id: string; field: string; value: string | number; unit: string | null; quote: string }[];
  duration_sec: number | null;
  speech_model_version: string | null;
  visual_evidence: Frame[];
  visual_coverage: { sampled_frames: number; longest_sample_gap_sec: number | null; anonymous_track_count: number } | null;
};

export type MediaInput = {
  kind: "audio_file"; filename: string; format: AudioFormat;
} | {
  kind: "video_file"; filename: string; analysis: Analysis; frame_index?: number;
  include_annotated_preview: true; analyze_objects_and_pose: boolean;
} | {
  kind: "photo"; filename: string; include_annotated_preview: true; analyze_objects_and_pose: boolean;
};
export type MediaSource = { input: MediaInput; blob: Blob };
export const ACCEPTED_MEDIA = ".mp3,.wav,.m4a,.mp4,.mov,.webm,.ivf,.jpg,.jpeg,.png";
export type UploadKind = "auto" | "camera" | "microphone" | "photo";

function isAudio(file: File) {
  return file.type.toLowerCase().startsWith("audio/");
}

export function uploadToMedia(file: File, kind: UploadKind, analysis: Analysis, overlays: boolean, frameIndex = 0): MediaSource {
  const ext = file.name.match(/\.[a-z0-9]+$/i)?.[0].toLowerCase();
  if (!ext) throw new Error("Choose a supported media file with its original extension.");
  const stem = file.name.slice(0, -ext.length).replace(/[^A-Za-z0-9_. -]/g, "_").replace(/^[^A-Za-z0-9]+/, "")
    .slice(0, 86).trimEnd() || "jobsite";
  const filename = stem + ext;
  const auto = [".wav", ".mp3", ".m4a"].includes(ext) || ([".webm", ".mp4"].includes(ext) && isAudio(file)) ? "microphone"
    : [".jpg", ".jpeg", ".png"].includes(ext) ? "photo" : "camera";
  switch (kind === "auto" ? auto : kind) {
    case "microphone":
      if (![".wav", ".mp3", ".webm", ".m4a", ".mp4"].includes(ext)) throw new Error("Audio accepts WAV, MP3, WebM/Opus, or M4A/MP4 AAC.");
      const format = (ext === ".m4a" ? "mp4" : ext.slice(1)) as AudioFormat;
      const audioType = format === "mp3" ? "audio/mpeg" : `audio/${format}`;
      return { input: { kind: "audio_file", format, filename },
        blob: file.type.startsWith("audio/") ? file : file.slice(0, file.size, audioType) };
    case "photo":
      if (![".jpg", ".jpeg", ".png"].includes(ext)) throw new Error("Photos accept JPEG or PNG.");
      return { input: { kind: "photo", filename, analyze_objects_and_pose: overlays, include_annotated_preview: true },
        blob: file.type.startsWith("image/") ? file : file.slice(0, file.size, ext === ".png" ? "image/png" : "image/jpeg") };
    case "camera":
      if (![".mp4", ".mov", ".webm", ".ivf"].includes(ext)) throw new Error("Video accepts MP4, MOV, WebM, or IVF.");
      if (analysis === "selected_frame" && (!Number.isInteger(frameIndex) || frameIndex < 0 || frameIndex > 11)) {
        throw new Error("Choose a whole frame index from 0 to 11.");
      }
      return { input: { kind: "video_file", filename, analysis, ...(analysis === "selected_frame" ? { frame_index: frameIndex } : {}),
        analyze_objects_and_pose: overlays, include_annotated_preview: true },
        blob: file.type.startsWith("video/") ? file : file.slice(0, file.size,
          ext === ".mov" ? "video/quicktime" : `video/${ext.slice(1)}`) };
  }
}

export function trackToMedia(track: RecordedTrack, seq: number, analysis: Exclude<Analysis, "selected_frame">, analyze: boolean): MediaSource {
  const sequence = `${track.kind}-${seq}`;
  if (track.kind === "microphone") {
    const mp4 = track.blob.type.startsWith("audio/mp4");
    return { input: { kind: "audio_file", format: mp4 ? "mp4" : "webm",
      filename: sequence + (mp4 ? ".m4a" : ".webm") }, blob: track.blob };
  }
  return { input: { kind: "video_file", filename: sequence + ".webm", analysis,
    analyze_objects_and_pose: analyze, include_annotated_preview: true }, blob: track.blob };
}

export type MediaCapability = {
  mode: "disabled" | "local" | "private"; authorized: boolean;
  video_decoder_available?: boolean;
  audio_decoder_available?: boolean;
  ocr_available?: boolean;
  speech_configured?: boolean;
  object_detection_configured?: boolean;
  pose_configured?: boolean;
  audio_formats?: string[];
};

const endpoint = "/api/tools/ingest-jobsite-media";

function securedFetch(path: string, options: RequestInit, key: string) {
  const headers = new Headers(options.headers);
  if (key) headers.set("authorization", `Bearer ${key}`);
  return fetch(path, { ...options, headers, mode: "same-origin", credentials: "same-origin", redirect: "error", cache: "no-store" });
}

function denied(status: number): string {
  switch (status) {
    case 401: return "Enter a valid private deployment access token. No recording was accepted.";
    case 403: return "This origin is not authorized for native media. Use the local loopback workbench or your approved private deployment.";
    case 413: return "This file exceeds the deployment’s upload limit. Try a shorter or lower-resolution clip.";
    case 422: return "The server rejected this media request. Check the format and input limits.";
    case 429: return "The media service is busy. Wait a moment and start again.";
    case 503: return "Native media is not enabled in this workbench.";
    default: return `The media service returned HTTP ${status}. No result was verified.`;
  }
}

export async function mediaCapability(key: string, signal: AbortSignal): Promise<MediaCapability> {
  const response = await securedFetch("/api/media/capabilities", { signal }, key);
  if (response.status === 401) return { mode: "private", authorized: false };
  if (response.status === 404 || response.status === 503) return { mode: "disabled", authorized: false };
  if (!response.ok) throw new Error(denied(response.status));
  const value = await response.json() as MediaCapability;
  if (!["disabled", "local", "private"].includes(value.mode) || typeof value.authorized !== "boolean") {
    throw new Error("The media service did not return a valid status.");
  }
  return value;
}

const maxSize = { video_file: 8_000_000, audio_file: 6_000_000, photo: 2_000_000 };
export async function analyzeMedia({ input, blob }: MediaSource, key: string, signal: AbortSignal): Promise<MediaResult> {
  const limit = input.kind === "audio_file" && input.format !== "wav" ? 1_048_576 : maxSize[input.kind];
  if (!blob.size || blob.size > limit) {
    throw new Error(`File is empty or larger than ${(limit / 1_048_576).toFixed(1)} MiB.`);
  }
  const bytes = new Uint8Array(await blob.arrayBuffer());
  if (signal.aborted) throw new DOMException("Canceled", "AbortError");
  const chunks: string[] = [];
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    chunks.push(String.fromCharCode(...bytes.subarray(offset, offset + 8192)));
  }
  const upload = new AbortController();
  const abort = () => upload.abort();
  signal.addEventListener("abort", abort, { once: true });
  let timedOut = false;
  const timer = window.setTimeout(() => { timedOut = true; upload.abort(); }, 45_000);
  try {
    const response = await securedFetch(endpoint, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ media: { ...input, content_base64: btoa(chunks.join("")) } }),
      signal: upload.signal,
    }, key);
    if (!response.ok) throw new Error(denied(response.status));
    const value = await response.json() as MediaResult;
    if (typeof value.processing_status !== "string" || typeof value.human_handoff_reason !== "string" ||
        !Array.isArray(value.sources) || !Array.isArray(value.observations) || !Array.isArray(value.visual_evidence)) {
      throw new Error("The media service did not return usable evidence.");
    }
    return value;
  } catch (error) {
    if (timedOut) throw new Error("Analysis did not finish within 45 seconds. Start again with fewer options or shorter media.");
    if (error instanceof TypeError) throw new Error("Could not reach the Pharos media service on this origin.");
    throw error;
  } finally {
    window.clearTimeout(timer);
    signal.removeEventListener("abort", abort);
  }
}

export function trackLabel(kind: TrackKind) {
  return kind === "camera" ? "Camera" : "Microphone";
}
