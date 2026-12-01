export type LonLat = [number, number];

export interface AreaSummary {
  area: number;
  name: string;
  area_m2: number;
  size_m: [number, number];
  cells: number;
  distance_from_dock_m: number;
}

export interface SiteInfo {
  name: string;
  dock: { lat: number; lon: number; alt_m: number; ellipsoid_m: number; label: string };
  frame: { lat0: number; lon0: number; cell_m: number };
  cell_bounds: [number, number, number, number];
  areas: AreaSummary[];
  features: GeoJSON.FeatureCollection;
  agent: { model: string; configured: boolean };
  w3w_configured: boolean;
  /** Google Map Tiles API key for photorealistic 3D, or null. */
  google_3d_key: string | null;
}

export interface Group {
  id: number;
  label: string;
  cell_count: number;
  area_m2: number;
  size_m: [number, number];
  areas: number[];
  center: LonLat;
  bounds: [number, number, number, number];
  farthest_from_dock_m: number;
  preview: { length_m: number; passes: number; pass_heading_deg: number; est_time_s: number } | null;
  cells: [number, number][];
  path: LonLat[] | null;
}

export interface MissionState {
  version: number;
  total_cells: number;
  total_area_m2: number;
  groups: Group[];
  route: {
    order: number[];
    total_m: number;
    survey_m: number;
    transit_m: number;
    est_time_s: number;
    path: LonLat[];
    /** The sweep against one battery: too big a sweep flies as legs with charge stops (sweep_split.py). */
    sweep?: SweepSplit;
  } | null;
  assumptions: { altitude_m: number; sidelap: number; pass_spacing_m: number; speed_ms: number };
}

export interface SweepSplit {
  fits_one_battery: boolean;
  est_mah: number;
  usable_mah_per_battery?: number;
  legs: { route_m: number; mah: number; minutes: number }[];
  charge_stops?: number;
  /** Where each leg ends and the next one starts. */
  cuts?: LonLat[];
  error?: string;
}

export interface AgentReply {
  reply: string;
  actions: (
    | { type: "focus"; bounds: [number, number, number, number] }
    | { type: "preview"; group_ids: number[] }
    // The agent can't fly: this only shows a Fly button under its reply for the user to press.
    | { type: "offer_fly"; what: "sweep" | "confirm"; sensor?: string; swap_from?: string | null; suspects?: number; full_path?: FullPath }
    // The agent started a flight the user asked for in the chat.
    | { type: "flight_started"; what: "sweep" | "confirm"; sensor?: string | null }
    | { type: "show_results" }
  )[];
  tool_calls: { name: string; input: Record<string, unknown>; ok: boolean; error?: string | null }[];
  usage: { input_tokens: number; output_tokens: number; cache_read_input_tokens: number; calls: number };
  model: string;
  state: MissionState;
}

export interface Telemetry {
  lat: number;
  lon: number;
  alt_m: number;
  heading_deg: number;
  /** Attitude in degrees: roll right side down positive, pitch nose up positive. */
  roll_deg?: number;
  pitch_deg?: number;
  groundspeed_ms: number;
  battery_pct: number;
  voltage_v: number;
  mode: string;
  gps_fix: string;
  satellites: number;
  distance_flown_m: number;
  route_m: number;
  progress_pct: number;
  elapsed_s: number;
  speedup: number;
  message: string;
  /** "sim" for the built-in sim, "sitl" for ArduPilot SITL over MAVLink. */
  source?: "sim" | "sitl";
  waypoints_reached?: number;
  waypoints_total?: number;
  armed?: boolean;
  autopilot_mode?: string;
  connected?: boolean;
  // ---- dashboard panels (both the sim and SITL send these; the sim's health values are placeholders)
  climb_ms?: number;
  airspeed_ms?: number;
  throttle_pct?: number;
  alt_msl_m?: number | null;
  system_status?: string | null;
  dock_distance_m?: number;
  dock_bearing_deg?: number;
  battery?: {
    voltage_v: number;
    current_a: number | null;
    remaining_pct: number;
    consumed_mah: number | null;
    capacity_mah: number | null;
    time_remaining_s: number | null;
  };
  gps?: { fix: string; fix_type: number; satellites: number; hdop: number | null; vdop: number | null; h_acc_m: number | null };
  ekf?: {
    flags_ok: boolean;
    missing: string[];
    const_pos_mode: boolean;
    gps_glitching: boolean;
    variances: Record<string, number>;
    level: Level;
  } | null;
  vibration?: { x: number; y: number; z: number; clipping: [number, number, number]; level: Level } | null;
  rangefinder?: { distance_m: number; min_m: number; max_m: number; in_range: boolean; age_s: number } | null;
  sensors?: { name: string; enabled: boolean; healthy: boolean }[];
  prearm?: { ok: boolean | null; reasons: string[] };
  link?: {
    connected: boolean;
    endpoint: string;
    heartbeat_age_s: number | null;
    packet_loss_pct: number | null;
    vehicle_drop_pct: number | null;
    rc_rssi_pct: number | null;
  };
  nav?: { wp_dist_m: number | null; xtrack_m: number | null; mission_seq: number | null };
  /** The last few log entries; GET /api/messages has the whole log. */
  messages?: LogMessage[];
}

export type Level = "ok" | "warn" | "bad";

export interface LogMessage {
  id: number;
  /** Unix seconds. */
  t: number;
  /** MAVLink MAV_SEVERITY: 0 emergency ... 4 warning, 5 notice, 6 info, 7 debug. */
  severity: number;
  level: string;
  source: "vehicle" | "planner";
  text: string;
}

export type TaskStatus = "pending" | "active" | "done" | "failed";

export interface QueueTask {
  id: string;
  kind: string;
  x: number;
  y: number;
  lon: number;
  lat: number;
  area: number | null;
  service_s: number;
  status: TaskStatus;
  attempts: number;
  leg: number | null;
  note: string;
  /** Probability this suspect is a mine; each reading moves it. */
  p_mine: number;
  readings: { sensor: string; positive: boolean; p_after: number }[];
}

export interface SensorInfo {
  id: string;
  name: string;
  mount: "fixed" | "module";
  role: "sweep" | "confirm";
  simulated: boolean;
  alt_m: number;
  swath_m: number;
  speed_ms: number;
  sees: string;
  where: "fixed" | "drone" | "dock";
}

export interface FullPath {
  sensor: string;
  length_m: number;
  time_s: number;
  mah: number;
  batteries: number;
  fits_one_battery: boolean;
  where: string;
  supported: boolean;
}

export interface Stage {
  id: "sweep" | "resweep" | "magnetometer" | "gpr" | "map";
  title: string;
  sensors: string[];
  status: "done" | "running" | "next" | "later" | "waiting" | "skipped";
  swap_from?: string | null;
  suspects?: number;
  todo?: number;
  simulated?: boolean;
  detail: string;
  full_path?: FullPath;
  bands?: { likely: number; unclear: number; unlikely: number };
  /** map: whether Hand off is possible now, and the stages not done yet. */
  can_hand_off?: boolean;
  not_done?: string[];
  /** resweep: the thermal window now and the next one. */
  window?: { open: boolean; ends: string; next: string | null };
}

/** The simulated time of day (backend simclock.py). */
export interface SimClock {
  day: number;
  time: string;
  hour: number;
  speedup: number;
  thermal: "good" | "fair" | "poor";
  thermal_p: number;
  why: string;
  window_ends: string;
  next_good: string | null;
  windows_opened: number;
}

export interface QueueLeg {
  index: number;
  task_ids: string[];
  distance_m: number;
  time_s: number;
  mah: number;
  pct_of_pack: number;
  end_pct: number;
  charge_after_s: number;
  status: "planned" | "flying" | "done" | "cut_short" | "aborted" | "failed";
  actual: { tasks_done?: number; flight_s?: number | null; mah?: number | null; mah_vs_plan?: number; landed_from_dock_m?: number | null };
  breakdown_s: Record<string, number>;
  path: LonLat[];
}

export interface QueueState {
  version: number;
  phase: "idle" | "flying" | "charging" | "done" | "aborted" | "failed";
  running: boolean;
  /** Queue runs started so far. */
  runs: number;
  /** The confirm sensor of the current or last run. */
  sensor: string;
  rack: { mounted: string; swapping_to: string | null; swap_s: number; sensors: SensorInfo[] };
  stages: Stage[];
  /** Plan stages the user skipped. */
  skipped: string[];
  /** The last hand-off of the probability map. */
  handoff: { time: string } | null;
  message: string;
  counts: Record<TaskStatus, number>;
  tasks: QueueTask[];
  legs: QueueLeg[];
  remaining: { legs: number; charge_stops: number; time_s: number; mah: number };
  charge: { state: "idle" | "settling" | "charging" | "full"; pct: number | null; left_s: number | null };
  energy: {
    pack_mah: number;
    cells: number;
    reserve_pct: number;
    margin: number;
    hover_a: number;
    cruise_a: number;
    usable_mah: number;
    hover_minutes_to_reserve: number;
    charge_c: number;
    charge_speedup: number;
    calibrated: boolean;
  };
  service: { alt_m: number; guard_pct: number };
  field: DivotField;
}

export interface PlacedDivot {
  id: string;
  x: number;
  y: number;
  lon: number;
  lat: number;
  area: number | null;
  found_task: string | null;
  found_error_m: number | null;
  seen: boolean;
}

export interface DivotField {
  placed: PlacedDivot[];
  scanning: boolean;
  waiting_for_charge: boolean;
  scans: number;
  last_scan: { index: number; found: number; not_covered: number; aborted: boolean } | null;
  found: number;
  not_found: number;
  mean_error_m: number | null;
  camera: { footprint_m: number; pos_err_m: number };
  clock: SimClock;
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let detail = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (j.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return r.json() as Promise<T>;
}

export interface ResultRow {
  id: string;
  area: number | null;
  lon: number;
  lat: number;
  p_mine: number;
  band: "likely" | "unclear" | "unlikely";
  status: string;
  note: string;
  readings: { sensor: string; positive: boolean }[];
}

/** The probability map as a results report (backend stages.report). */
export interface SurveyReport {
  time: string;
  site: string;
  bands: { likely: number; unclear: number; unlikely: number };
  suspects: ResultRow[];
  sweeps: number;
  areas_swept: number[];
  areas_nothing_found: number[];
  stages: { id: string; title: string; status: string }[];
  simulated: boolean;
  caveat: string;
  handoff: { time: string } | null;
}

export type FlightEvent = "sweep_done" | "confirm_done" | "thermal_window";

export const api = {
  site: () => req<SiteInfo>("GET", "/api/site"),
  state: () => req<MissionState>("GET", "/api/state"),
  select: (op: string, cells: [number, number][] = [], box?: [number, number, number, number]) =>
    req<MissionState>("POST", "/api/selection", { op, cells, box }),
  preview: () => req<MissionState>("POST", "/api/preview", {}),
  chat: (message: string) => req<AgentReply>("POST", "/api/agent", { message }),
  /** A sweep or confirm run ended: the agent reports it (once per flight; 409 if already reported). */
  agentEvent: (kind: FlightEvent) => req<AgentReply>("POST", "/api/agent/event", { kind }),
  chatReset: () => req<{ ok: boolean }>("POST", "/api/agent/reset"),
  w3w: (i: number, j: number) =>
    req<{ words: string | null; error?: string; lat: number; lon: number; cached?: boolean }>("GET", `/api/w3w?i=${i}&j=${j}`),
  buildings: () => req<GeoJSON.FeatureCollection & { source: string; error: string | null }>("GET", "/api/buildings"),
  fly: () => req<{ ok: boolean }>("POST", "/api/fly"),
  abort: () => req<{ ok: boolean }>("POST", "/api/abort"),
  messages: () => req<{ messages: LogMessage[] }>("GET", "/api/messages"),
  queue: () => req<QueueState>("GET", "/api/queue"),
  setClock: (body: { hour?: number; speedup?: number }) => req<QueueState>("POST", "/api/clock", body),
  report: () => req<SurveyReport>("GET", "/api/report"),
  handOff: () => req<{ report: SurveyReport; queue: QueueState }>("POST", "/api/handoff"),
  skipStage: (stage: string, skip: boolean) => req<QueueState>("POST", "/api/stages/skip", { stage, skip }),
  divots: (count: number, areas: number[] | null, seed: number | null) =>
    req<QueueState>("POST", "/api/queue/divots", { count, areas, seed }),
  queueRun: (sensor?: string) => req<QueueState>("POST", "/api/queue/run", sensor ? { sensor } : {}),
  queueAbort: () => req<QueueState>("POST", "/api/queue/abort"),
  queueClear: () => req<QueueState>("POST", "/api/queue/clear"),
  placed: (body: { op: "add" | "remove" | "clear" | "scatter"; points?: LonLat[]; ids?: string[]; count?: number; areas?: number[] | null }) =>
    req<QueueState>("POST", "/api/field/divots", body),
};
