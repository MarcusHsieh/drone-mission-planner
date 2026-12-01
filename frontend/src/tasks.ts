// The Tasks panel and its map layers: fake divots as a task queue, the legs
// the planner split them into (one battery each, charge stops between), and
// each task's status as the drone works through them.
//
// The backend owns the queue and the loop (backend/app/task_queue.py); this
// file only draws GET /api/queue, polling faster while the queue runs.

import maplibregl, { GeoJSONSource, Map as MLMap } from "maplibre-gl";
import { api, FullPath, QueueLeg, QueueState, QueueTask, Stage, TaskStatus } from "./api";

const $ = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T;
const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const fmtInt = (n: number) => Math.round(n).toLocaleString("en-US");
const fmtMin = (s: number) => (s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min` : `${(s / 60).toFixed(1)} min`);

export const STATUS_COLOR: Record<TaskStatus, string> = {
  pending: "#facc15",
  active: "#22d3ee",
  done: "#4ade80",
  failed: "#f87171",
};
// Once a suspect has a confirm reading, its marker shows its probability band instead of its status.
export const P_COLOR = { likely: "#ef4444", unclear: "#f59e0b", unlikely: "#94a3b8" };
export const pBand = (p: number) => (p >= 0.7 ? "likely" : p <= 0.3 ? "unlikely" : "unclear");
const taskColor = (t: QueueTask) => (t.readings.length && t.status !== "active" ? P_COLOR[pBand(t.p_mine)] : STATUS_COLOR[t.status]);
const SENSOR_SHORT: Record<string, string> = { rgb: "RGB", thermal: "Thermal", thermal_read: "Thermal (re-sweep)", magnetometer: "Magnetometer", gpr: "GPR" };
export const sensorName = (id: string) => SENSOR_SHORT[id] ?? id;
export const fmtFullPath = (f: FullPath) =>
  `${(f.length_m / 1000).toFixed(1)} km, about ${fmtMin(f.time_s)}, ${f.batteries} batteries`;

// Leg colors, distinct from the selection palette's first entries.
const LEG_COLORS = ["#f472b6", "#a78bfa", "#fb923c", "#60a5fa", "#34d399", "#e879f9", "#fbbf24", "#94a3b8"];
const legColor = (i: number) => LEG_COLORS[(i - 1) % LEG_COLORS.length];

const LEG_STATUS: Record<QueueLeg["status"], string> = {
  planned: "Planned",
  flying: "Flying",
  done: "Done",
  cut_short: "Cut short",
  aborted: "Aborted",
  failed: "Failed",
};

let map: MLMap | null = null;
let placing = false;

function setPlacing(on: boolean) {
  placing = on;
  $("#btn-place").classList.toggle("active", on);
  $("#btn-place").textContent = on ? "Placing… (click to stop)" : "Place on map";
  if (map) map.getCanvas().style.cursor = on ? "crosshair" : "";
}
let q: QueueState | null = null;
let lastVersion = -1;
let focusFn: (b: [number, number, number, number]) => void = () => {};
let toastFn: (m: string) => void = () => {};

export function setupTasks(focus: (b: [number, number, number, number]) => void, toast: (m: string) => void): void {
  focusFn = focus;
  toastFn = toast;
  $("#btn-divots").addEventListener("click", async () => {
    const count = Number($<HTMLInputElement>("#divot-count").value) || 20;
    const raw = $<HTMLInputElement>("#divot-areas").value.trim();
    const areas = raw ? raw.split(/[\s,]+/).map(Number).filter((n) => Number.isInteger(n) && n > 0) : null;
    await act(() => api.divots(count, areas && areas.length ? areas : null, null), true);
  });
  $("#btn-queue-run").addEventListener("click", () => act(api.queueRun));
  $("#btn-place").addEventListener("click", () => setPlacing(!placing));
  $("#btn-scatter").addEventListener("click", () => act(() => api.placed({ op: "scatter", count: 10, areas: [1] })));
  $("#btn-placed-clear").addEventListener("click", () => act(() => api.placed({ op: "clear" })));
  $("#btn-queue-abort").addEventListener("click", () => act(api.queueAbort));
  $("#btn-queue-clear").addEventListener("click", () => act(api.queueClear));
  poll();
}

async function act(fn: () => Promise<QueueState>, zoom = false) {
  try {
    render(await fn());
    if (zoom && q?.tasks.length) focusFn(boundsOf(q.tasks.map((t) => [t.lon, t.lat])));
  } catch (e) {
    toastFn((e as Error).message);
  }
}

async function poll() {
  try {
    render(await api.queue());
  } catch {
    /* backend restarting: try again */
  }
  setTimeout(poll, q?.running || q?.field.scanning ? 500 : 2000);
}

/** Call once the map style has loaded. */
export function addTaskLayers(m: MLMap): void {
  map = m;
  m.addSource("legs", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  m.addLayer({
    id: "legs-planned", type: "line", source: "legs", filter: ["==", ["get", "planned"], true],
    layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": ["get", "color"], "line-width": 2, "line-dasharray": [2, 2], "line-opacity": 0.9 },
  });
  m.addLayer({
    id: "legs-flown", type: "line", source: "legs", filter: ["==", ["get", "planned"], false],
    layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": ["get", "color"], "line-width": 1.5, "line-opacity": 0.45 },
  });
  m.addSource("placed", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  m.addLayer({
    id: "placed", type: "circle", source: "placed",
    paint: {
      // Flat on the ground when the map is tilted (the default faces the camera).
      "circle-pitch-alignment": "map",
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 15, 5, 19, 11],
      "circle-color": "rgba(0,0,0,0)",
      "circle-stroke-color": ["get", "color"],
      "circle-stroke-width": 1.5,
      "circle-stroke-opacity": 0.9,
    },
  });
  m.addSource("divots", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  m.addLayer({
    id: "divots", type: "circle", source: "divots",
    paint: {
      "circle-pitch-alignment": "map",
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 15, 4, 19, 8],
      "circle-color": ["get", "color"],
      "circle-stroke-color": "#0f172a",
      "circle-stroke-width": ["case", ["==", ["get", "status"], "active"], 3, 1.5],
    },
  });
  m.on("mouseenter", "divots", () => (m.getCanvas().style.cursor = "pointer"));
  m.on("mouseleave", "divots", () => (m.getCanvas().style.cursor = placing ? "crosshair" : ""));
  if (q) drawMap(q);
}

/** True (and a popup shown) if the click hit a divot, so the map shouldn't toggle a cell. */
export function clickDivot(e: maplibregl.MapMouseEvent): boolean {
  if (!map || !map.getLayer("divots")) return false;
  if (placing) {
    const hit = map.queryRenderedFeatures(e.point, { layers: ["placed"] })[0];
    if (hit) act(() => api.placed({ op: "remove", ids: [String(hit.properties?.id)] }));
    else act(() => api.placed({ op: "add", points: [[e.lngLat.lng, e.lngLat.lat]] }));
    return true;
  }
  const f = map.queryRenderedFeatures(e.point, { layers: ["divots"] })[0];
  if (!f) return false;
  const t = q?.tasks.find((x) => x.id === f.properties?.id);
  if (t) showTask(t);
  return true;
}

function showTask(t: QueueTask) {
  if (!map) return;
  new maplibregl.Popup({ offset: 10, maxWidth: "260px" })
    .setLngLat([t.lon, t.lat])
    .setHTML(
      `<b>${esc(t.id)}</b> · suspect${t.area ? ` in area ${t.area}` : ""}
       <div><span class="task-status ${t.status}">${t.status}</span>${t.leg ? ` · leg ${t.leg}` : ""}${t.attempts ? ` · ${t.attempts} ${t.attempts === 1 ? "try" : "tries"}` : ""}</div>
       <div><b>${Math.round(t.p_mine * 100)}%</b> likely a mine${t.readings.length ? "" : " (sweep detection only)"}</div>
       ${t.readings.map((r) => `<div class="muted">${esc(sensorName(r.sensor))}: ${r.positive ? "positive" : "negative"} → ${Math.round(r.p_after * 100)}%</div>`).join("")}
       <div class="muted">${t.x.toFixed(1)} m E, ${t.y.toFixed(1)} m N of the dock · ${t.service_s} s on station</div>
       ${t.note ? `<div class="muted">${esc(t.note)}</div>` : ""}`,
    )
    .addTo(map);
}

let lastDock = "";
let promptedWindow = -1;
function render(s: QueueState) {
  // A sweep or confirm run that was running in the last snapshot and isn't now has ended:
  // main.ts asks the agent to report it.
  if (q && q.field.scanning && !s.field.scanning) window.dispatchEvent(new CustomEvent("flight-ended", { detail: "sweep_done" }));
  if (q && q.running && !s.running && s.runs > 0) window.dispatchEvent(new CustomEvent("flight-ended", { detail: "confirm_done" }));
  // A good thermal window opened with the re-sweep still to do: the agent offers it (the backend
  // checks the rest and prompts once per window, also for the tabs that didn't see it open).
  const rs = s.stages.find((st) => st.id === "resweep");
  if (rs?.status === "next" && !s.running && !s.field.scanning && s.field.clock.windows_opened !== promptedWindow) {
    promptedWindow = s.field.clock.windows_opened;
    window.dispatchEvent(new CustomEvent("flight-ended", { detail: "thermal_window" }));
  }
  q = s;
  window.dispatchEvent(new Event("queue-state"));
  // The dock charges on its own, without bumping the queue's version: redraw the panel for it.
  const c = s.field.clock;
  const dock = JSON.stringify([s.charge, s.field.scanning, s.field.waiting_for_charge, s.message, s.rack, c.time, c.thermal, s.stages.map((st) => st.status)]);
  if (s.version === lastVersion) {
    if (dock !== lastDock) {
      lastDock = dock;
      drawPanel(s);
    }
    return updateButtons();
  }
  lastVersion = s.version;
  lastDock = dock;
  drawMap(s);
  drawPanel(s);
  updateButtons();
}

/** One divot for the 3D view: tasks by status color, placed ones white until found. */
export interface DivotPoint {
  lon: number;
  lat: number;
  color: string;
  kind: "task" | "placed";
}
let divotsFn: (list: DivotPoint[]) => void = () => {};
/** Get every divot (tasks and placed) whenever they change, for the 3D view. */
export function onDivots(fn: (list: DivotPoint[]) => void): void {
  divotsFn = fn;
  if (q) fn(divotPoints(q));
}

function divotPoints(s: QueueState): DivotPoint[] {
  return [
    ...s.field.placed.filter((d) => !d.found_task).map((d) => ({ lon: d.lon, lat: d.lat, color: "#f8fafc", kind: "placed" as const })),
    ...s.tasks.map((t) => ({ lon: t.lon, lat: t.lat, color: taskColor(t), kind: "task" as const })),
  ];
}

function drawMap(s: QueueState) {
  divotsFn(divotPoints(s));
  if (!map?.getSource("divots")) return;
  (map.getSource("divots") as GeoJSONSource).setData({
    type: "FeatureCollection",
    features: s.tasks.map((t) => ({
      type: "Feature",
      properties: { id: t.id, status: t.status, color: taskColor(t) },
      geometry: { type: "Point", coordinates: [t.lon, t.lat] },
    })),
  });
  (map.getSource("placed") as GeoJSONSource).setData({
    type: "FeatureCollection",
    features: s.field.placed.map((d) => ({
      type: "Feature",
      // White: hidden, not found yet. Green: found.
      properties: { id: d.id, color: d.found_task ? "#4ade80" : "#f8fafc" },
      geometry: { type: "Point", coordinates: [d.lon, d.lat] },
    })),
  });
  (map.getSource("legs") as GeoJSONSource).setData({
    type: "FeatureCollection",
    features: s.legs.map((l) => ({
      type: "Feature",
      properties: { index: l.index, color: legColor(l.index), planned: l.status === "planned" || l.status === "flying" },
      geometry: { type: "LineString", coordinates: l.path },
    })),
  });
}

// ---------------------------------------------------------------- the survey plan (Plan panel)
const STAGE_MARK: Record<Stage["status"], string> = { done: "✓", running: "●", next: "→", later: "○", waiting: "◷", skipped: "–" };
const SKIPPABLE = new Set(["resweep", "magnetometer", "gpr"]);
const THERMAL_COLOR = { good: "#4ade80", fair: "#f59e0b", poor: "#f87171" };
// Jump the simulated clock: start of the morning window, midday, start of the evening window.
const CLOCK_JUMPS: [string, number][] = [["Dawn", 5.5], ["Noon", 12.5], ["Dusk", 17]];

function clockRow(s: QueueState): string {
  const c = s.field.clock;
  const jumps = CLOCK_JUMPS.map(([label, h]) => `<button class="small ghost" data-clock="${h}" title="Jump the simulated clock to ${String(Math.floor(h)).padStart(2, "0")}:${h % 1 ? "30" : "00"}">${label}</button>`).join("");
  return `<div class="sim-clock" title="${esc(c.why)}. The clock runs ${c.speedup}x real time.">
    <span class="clock-time">Day ${c.day} · ${c.time}</span>
    <span class="chip" style="color:${THERMAL_COLOR[c.thermal]};border-color:${THERMAL_COLOR[c.thermal]}">thermal ${c.thermal}</span>
    <span class="row clock-jumps">${jumps}</span>
  </div>`;
}

function drawStages(s: QueueState) {
  const rack = s.rack;
  const tools = rack.sensors
    .map((x) => {
      const where = x.where === "fixed" ? "always on" : x.where === "drone" ? (rack.swapping_to ? "swapping off" : "mounted") : rack.swapping_to === x.id ? "swapping on" : "on the dock";
      return `<span class="tool-chip ${x.where}" title="${esc(x.sees)}">${esc(sensorName(x.id))}<small>${where}</small></span>`;
    })
    .join("");
  const busy = s.running || s.field.scanning;
  const rows = s.stages
    .map((st, i) => {
      const swap = st.swap_from && st.status !== "done" ? `<div class="muted small">Swap on the dock: ${esc(sensorName(st.swap_from))} → ${esc(sensorName(st.id === "sweep" ? "thermal" : st.id))}</div>` : "";
      let actions = "";
      if (st.id === "sweep" && st.status !== "running") {
        actions = `<button class="small ${st.status === "done" ? "ghost" : ""}" data-stage-fly="sweep" ${busy ? "disabled" : ""}>${st.status === "done" ? "Sweep again" : "Fly sweep"}</button>`;
      } else if (st.id === "resweep" && st.status === "next") {
        actions = `<button class="small" data-stage-fly="sweep" ${busy ? "disabled" : ""}>Fly re-sweep</button>`;
      } else if ((st.id === "magnetometer" || st.id === "gpr") && !["running", "done", "skipped"].includes(st.status)) {
        const fp = st.full_path!;
        actions = `<button class="small" data-stage-fly="${st.id}" ${busy || !st.todo ? "disabled" : ""}>Fly on ${st.todo ?? 0} suspects</button>
          <button class="small ghost" disabled title="Covering ${esc(fp.where)} with a ${st.id === "gpr" ? "0.5" : "1"} m strip. Needs a low strip coverage path, which isn't built yet.">Full path: ${fmtFullPath(fp)}</button>`;
      }
      if (st.id === "map" && st.status === "done") {
        actions = `<button class="small ghost" data-results>Open results</button>`;
      } else if (st.id === "map" && st.can_hand_off) {
        const early = (st.not_done ?? []).length > 0;
        actions = `<button class="small ${early ? "ghost" : ""}" data-handoff title="${early ? `Not done yet: ${esc((st.not_done ?? []).join("; "))}` : "Mark the map handed off and open the results"}">${early ? "Hand off now" : "Hand off"}</button>`;
      }
      if (SKIPPABLE.has(st.id) && st.status !== "running" && st.status !== "done")
        actions += `<button class="small ghost" data-stage-skip="${st.id}" data-skip="${st.status === "skipped" ? "0" : "1"}">${st.status === "skipped" ? "Unskip" : "Skip"}</button>`;
      const bands = st.bands
        ? `<div class="p-bands"><span style="color:${P_COLOR.likely}">● ${st.bands.likely} likely</span><span style="color:${P_COLOR.unclear}">● ${st.bands.unclear} unclear</span><span style="color:${P_COLOR.unlikely}">● ${st.bands.unlikely} unlikely</span></div>`
        : "";
      return `<li class="stage ${st.status}">
        <div class="stage-head"><span class="stage-mark">${STAGE_MARK[st.status]}</span><b>${i + 1}. ${esc(st.title)}</b></div>
        <div class="muted small">${esc(st.detail)}</div>${swap}${bands}
        ${actions ? `<div class="row stage-actions">${actions}</div>` : ""}
      </li>`;
    })
    .join("");
  const simNote = `<div class="sim-note muted small"><span class="chip warn">simulated</span> Every sensor here is simulated, the cameras included: readings come from the hidden placed objects, not hardware.</div>`;
  $("#plan-stages").innerHTML = `${clockRow(s)}${simNote}<div class="tool-rack">${tools}</div><ol class="stages">${rows}</ol>`;
  $("#plan-stages").querySelectorAll<HTMLButtonElement>("[data-clock]").forEach((b) =>
    b.addEventListener("click", () => act(() => api.setClock({ hour: Number(b.dataset.clock) }))),
  );
  $("#plan-stages").querySelector<HTMLButtonElement>("[data-results]")?.addEventListener("click", () => window.dispatchEvent(new Event("open-results")));
  $("#plan-stages").querySelector<HTMLButtonElement>("[data-handoff]")?.addEventListener("click", async () => {
    try {
      const r = await api.handOff();
      render(r.queue);
      window.dispatchEvent(new CustomEvent("open-results", { detail: r.report }));
    } catch (e) {
      toastFn((e as Error).message);
    }
  });
  $("#plan-stages").querySelectorAll<HTMLButtonElement>("[data-stage-skip]").forEach((b) =>
    b.addEventListener("click", () => act(() => api.skipStage(b.dataset.stageSkip!, b.dataset.skip === "1"))),
  );
  $("#plan-stages").querySelectorAll<HTMLButtonElement>("[data-stage-fly]").forEach((b) =>
    b.addEventListener("click", () => {
      const id = b.dataset.stageFly!;
      if (id === "sweep") {
        const fly = $<HTMLButtonElement>("#btn-fly");
        if (fly.disabled) toastFn("Select an area and preview its path first (or ask the agent to plan a sweep).");
        else fly.click();
      } else act(() => api.queueRun(id));
    }),
  );
}

function drawPanel(s: QueueState) {
  drawStages(s);
  const c = s.counts;
  const n = s.tasks.length;
  const phase = s.running ? s.phase : n ? s.phase : "idle";
  $("#queue-status").innerHTML = `
    <div class="drone-status"><span class="mode queue-${phase}">${phase.toUpperCase()}</span> ${esc(s.message)}</div>
    ${dockLine(s.charge)}
    ${n ? `<div class="task-counts">${(["pending", "active", "done", "failed"] as TaskStatus[]).map((k) => `<span class="task-status ${k}">${c[k]} ${k}</span>`).join("")}</div>` : ""}
    ${s.remaining.legs ? `<div class="muted small">Left to fly: ${s.remaining.legs} leg${s.remaining.legs === 1 ? "" : "s"}, ${s.remaining.charge_stops} charge stop${s.remaining.charge_stops === 1 ? "" : "s"}, about ${fmtMin(s.remaining.time_s)} including charging, ${fmtInt(s.remaining.mah)} mAh.</div>` : ""}`;

  $("#queue-legs").innerHTML = s.legs.length
    ? `<table class="legs">
        <thead><tr><th>Leg</th><th>Tasks</th><th>km</th><th>min</th><th title="Predicted energy (mAh), % of the pack">mAh</th><th title="Predicted battery left on landing">Lands</th><th title="Minutes on the dock charging afterwards (real time)">Charge</th><th>Status</th><th title="Measured by the vehicle: mAh, and times the prediction">Actual</th></tr></thead>
        <tbody>${s.legs.map(legRow).join("")}</tbody>
      </table>`
    : n
      ? ""
      : `<div class="empty">No suspects yet. Sweep an area or generate suspects: the planner splits the confirm revisits into legs that each fit on one battery, with a charge stop on the dock between legs.</div>`;
  $("#queue-legs").querySelectorAll<HTMLElement>("[data-leg]").forEach((el) =>
    el.addEventListener("click", () => {
      const l = q?.legs.find((x) => x.index === Number(el.dataset.leg));
      if (l) focusFn(boundsOf(l.path));
    }),
  );

  $("#queue-tasks").innerHTML = n
    ? `<div class="task-chips">${s.tasks.map((t) => `<button class="task-chip ${t.status}" data-task="${esc(t.id)}" title="${esc(`${t.id}: ${t.status}${t.area ? `, area ${t.area}` : ""}${t.leg ? `, leg ${t.leg}` : ""}${t.note ? `. ${t.note}` : ""}`)}">${esc(t.id)}</button>`).join("")}</div>`
    : "";
  $("#queue-tasks").querySelectorAll<HTMLElement>("[data-task]").forEach((el) =>
    el.addEventListener("click", () => {
      const t = q?.tasks.find((x) => x.id === el.dataset.task);
      if (!t) return;
      map?.easeTo({ center: [t.lon, t.lat], zoom: Math.max(map.getZoom(), 18.5) });
      showTask(t);
    }),
  );

  const f = s.field;
  const ls = f.last_scan;
  $("#field-status").innerHTML = f.scanning
    ? f.waiting_for_charge ? `<b>Sweep waiting for charge…</b>` : `<b>Sweeping…</b> ${f.found} found so far.`
    : f.placed.length || f.scans
      ? `${f.placed.length} placed (hidden from the planner, white rings) · ${f.found} found by sweeps${ls ? `. Last sweep: ${ls.found} found, ${ls.not_covered} never under the camera.` : "."}${f.mean_error_m != null ? ` Found positions are ${f.mean_error_m} m off on average.` : ""}`
      : `Place hidden targets on the map, preview a path over them (or ask the agent to plan a sweep), then press Fly. The camera sees a ${f.camera.footprint_m} m strip and finds every target that passes under it.`;
  const e = s.energy;
  $("#queue-model").innerHTML = `<b>Energy model${e.calibrated ? "" : " (uncalibrated placeholders)"}:</b> ${e.cells}S ${fmtInt(e.pack_mah)} mAh, land with ≥ ${e.reserve_pct}% left
    (${fmtInt(e.usable_mah)} mAh per leg), ${e.hover_a} A hover, ${e.cruise_a} A cruise, ×${e.margin} margin: about ${e.hover_minutes_to_reserve} min of hover per leg.
    Tasks: descend to ${s.service.alt_m} m, hold, climb back. Charging at ${e.charge_c}C, simulated ${e.charge_speedup}× faster.
    A leg returns early if the vehicle's battery drops under ${s.service.guard_pct}%. Not real flight times: calibrate with logged flights first.`;
}

function legRow(l: QueueLeg): string {
  const a = l.actual;
  const done = a.tasks_done ?? (q ? l.task_ids.filter((id) => q!.tasks.find((t) => t.id === id)?.status === "done").length : 0);
  const actual = a.mah != null
    ? `${fmtInt(a.mah)}${a.mah_vs_plan ? ` <span class="muted">${a.mah_vs_plan}×</span>` : ""}`
    : l.status === "flying" ? "…" : "";
  return `<tr data-leg="${l.index}" class="leg-${l.status}" title="Leg ${l.index}: ${l.task_ids.join(", ")}. Click to zoom.">
    <td><span class="swatch" style="background:${legColor(l.index)}"></span>${l.index}</td>
    <td>${l.status === "planned" ? "" : `${done}/`}${l.task_ids.length}</td>
    <td>${(l.distance_m / 1000).toFixed(1)}</td>
    <td>${(l.time_s / 60).toFixed(1)}</td>
    <td>${fmtInt(l.mah)} <span class="muted">${Math.round(l.pct_of_pack)}%</span></td>
    <td>${l.end_pct.toFixed(0)}%</td>
    <td>${l.charge_after_s ? Math.round(l.charge_after_s / 60) : "—"}</td>
    <td>${LEG_STATUS[l.status]}</td>
    <td>${actual}</td>
  </tr>`;
}

/** The dock charges on its own whenever the drone sits on it. */
function dockLine(ch: QueueState["charge"]): string {
  if (!ch || ch.pct == null || ch.state === "idle") return "";
  const label = ch.state === "full" ? "On the dock, full"
    : ch.state === "settling" ? `On the dock at ${ch.pct.toFixed(0)}%, charging starts in a moment`
    : `Charging on the dock ${ch.pct.toFixed(0)}%${ch.left_s != null ? ` · ${fmtMin(ch.left_s)} to full (real time)` : ""}`;
  return `<div class="progress" title="Simulated: the dock charges whenever the drone sits on it"><div style="width:${ch.pct}%;background:#16a34a"></div><span>${label}</span></div>`;
}

function updateButtons() {
  const running = !!q?.running;
  const pending = (q?.counts.pending ?? 0) > 0;
  $<HTMLButtonElement>("#btn-queue-run").disabled = running || !pending;
  $<HTMLButtonElement>("#btn-queue-abort").disabled = !running;
  $<HTMLButtonElement>("#btn-queue-clear").disabled = running || !q?.tasks.length;
  const scanning = !!q?.field.scanning;
  $<HTMLButtonElement>("#btn-divots").disabled = running || scanning;
  $<HTMLButtonElement>("#btn-scatter").disabled = scanning;
  $<HTMLButtonElement>("#btn-placed-clear").disabled = scanning || !q?.field.placed.length;
  if (scanning) $<HTMLButtonElement>("#btn-queue-run").disabled = true;
  document.dispatchEvent(new Event("task-buttons"));  // the chat's Fly offer mirrors Run queue
}

export const queueState = () => q;
export const queueRunning = () => !!q?.running || !!q?.field.scanning;
/** A sweep is waiting on the dock for charge (abortable before takeoff). */
export const surveyWaiting = () => !!q?.field.waiting_for_charge;
export const refreshTaskButtons = () => updateButtons();

function boundsOf(pts: [number, number][]): [number, number, number, number] {
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}
