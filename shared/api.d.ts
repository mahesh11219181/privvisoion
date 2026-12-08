export type Category =
  | "names"
  | "emails"
  | "phones"
  | "ids"
  | "faces"
  | "documents"
  | "account_numbers";

export type RedactionStyle = "black" | "blur" | "pixelate";
export type Mode = "off" | "mask" | "safe_view";

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Viewport {
  w: number;
  h: number;
  dpr: number;
  scrollX: number;
  scrollY: number;
}

export interface HealthResponse {
  status: string;
  version: string;
  ocr_ok: boolean;
  face_backend: string;
  models: {
    ocr: string | null;
    ocr_fallback: string | null;
    face: string | null;
  };
}

export interface AnalysisRequest {
  url: string;
  viewport: Viewport;
  dom: {
    nodes: Array<{
      text: string;
      box: Box;
      spans?: Array<{ start: number; end: number; box: Box }>;
    }>;
    opaque: Array<{ kind: "canvas" | "img" | "embed" | "object" | "iframe" | "video"; box: Box }>;
    inputs: Array<{ value: string; input_type: string; box: Box }>;
  };
  screenshot_png_base64: string;
  settings: {
    mode: Mode;
    threshold: number;
    categories: Category[];
    redaction_style: RedactionStyle;
  };
}

export interface Detection {
  id: string;
  kind: string;
  box: Box;
  conf: number;
  sources: Array<"dom" | "ocr" | "face" | "document">;
  text_hash: string;
  region_type: string;
}

export interface AnalysisResult {
  detections: Detection[];
  safe_text: string[];
  sanitized_png_base64: string;
  stats: {
    latency_ms: Record<string, number>;
    n_detections: number;
    privacy_score: number;
    cache_hit: boolean;
  };
}

export interface SafeObservation {
  safe_text: string[];
  sanitized_png_base64: string;
  stats: AnalysisResult["stats"];
}
