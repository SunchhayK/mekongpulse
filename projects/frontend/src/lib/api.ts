// Typed client for the MekongPulse FastAPI gateway.

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8080";

export type FloodRiskTier = "NORMAL" | "ADVISORY" | "WARNING" | "DANGER";
export type RiskTier = FloodRiskTier;
export type CropStage = "TILLERING" | "VEGETATIVE" | "FLOWERING" | "RIPENING";

export interface DailyForecastPoint {
  forecast_date: string;
  lead_day: number;
  tier: RiskTier;
  projected_level_m?: number | null;
  projected_level_low_m?: number | null;
  projected_level_high_m?: number | null;
  discharge_median_m3s?: number | null;
  discharge_p25_m3s?: number | null;
  discharge_p75_m3s?: number | null;
  rain_mm?: number | null;
  rain_p90_mm?: number | null;
  confidence_score: number;
}

export interface ConfidenceFactor {
  id: string;
  label_en: string;
  label_kh: string;
  weight: number;
  score: number;
  status: "strong" | "moderate" | "weak" | "unavailable";
  detail_en: string;
  detail_kh: string;
}

export interface ConfidenceBreakdown {
  score: number;
  level: "high" | "medium" | "low";
  calibrated: boolean;
  sources_used: string[];
  horizon_days: number;
  factors: ConfidenceFactor[];
}

export interface HydroForecastPoint {
  recorded_at: string;
  lead_day: number;
  level_m?: number | null;
  level_low_m?: number | null;
  level_high_m?: number | null;
  discharge_median_m3s?: number | null;
  discharge_p25_m3s?: number | null;
  discharge_p75_m3s?: number | null;
  rain_mm?: number | null;
  tier?: RiskTier;
  confidence_score?: number;
  source?: string;
}

export interface Health {
  status: string;
  timestamp: string;
  mrc_station_connection: "CONNECTED" | "STALE" | "OFFLINE" | "UNKNOWN";
  environment: string;
  repository: string;
}

export interface StationTelemetry {
  station_id: string;
  name: string;
  river: string;
  lat?: number | null;
  lng?: number | null;
  level_m: number;
  alarm_stage_m: number;
  flood_stage_m: number;
  rate_of_rise_m_per_hr: number;
  recorded_at: string;
  is_stale_fallback: boolean;
  source: string;
  staleness_minutes: number | null;
}

export interface CommuneRiskRow {
  commune_code: string;
  commune_name_kh: string;
  commune_name_en: string;
  province: string | null;
  lat: number | null;
  lng: number | null;
  tier: FloodRiskTier;
  score: number;
  reason: string;
  lead_time_hours: number | null;
  drivers: string[];
  station_id: string | null;
  station_level_m: number | null;
  estimated: boolean;
  forecast_tier?: FloodRiskTier | null;
  forecast_lead_days?: number | null;
  confidence_score?: number | null;
  confidence_level?: "high" | "medium" | "low" | null;
  forecast_horizon_days?: number;
  forecast_sources?: string[];
  daily_outlook?: DailyForecastPoint[];
  updated_at: string;
}

export interface HydroPoint {
  t: string;
  level_m: number;
  rain_mm: number | null;
}

export interface Directive {
  action_code: string;
  family: string;
  title_en: string;
  title_kh: string;
  instruction_en: string;
  instruction_kh: string;
  urgency: string;
  priority: number;
}

export interface AudioRef {
  uri: string;
  url: string;
  duration_seconds: number | null;
  mime_type: string;
}

export interface Assessment {
  commune_code: string;
  commune_name_kh: string;
  commune_name_en: string;
  risk_tier: FloodRiskTier;
  score: number;
  lead_time_hours: number | null;
  directive: string;
  directives: Directive[];
  khmer_bulletin: string;
  english_bulletin: string;
  voice_script_kh?: string | null;
  audio: AudioRef | null;
  estimated: boolean;
  forecast_tier?: FloodRiskTier | null;
  forecast_lead_days?: number | null;
  confidence_score?: number | null;
  confidence_level?: "high" | "medium" | "low" | null;
  forecast_horizon_days?: number;
  forecast_sources?: string[];
  daily_outlook?: DailyForecastPoint[];
  generated_at: string;
}

export interface SearchHit {
  commune_code: string;
  name_kh: string;
  name_en: string;
  district_en: string | null;
  province_en: string | null;
  lat: number | null;
  lng: number | null;
  has_boundary: boolean;
}

export interface ResolvedCommune {
  commune_code: string;
  name_kh: string;
  name_en: string;
  district_en: string | null;
  province_en: string | null;
  nearest_station_id: string | null;
  lat: number | null;
  lng: number | null;
  method: string;
}

export interface AlertLogEntry {
  id: number | string | null;
  commune_code: string;
  commune_name_kh: string;
  commune_name_en: string;
  province: string | null;
  station_id: string | null;
  risk_tier: FloodRiskTier;
  lead_time_hours: number | null;
  directive_title: string;
  bulletin_text: string;
  audio_url: string | null;
  dispatched_at: string;
  recipients_count: number;
}

/* --- Satellite / Earth Engine layer (GET /api/v1/communes/{code}/satellite) --- */

export type SatelliteLayerId = "flood_extent" | "dynamic_world" | "optical_true_color";
export type GeeStatus = "ready" | "unconfigured" | "unavailable";

export interface SatelliteLayer {
  id: SatelliteLayerId;
  tile_url: string | null;
  acquisition_date: string | null;
  source: string;
  available: boolean;
}

export interface SatelliteStats {
  total_area_km2: number | null;
  flooded_area_km2: number | null;
  flooded_area_pct: number | null;
  permanent_water_km2: number | null;
  permanent_water_pct: number | null;
  total_water_pct: number | null;
  sar_scene_date: string | null;
  sar_scene_count: number;
  optical_scene_date: string | null;
  optical_cloud_pct: number | null;
  dynamic_world_date: string | null;
}

export interface CommuneSatelliteState {
  commune_code: string;
  name_en: string;
  name_kh: string;
  center: { lat: number; lng: number } | null;
  bbox: [number, number, number, number] | null;
  has_boundary: boolean;
  area_sq_km: number | null;
  boundary_geojson: Record<string, unknown> | null;
  gee_status: GeeStatus;
  gee_message: string | null;
  cached: boolean;
  generated_at: string;
  stats: SatelliteStats | null;
  layers: SatelliteLayer[];
}

/* --- Gemini radar second opinion (GET /api/v1/communes/{code}/satellite/opinion) --- */

export type SatelliteAgreement =
  | "consistent"
  | "more_water_than_predicted"
  | "less_water_than_predicted"
  | "inconclusive";

export interface SatelliteOpinion {
  commune_code: string;
  agreement: SatelliteAgreement;
  observed_change_summary_en: string;
  observed_change_summary_kh: string;
  confidence: "low" | "medium" | "high";
  caveats: string[];
  official_risk_tier: RiskTier | null;
  sar_scene_date: string | null;
  baseline_label: string | null;
  model: string | null;
  cached: boolean;
  generated_at: string;
  /** Gemini judged the radar images without seeing the official tier. */
  blind_mode?: boolean;
  /** Post-monsoon recession: lingering floodplain water is withheld from mismatch while the gauge is not rising. */
  seasonal_recession?: boolean;
  visual_flood_extent?: string | null;
  estimated_new_water_band?: string | null;
  visual_change_quadrants?: string[];
}

export interface SatelliteOpinionQuery {
  sceneDate?: string;
  replayTier?: FloodRiskTier;
}

/* --- Gauge coverage (GET /api/v1/telemetry/coverage) ----------------------- */

export interface OfflineStation {
  station_id: string;
  name: string;
  last_recorded_at: string | null;
  source: string | null;
  affected_communes?: number;
  has_reading?: boolean;
}

export interface TelemetryCoverage {
  total_communes: number;
  scored_communes: number;
  withheld_communes?: number;
  stations_total: number;
  stations_online: number;
  offline_stations: OfflineStation[];
}

/* --- Evidence layer (GET /api/v1/communes/{code}/evidence) --------------- */

export type EvidenceConfidence = "high" | "medium" | "low";
export type EvidenceQCStatus = "pass" | "warn" | "fail" | "unavailable";
export type EvidenceCrossCheckStatus = "agree" | "disagree" | "unavailable";
export type EvidenceFreshness = "fresh" | "recent" | "stale";

export interface EvidenceQCCheck {
  id: "gaps" | "stuck" | "spike" | "range";
  status: EvidenceQCStatus;
  detail: string;
  detail_kh: string;
}

export interface EvidenceQCBlock {
  status: EvidenceQCStatus;
  checks: EvidenceQCCheck[];
}

export interface EvidenceCrossCheck {
  id:
    | "rainfall_agreement"
    | "upstream_coherence"
    | "glofas_coherence"
    | "ensemble_agreement"
    | "flood_hub_agreement"
    | (string & {});
  status: EvidenceCrossCheckStatus;
  detail: string;
  detail_kh: string;
}

export interface EvidenceStation {
  station_id: string;
  name: string;
  distance_km: number | null;
  source: string;
  recorded_at: string;
  age_minutes: number;
  freshness: EvidenceFreshness;
  level_m: number;
  rate_of_rise_m_per_hr: number;
  alarm_stage_m: number;
  flood_stage_m: number;
}

export interface EvidenceChainStep {
  id: "reading" | "change" | "threshold" | "tier" | "directive";
  text_en: string;
  text_kh: string;
}

export interface EvidencePayload {
  commune_code: string;
  commune_name_kh: string;
  commune_name_en: string;
  generated_at: string;
  risk_tier: FloodRiskTier;
  score: number;
  confidence: EvidenceConfidence;
  confidence_reasons: string[];
  station: EvidenceStation;
  qc: EvidenceQCBlock;
  cross_checks: EvidenceCrossCheck[];
  evidence_chain: EvidenceChainStep[];
  limitations: { text_en: string; text_kh: string };
  forecast_tier?: FloodRiskTier | null;
  forecast_lead_days?: number | null;
  confidence_score?: number | null;
  confidence_breakdown?: ConfidenceBreakdown | null;
  forecast_horizon_days?: number;
  daily_outlook?: DailyForecastPoint[];
}

/* --- Field reports (GET /api/v1/communes/{code}/reports) ------------------- */

export type FieldReportStatus = "water_reached" | "no_water" | "other";

export interface FieldReport {
  id: string;
  commune_code: string;
  status: FieldReportStatus;
  note: string | null;
  reporter_label: string | null;
  source: string;
  reported_at: string;
}

export interface FieldReportList {
  reports: FieldReport[];
}

/* --- Officer assistant (POST /api/v1/advisor) ------------------------------ */

export interface AdvisorHistoryTurn {
  role: "user" | "assistant";
  content: string;
}

/** Signed-in officer session (passcode session or Firebase ID token). */
export interface OfficerSession {
  session: string;
  expires_at: string;
  email?: string | null;
  auth_mode?: "passcode" | "firebase";
}

export function isFirebaseAuthConfigured(): boolean {
  return Boolean(
    process.env.NEXT_PUBLIC_FIREBASE_API_KEY &&
      process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
  );
}

export interface TranscribeRequest {
  audio_base64: string;
  mime_type: string;
  locale_hint: "km" | "en";
}

export interface AdvisorToolCall {
  name: string;
  status: string;
  summary: string;
}

export interface AdvisorAction {
  type: string;
  status: string;
  detail: string | null;
}

export interface AdvisorReply {
  reply: string;
  tool_calls: AdvisorToolCall[];
  actions: AdvisorAction[];
  /** Deterministic post-check: fired when an unverified risk claim was replaced. */
  grounding_guard?: { fired: boolean; reason: string | null };
  /** Present when the advisor ran `simulate_basin_scenario`. */
  scenario?: AdvisorScenarioPayload | null;
}

/** Contract name for the /advisor response body. */
export type AdvisorResponse = AdvisorReply;

export interface AdvisorScenarioPayload {
  request: ScenarioRequest;
  result: ScenarioResult;
}

export interface AdvisorRequest {
  message: string;
  history: AdvisorHistoryTurn[];
  locale: "km" | "en";
  commune_code?: string;
}

export type AgentRunStatus =
  | "pending_approval"
  | "publishing"
  | "published"
  | "rejected"
  | "failed";

export interface AgentRunToolCall {
  name: string;
  status: string;
  summary: string;
}

export interface AgentRun {
  id: string;
  commune_code: string;
  commune_name_kh: string | null;
  commune_name_en: string | null;
  trigger: "manual" | "transition" | string;
  previous_tier: FloodRiskTier | null;
  current_tier: FloodRiskTier;
  status: AgentRunStatus;
  rationale: string;
  draft_khmer: string;
  draft_english: string | null;
  tool_calls: AgentRunToolCall[];
  created_at: string;
  approved_at: string | null;
  approved_by: string | null;
  rejected_at: string | null;
  published_at: string | null;
  published_message_id: number | null;
  published_text: string | null;
  error: string | null;
  cap_xml?: string | null;
  cap_valid?: boolean | null;
  cap_identifier?: string | null;
  evidence_hash?: string | null;
  prev_audit_hash?: string | null;
  audit_hash?: string | null;
  audio_url?: string | null;
  audio_uri?: string | null;
  audio_sent_at?: string | null;
  /** Published to the exercise (drill) channel instead of the public channel. */
  exercise?: boolean;
}

export type ApproveTarget = "public" | "exercise";

/* --- What-if scenarios + harvest triage (POST /api/v1/scenarios/simulate) --- */

export interface ScenarioRequest {
  station_deltas_m: Record<string, number>;
  province_rain_deltas_mm: Record<string, number>;
  crop_stage?: CropStage;
}

export interface CommuneScenarioDelta {
  commune_code: string;
  commune_name_en: string;
  commune_name_kh: string;
  province: string | null;
  baseline_tier: FloodRiskTier;
  scenario_tier: FloodRiskTier;
  baseline_score: number;
  scenario_score: number;
  lead_time_hours: number | null;
  drivers: string[];
  provenance: string[];
}

export interface HarvestTriageItem {
  rank: number;
  commune_code: string;
  commune_name_en: string;
  commune_name_kh: string;
  province: string | null;
  tier: FloodRiskTier;
  score: number;
  lead_time_hours: number | null;
  crop_stage: CropStage;
  action_code: string;
  action_title_en: string;
  action_title_kh: string;
  urgency: string;
  provenance: string[];
}

/** Map row returned by the scenario endpoint; older servers may still send full `CommuneRiskRow`s. */
export interface ScenarioMapRow {
  commune_code: string;
  commune_name_kh: string;
  commune_name_en: string;
  province: string | null;
  lat: number | null;
  lng: number | null;
  tier: FloodRiskTier;
  score: number;
  lead_time_hours: number | null;
  station_id: string | null;
  station_level_m: number | null;
  estimated: boolean;
}

export interface ScenarioResult {
  description: string;
  applied_station_deltas_m: Record<string, number>;
  applied_province_rain_deltas_mm: Record<string, number>;
  communes_evaluated: number;
  execution_ms: number;
  baseline_counts: Record<string, number>;
  scenario_counts: Record<string, number>;
  escalated_count: number;
  top_escalations: CommuneScenarioDelta[];
  harvest_triage: HarvestTriageItem[];
  provenance_tags: string[];
  /** Slim per-commune rows (no reason/drivers/outlook) so the payload fits in sessionStorage. */
  scenario_risks: ScenarioMapRow[];
}

export interface HarvestTriageResponse {
  items: HarvestTriageItem[];
  count: number;
  crop_stage: CropStage;
  min_tier: FloodRiskTier;
}

export interface HarvestTriageQuery {
  cropStage?: CropStage;
  minTier?: FloodRiskTier;
  limit?: number;
}

/* --- Tamper-evident approval audit chain (GET /api/v1/watch/audit-chain) --- */

export interface ApprovalAuditRecord {
  run_id: string;
  commune_code: string;
  tier: string;
  approved_by: string;
  approved_at: string;
  prev_hash: string;
  evidence_hash: string;
  cap_hash: string | null;
  draft_khmer_hash: string;
  record_hash: string;
}

export interface AuditChainResponse {
  valid: boolean;
  errors: string[];
  count: number;
  records: ApprovalAuditRecord[];
}

export interface ChannelInfo {
  configured: boolean;
  channel_label: string | null;
  join_url: string | null;
  exercise_channel_configured?: boolean;
}

export interface CapXmlResponse {
  xml: string;
  valid: boolean | null;
}

export function harvestTriageQuery({
  cropStage = "RIPENING",
  minTier = "ADVISORY",
  limit = 50,
}: HarvestTriageQuery = {}): string {
  const params = new URLSearchParams({
    crop_stage: cropStage,
    min_tier: minTier,
    limit: String(limit),
  });
  return params.toString();
}

export class ApiError extends Error {
  status: number;
  problemType?: string;
  title?: string;

  constructor(status: number, title?: string, detail?: string, problemType?: string) {
    super(detail || title || `Request failed (${status})`);
    this.name = "ApiError";
    this.status = status;
    this.title = title;
    this.problemType = problemType;
  }
}

export const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;
export const LONG_REQUEST_TIMEOUT_MS = 60_000;
export const OFFLINE_CACHE_EVENT = "mekongpulse:offline-cache";
export const ONLINE_LIVE_EVENT = "mekongpulse:online-live";

let defaultRequestTimeoutMs = DEFAULT_REQUEST_TIMEOUT_MS;

export function getRequestTimeoutMs(): number {
  return defaultRequestTimeoutMs;
}

export function setRequestTimeoutMs(timeoutMs: number): void {
  defaultRequestTimeoutMs = timeoutMs;
}

export interface ApiRequestInit extends RequestInit {
  timeoutMs?: number;
}

function buildRequestHeaders(init?: RequestInit): Record<string, string> | undefined {
  const headers: Record<string, string> = {};
  if (init?.headers) {
    if (init.headers instanceof Headers) {
      init.headers.forEach((value, key) => {
        headers[key] = value;
      });
    } else if (Array.isArray(init.headers)) {
      for (const [key, value] of init.headers) {
        headers[key] = value;
      }
    } else {
      Object.assign(headers, init.headers);
    }
  }
  if (init?.body !== undefined) {
    const hasContentType = Object.keys(headers).some(
      (key) => key.toLowerCase() === "content-type",
    );
    if (!hasContentType) {
      headers["content-type"] = "application/json";
    }
  }
  return Object.keys(headers).length > 0 ? headers : undefined;
}

export async function request<T>(path: string, init?: ApiRequestInit): Promise<T> {
  const { timeoutMs = defaultRequestTimeoutMs, signal: externalSignal, ...fetchInit } =
    init ?? {};
  const headers = buildRequestHeaders(fetchInit);
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;

  const onExternalAbort = () => {
    controller.abort(externalSignal?.reason);
  };
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  if (timeoutMs > 0 && Number.isFinite(timeoutMs)) {
    timer = setTimeout(() => {
      controller.abort(
        typeof DOMException !== "undefined"
          ? new DOMException(`Request timed out after ${timeoutMs}ms`, "TimeoutError")
          : new Error(`Request timed out after ${timeoutMs}ms`),
      );
    }, timeoutMs);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...fetchInit,
      ...(headers ? { headers } : {}),
      signal: controller.signal,
      cache: "no-store",
    });
  } finally {
    if (timer !== undefined) clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }

  if (!response.ok) {
    let title: string | undefined;
    let detail: string | undefined;
    let problemType: string | undefined;
    try {
      const problem = await response.json();
      title = problem.title;
      detail = problem.detail;
      problemType = problem.type;
    } catch {
      // non-JSON error body
    }
    throw new ApiError(response.status, title, detail, problemType);
  }
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    if (response.headers.get("X-MekongPulse-Offline-Cache") === "1") {
      window.dispatchEvent(new Event(OFFLINE_CACHE_EVENT));
    } else {
      window.dispatchEvent(new Event(ONLINE_LIVE_EVENT));
    }
  }
  return (await response.json()) as T;
}

export const api = {
  health: () => request<Health>("/api/v1/health"),
  stations: () => request<StationTelemetry[]>("/api/v1/telemetry/latest"),
  telemetryCoverage: () => request<TelemetryCoverage>("/api/v1/telemetry/coverage"),
  hydrograph: (stationId: string, hours = 168) =>
    request<{
      station_id: string;
      hours: number;
      points: HydroPoint[];
      forecast?: HydroForecastPoint[];
      forecast_sources?: string[];
    }>(`/api/v1/telemetry/hydrograph/${stationId}?hours=${hours}`),
  riskMap: (province?: string) =>
    request<CommuneRiskRow[]>(
      `/api/v1/communes/risk-map${province ? `?province=${encodeURIComponent(province)}` : ""}`,
    ),
  assess: (
    communeCode: string,
    cropStage?: CropStage,
    options?: { withAudio?: boolean; force?: boolean; session?: string },
  ) => {
    const withAudio = options?.withAudio ?? true;
    return request<Assessment>(`/api/v1/communes/${communeCode}/assess`, {
      method: "POST",
      ...(withAudio ? { timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS) } : {}),
      body: JSON.stringify({
        ...(cropStage ? { crop_stage: cropStage } : {}),
        with_audio: withAudio,
        ...(options?.force ? { force: true } : {}),
      }),
      ...(options?.force && options.session
        ? { headers: { authorization: `Bearer ${options.session}` } }
        : {}),
    });
  },
  search: (query: string) =>
    request<SearchHit[]>(`/api/v1/communes/search?q=${encodeURIComponent(query)}`),
  resolve: (lat: number, lng: number) =>
    request<ResolvedCommune>(`/api/v1/communes/resolve?lat=${lat}&lng=${lng}`),
  alertLog: (limit = 50) =>
    request<AlertLogEntry[]>(`/api/v1/alerts/log?limit=${limit}`),
  evidence: (communeCode: string) =>
    request<EvidencePayload>(`/api/v1/communes/${communeCode}/evidence`),
  satellite: (communeCode: string) =>
    request<CommuneSatelliteState>(`/api/v1/communes/${communeCode}/satellite`, {
      timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS),
    }),
  satelliteOpinion: (communeCode: string, query?: SatelliteOpinionQuery) => {
    const params = new URLSearchParams();
    if (query?.sceneDate) params.set("scene_date", query.sceneDate);
    if (query?.replayTier) params.set("replay_tier", query.replayTier);
    const qs = params.toString();
    return request<SatelliteOpinion>(
      `/api/v1/communes/${communeCode}/satellite/opinion${qs ? `?${qs}` : ""}`,
      { timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS) },
    );
  },
  reports: (communeCode: string, limit = 20) =>
    request<FieldReportList>(`/api/v1/communes/${communeCode}/reports?limit=${limit}`),
  advisor: (body: AdvisorRequest, session?: string) =>
    request<AdvisorReply>("/api/v1/advisor", {
      method: "POST",
      timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS),
      body: JSON.stringify(body),
      // Publishing actions require a signed-in officer session; asked
      // read-only, the advisor answers without one.
      ...(session ? { headers: { authorization: `Bearer ${session}` } } : {}),
    }),
  officerLogin: (passcode: string) =>
    request<OfficerSession>("/api/v1/officer/login", {
      method: "POST",
      body: JSON.stringify({ passcode }),
    }),
  firebaseOfficerLogin: async (email: string, password: string): Promise<OfficerSession> => {
    const apiKey = process.env.NEXT_PUBLIC_FIREBASE_API_KEY;
    if (!apiKey) {
      throw new ApiError(503, "Firebase auth not configured");
    }
    const response = await fetch(
      `https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=${encodeURIComponent(apiKey)}`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ email, password, returnSecureToken: true }),
      },
    );
    const data = (await response.json().catch(() => ({}))) as {
      idToken?: string;
      expiresIn?: string;
      email?: string;
      error?: { message?: string };
    };
    if (!response.ok || !data.idToken) {
      const code = data.error?.message ?? "INVALID_LOGIN_CREDENTIALS";
      throw new ApiError(401, code, code);
    }
    const expiresInSec = Number(data.expiresIn) || 3600;
    return {
      session: data.idToken,
      expires_at: new Date(Date.now() + expiresInSec * 1000).toISOString(),
      email: data.email ?? email,
      auth_mode: "firebase",
    };
  },
  // Server-side Khmer ASR: browser speech APIs do not cover Khmer.
  transcribe: (body: TranscribeRequest) =>
    request<{ text: string }>("/api/v1/advisor/transcribe", {
      method: "POST",
      timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS),
      body: JSON.stringify(body),
    }),
  watchRuns: (session: string, limit = 10) =>
    request<{ runs: AgentRun[] }>(`/api/v1/watch/runs?limit=${limit}`, {
      headers: { authorization: `Bearer ${session}` },
    }),
  watchRun: (session: string, communeCode?: string | null) =>
    request<{ run: AgentRun }>("/api/v1/watch/runs", {
      method: "POST",
      timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS),
      body: JSON.stringify(communeCode ? { commune_code: communeCode } : {}),
      headers: { authorization: `Bearer ${session}` },
    }),
  approveRun: (
    session: string,
    runId: string,
    khmerText?: string,
    englishText?: string,
    options?: { target?: ApproveTarget },
  ) =>
    request<{ run: AgentRun }>(`/api/v1/watch/runs/${runId}/approve`, {
      method: "POST",
      body: JSON.stringify({
        ...(khmerText ? { khmer_text: khmerText } : {}),
        ...(englishText ? { english_text: englishText } : {}),
        ...(options?.target ? { target: options.target } : {}),
      }),
      headers: { authorization: `Bearer ${session}` },
    }),
  rejectRun: (session: string, runId: string) =>
    request<{ run: AgentRun }>(`/api/v1/watch/runs/${runId}/reject`, {
      method: "POST",
      body: JSON.stringify({}),
      headers: { authorization: `Bearer ${session}` },
    }),
  simulateScenario: (body: ScenarioRequest) =>
    request<ScenarioResult>("/api/v1/scenarios/simulate", {
      method: "POST",
      timeoutMs: Math.max(defaultRequestTimeoutMs, LONG_REQUEST_TIMEOUT_MS),
      body: JSON.stringify(body),
    }),
  harvestTriage: (query?: HarvestTriageQuery) =>
    request<HarvestTriageResponse>(`/api/v1/triage/harvest?${harvestTriageQuery(query)}`),
  harvestTriageCsvUrl: (query?: HarvestTriageQuery) =>
    `${API_BASE}/api/v1/triage/harvest.csv?${harvestTriageQuery(query)}`,
  watchAuditChain: (session: string) =>
    request<AuditChainResponse>("/api/v1/watch/audit-chain", {
      headers: { authorization: `Bearer ${session}` },
    }),
  /** CAP 1.2 XML for a published run; not JSON, so it bypasses `request`. */
  watchCapXml: async (session: string, runId: string): Promise<CapXmlResponse> => {
    const response = await fetch(
      `${API_BASE}/api/v1/watch/runs/${encodeURIComponent(runId)}/cap.xml`,
      { headers: { authorization: `Bearer ${session}` }, cache: "no-store" },
    );
    if (!response.ok) {
      throw new ApiError(response.status, `CAP XML unavailable (${response.status})`);
    }
    const header = response.headers.get("X-CAP-Valid");
    return {
      xml: await response.text(),
      valid: header === null ? null : header.toLowerCase() === "true",
    };
  },
  watchChannelInfo: () => request<ChannelInfo>("/api/v1/watch/channel-info"),
  /** Public CAP 1.2 Atom feed of published alerts (no auth). */
  capFeedUrl: () => `${API_BASE}/api/v1/cap/feed.xml`,
};
