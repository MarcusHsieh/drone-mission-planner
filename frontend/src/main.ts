import maplibregl, { GeoJSONSource, LngLatBoundsLike, Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";
import { api, AgentReply, FlightEvent, SweepSplit, SiteInfo, Group, MissionState, Telemetry } from "./api";
import { LocalFrame } from "./geo";
import { Flight3D } from "./view3d";
import { Dashboard } from "./layout";
import { setupPanels, updatePanels } from "./panels";
import { setupResults } from "./results";
import { addTaskLayers, clickDivot, fmtFullPath, onDivots, queueRunning, queueState, refreshTaskButtons, sensorName, setupTasks, surveyWaiting } from "./tasks";

// Distinct, readable on satellite imagery.
const PALETTE = ["#22d3ee", "#f472b6", "#facc15", "#a78bfa", "#fb923c", "#4ade80", "#60a5fa", "#f87171"];
const groupColor = (id: number) => PALETTE[(id - 1) % PALETTE.length];

const SUGGESTIONS = [
  "Select the west field",
  "Add the east field. What's the total area?",
  "Plan a sweep of the east field",
  "Plan the confirm run for what we found",
  "Clear the selection",
];

const $ = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T;
const fmtInt = (n: number) => Math.round(n).toLocaleString("en-US");
const fmtTime = (s: number) => {
  s = Math.round(s);
  const m = Math.floor(s / 60);
  return m ? `${m} min ${s % 60} s` : `${s} s`;
};
const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

let site: SiteInfo;
let frame: LocalFrame;
let map: MLMap;
let state: MissionState | null = null;
let flying = false;
let flight3d: Flight3D;
type ViewMode = "2d" | "3d" | "chase";
let viewMode: ViewMode = "2d";

// ---------------------------------------------------------------- map setup
function emptyFC(): GeoJSON.FeatureCollection {
  return { type: "FeatureCollection", features: [] };
}

function buildMap() {
  map = new maplibregl.Map({
    container: "map",
    center: [site.dock.lon, site.dock.lat],
    zoom: 16.3,
    maxZoom: 21,
    maxPitch: 75,
    // No terrain: keep the camera center free so the chase camera can look at the drone in the air.
    centerClampedToGround: false,
    boxZoom: false,
    doubleClickZoom: false,
    style: {
      version: 8,
      sources: {
        satellite: {
          type: "raster",
          tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
          tileSize: 256,
          maxzoom: 19,
          attribution: "Imagery © Esri, Maxar, Earthstar Geographics",
        },
        osm: {
          type: "raster",
          tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
          tileSize: 256,
          maxzoom: 19,
          attribution: "© OpenStreetMap contributors",
        },
      },
      layers: [
        { id: "satellite", type: "raster", source: "satellite" },
        { id: "osm", type: "raster", source: "osm", layout: { visibility: "none" } },
      ],
    },
  });
  // The map lives in a dashboard panel that can be resized, moved, hidden in a
  // tab and shown again; resize the map with its panel every time.
  new ResizeObserver(() => {
    const el = $("#map");
    if (el.clientWidth > 0 && el.clientHeight > 0) map.resize();
  }).observe($("#map"));
  // Zoom buttons only: the compass is our own, larger one (setupCompass).
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  map.on("load", () => {
    addSiteLayers();
    addDynamicLayers();
    addTaskLayers(map);
    addMarkers();
    setupCompass();
    flight3d = new Flight3D(frame);
    flight3d.onPose = chaseCamera;
    map.addLayer(flight3d);
    onDivots((list) => flight3d.setMarkers(list.map((d) => {
      const [x, y] = frame.toXY(d.lon, d.lat);
      return { x, y, color: d.color, kind: d.kind };
    })));
    map.fitBounds(siteBounds(), { padding: 40, duration: 0 });
    updateGrid();
    if (state) renderState(state);
  });
  map.on("moveend", updateGrid);
}

function siteBounds(): LngLatBoundsLike {
  const [i0, j0, i1, j1] = site.cell_bounds;
  const a = frame.toLonLat(i0 * frame.cellM, j0 * frame.cellM);
  const b = frame.toLonLat(i1 * frame.cellM, j1 * frame.cellM);
  return [a, b];
}

function addSiteLayers() {
  map.addSource("site", { type: "geojson", data: site.features });
  const kind = (k: string | string[]): maplibregl.FilterSpecification =>
    Array.isArray(k) ? ["in", ["get", "kind"], ["literal", k]] : ["==", ["get", "kind"], k];
  map.addLayer({ id: "area-fill", type: "fill", source: "site", filter: kind("area"), paint: { "fill-color": "#86efac", "fill-opacity": 0.1 } });
  map.addLayer({ id: "area-line", type: "line", source: "site", filter: kind("area"), paint: { "line-color": "#bbf7d0", "line-width": 1.5, "line-opacity": 0.9 } });
  map.addLayer({ id: "parking-line", type: "line", source: "site", filter: kind("parking"), paint: { "line-color": "#cbd5e1", "line-width": 1, "line-dasharray": [2, 2], "line-opacity": 0.6 } });
  map.addLayer({ id: "building-line", type: "line", source: "site", filter: kind("building"), paint: { "line-color": "#fbbf24", "line-width": 1, "line-opacity": 0.7 } });
}

function addDynamicLayers() {
  map.addSource("grid", { type: "geojson", data: emptyFC() });
  map.addLayer({ id: "grid", type: "line", source: "grid", paint: { "line-color": "#ffffff", "line-opacity": 0.22, "line-width": 0.6 } });

  map.addSource("cells", { type: "geojson", data: emptyFC() });
  map.addLayer({ id: "cells-fill", type: "fill", source: "cells", paint: { "fill-color": ["get", "color"], "fill-opacity": 0.45 } });
  map.addLayer({ id: "cells-outline", type: "line", source: "cells", minzoom: 18, paint: { "line-color": ["get", "color"], "line-width": 0.6, "line-opacity": 0.9 } });

  map.addSource("route", { type: "geojson", data: emptyFC() });
  map.addLayer({ id: "route-transit", type: "line", source: "route", filter: ["==", ["get", "kind"], "route"], paint: { "line-color": "#ffffff", "line-width": 1.5, "line-dasharray": [1.5, 2], "line-opacity": 0.85 } });
  map.addLayer({ id: "path-casing", type: "line", source: "route", filter: ["==", ["get", "kind"], "path"], layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": "#0f172a", "line-width": 4.5, "line-opacity": 0.7 } });
  map.addLayer({ id: "path", type: "line", source: "route", filter: ["==", ["get", "kind"], "path"], layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": ["get", "color"], "line-width": 2.5 } });

  // Where a sweep too big for one battery splits into legs: one leg lands to charge, the next takes off from there.
  map.addLayer({ id: "sweep-cuts", type: "circle", source: "route", filter: ["==", ["get", "kind"], "cut"], paint: { "circle-radius": 7, "circle-color": "#0f172a", "circle-stroke-color": "#f8fafc", "circle-stroke-width": 3 } });

  map.addSource("trail", { type: "geojson", data: emptyFC() });
  map.addLayer({ id: "trail", type: "line", source: "trail", paint: { "line-color": "#f8fafc", "line-width": 2, "line-opacity": 0.9 } });

  map.addSource("box", { type: "geojson", data: emptyFC() });
  map.addLayer({ id: "box-fill", type: "fill", source: "box", paint: { "fill-color": ["get", "color"], "fill-opacity": 0.2 } });
  map.addLayer({ id: "box-line", type: "line", source: "box", paint: { "line-color": ["get", "color"], "line-width": 1.5 } });
}

let droneMarker: maplibregl.Marker;
function addMarkers() {
  const dock = document.createElement("div");
  dock.className = "dock-marker";
  dock.title = site.dock.label;
  dock.innerHTML = "<span>DOCK</span>";
  // Marker elements sit inside the map container, so their clicks would also
  // reach the map and toggle the grid cell under the dock. Stop that, and show
  // the dock's details instead.
  for (const ev of ["mousedown", "mouseup", "click", "dblclick", "contextmenu", "touchstart", "touchend"]) {
    dock.addEventListener(ev, (e) => e.stopPropagation());
  }
  dock.addEventListener("click", () => {
    new maplibregl.Popup({ offset: 14, maxWidth: "240px" })
      .setLngLat([site.dock.lon, site.dock.lat])
      .setHTML(`<b>${esc(site.dock.label)}</b><div>${site.dock.lat.toFixed(6)}, ${site.dock.lon.toFixed(6)}</div><div class="muted">Grid origin: cell (0, 0) starts here.</div>`)
      .addTo(map);
  });
  new maplibregl.Marker({ element: dock }).setLngLat([site.dock.lon, site.dock.lat]).addTo(map);

  for (const f of site.features.features) {
    if (f.properties?.kind !== "area_label") continue;
    const el = document.createElement("div");
    el.className = "area-marker";
    el.textContent = String(f.properties.area);
    el.title = `Area ${f.properties.area}: ${f.properties.name}`;
    new maplibregl.Marker({ element: el }).setLngLat((f.geometry as GeoJSON.Point).coordinates as [number, number]).addTo(map);
  }

  const drone = document.createElement("div");
  drone.className = "drone-marker";
  drone.innerHTML = `<svg viewBox="0 0 24 24" width="26" height="26"><path d="M12 2 L19 20 L12 16 L5 20 Z" fill="#f8fafc" stroke="#0f172a" stroke-width="1.5"/></svg>`;
  droneMarker = new maplibregl.Marker({ element: drone, rotationAlignment: "map" }).setLngLat([site.dock.lon, site.dock.lat]);
}

// ---------------------------------------------------------------- grid
function updateGrid() {
  const src = map.getSource("grid") as GeoJSONSource | undefined;
  if (!src) return;
  // Tilted, the grid runs to the horizon as noise; it's only for picking cells top-down.
  if (map.getZoom() < 17.3 || map.getPitch() > 15) {
    src.setData(emptyFC());
    return;
  }
  const b = map.getBounds();
  const [ci0, cj0, ci1, cj1] = site.cell_bounds;
  const [vi0, vj0] = frame.cellOf(b.getWest(), b.getSouth());
  const [vi1, vj1] = frame.cellOf(b.getEast(), b.getNorth());
  const i0 = Math.max(ci0, vi0), i1 = Math.min(ci1 + 1, vi1 + 1);
  const j0 = Math.max(cj0, vj0), j1 = Math.min(cj1 + 1, vj1 + 1);
  if (i0 > i1 || j0 > j1) return src.setData(emptyFC());
  const c = frame.cellM;
  const lines: GeoJSON.Position[][] = [];
  for (let i = i0; i <= i1; i++) lines.push([frame.toLonLat(i * c, j0 * c), frame.toLonLat(i * c, j1 * c)]);
  for (let j = j0; j <= j1; j++) lines.push([frame.toLonLat(i0 * c, j * c), frame.toLonLat(i1 * c, j * c)]);
  src.setData({ type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: lines } }] });
}

// ---------------------------------------------------------------- state rendering
function renderState(s: MissionState) {
  state = s;
  if (map?.getSource("cells")) {
    const cellFeatures: GeoJSON.Feature[] = [];
    const routeFeatures: GeoJSON.Feature[] = [];
    for (const g of s.groups) {
      const color = groupColor(g.id);
      cellFeatures.push({
        type: "Feature",
        properties: { group: g.id, color },
        geometry: { type: "MultiPolygon", coordinates: g.cells.map(([i, j]) => [frame.cellRing(i, j)]) },
      });
      if (g.path && g.path.length > 1) {
        routeFeatures.push({ type: "Feature", properties: { kind: "path", color }, geometry: { type: "LineString", coordinates: g.path } });
      }
    }
    if (s.route) routeFeatures.unshift({ type: "Feature", properties: { kind: "route" }, geometry: { type: "LineString", coordinates: s.route.path } });
    (s.route?.sweep?.cuts ?? []).forEach((c, k) =>
      routeFeatures.push({ type: "Feature", properties: { kind: "cut", leg: k + 1 }, geometry: { type: "Point", coordinates: c } }),
    );
    (map.getSource("cells") as GeoJSONSource).setData({ type: "FeatureCollection", features: cellFeatures });
    (map.getSource("route") as GeoJSONSource).setData({ type: "FeatureCollection", features: routeFeatures });
    flight3d?.setRoute(
      s.route?.path ?? null,
      s.groups.filter((g) => g.path).map((g) => ({ color: groupColor(g.id), path: g.path! })),
      s.assumptions.altitude_m,
    );
  }
  renderGroups(s);
}

function renderGroups(s: MissionState) {
  $("#totals").textContent = s.total_cells
    ? `${fmtInt(s.total_cells)} cells · ${fmtInt(s.total_area_m2)} m² · ${s.groups.length} group${s.groups.length === 1 ? "" : "s"}`
    : "";
  const box = $("#groups");
  if (!s.groups.length) {
    box.innerHTML = `<div class="empty">No cells selected. Click cells on the map, shift-drag a box, or ask the agent.</div>`;
  } else {
    box.innerHTML = s.groups.map(groupCard).join("");
    box.querySelectorAll<HTMLElement>("[data-focus]").forEach((el) =>
      el.addEventListener("click", () => {
        const g = s.groups.find((x) => x.id === Number(el.dataset.focus));
        if (g) focus(g.bounds);
      }),
    );
  }
  const r = s.route;
  $("#route").innerHTML = r
    ? `<b>Route preview:</b> ${fmtInt(r.total_m)} m total (${fmtInt(r.survey_m)} m of passes, ${fmtInt(r.transit_m)} m to and from the dock), about ${fmtTime(r.est_time_s)} at ${s.assumptions.speed_ms} m/s. Passes ${s.assumptions.pass_spacing_m} m apart (${s.assumptions.altitude_m} m altitude, ${Math.round(s.assumptions.sidelap * 100)}% sidelap). Estimates. ${sweepLegsText(r.sweep)}`
    : s.groups.length
      ? `Pass spacing ${s.assumptions.pass_spacing_m} m at ${s.assumptions.altitude_m} m altitude. Click Preview path to draw the passes.`
      : "";
  updateButtons();
}

function sweepLegsText(sw: SweepSplit | undefined): string {
  if (!sw) return "";
  if (sw.error) return `<span class="warn">${esc(sw.error)}</span>`;
  if (sw.fits_one_battery) return "Fits one battery: one flight.";
  const legs = sw.legs.map((l, k) => `leg ${k + 1}: ${fmtInt(l.route_m)} m, ~${l.minutes} min`).join("; ");
  return `<b>Too big for one battery</b> (${fmtInt(sw.est_mah)} of ${fmtInt(sw.usable_mah_per_battery ?? 0)} mAh usable): Fly sweeps it in ${sw.legs.length} legs with ${sw.charge_stops} charge stop${sw.charge_stops === 1 ? "" : "s"} on the dock (${legs}). Dark ringed dots on the map mark where one leg ends and the next starts.`;
}

function groupCard(g: Group): string {
  const p = g.preview;
  return `<div class="group" data-focus="${g.id}" title="Click to zoom to ${g.label}">
    <div class="group-head"><span class="swatch" style="background:${groupColor(g.id)}"></span><b>${g.label}</b>
      <span class="muted">${g.areas.length ? "area " + g.areas.join(", ") : "outside the survey areas"}</span></div>
    <div class="stats">
      <div><span>Cells</span>${fmtInt(g.cell_count)}</div>
      <div><span>Area</span>${fmtInt(g.area_m2)} m²</div>
      <div><span>Size</span>${g.size_m[0]} × ${g.size_m[1]} m</div>
      <div><span>From dock</span>≤ ${fmtInt(g.farthest_from_dock_m)} m</div>
      ${p ? `<div><span>Passes</span>${p.passes} · ${fmtInt(p.length_m)} m</div><div><span>Sweep time</span>${fmtTime(p.est_time_s)}</div>` : ""}
    </div>
  </div>`;
}

function focus(bounds: [number, number, number, number]) {
  if (viewMode === "chase") setView("3d");
  map.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], { padding: 70, duration: 1400, maxZoom: 19, pitch: map.getPitch(), bearing: map.getBearing() });
}

// ---------------------------------------------------------------- selection by hand
async function edit(op: string, cells: [number, number][] = [], box?: [number, number, number, number]) {
  try {
    renderState(await api.select(op, cells, box));
  } catch (e) {
    toast(String((e as Error).message));
  }
}

function inGrid([i, j]: [number, number]) {
  const [i0, j0, i1, j1] = site.cell_bounds;
  return i >= i0 && i <= i1 && j >= j0 && j <= j1;
}

function setupSelection() {
  let start: { cell: [number, number]; remove: boolean } | null = null;
  const boxSrc = () => map.getSource("box") as GeoJSONSource;

  map.on("mousedown", (e) => {
    const oe = e.originalEvent;
    if (!(oe.shiftKey || oe.altKey) || oe.button !== 0) return;
    e.preventDefault();
    map.dragPan.disable();
    start = { cell: frame.cellOf(e.lngLat.lng, e.lngLat.lat), remove: oe.altKey };
  });
  map.on("mousemove", (e) => {
    if (!start) return;
    const end = frame.cellOf(e.lngLat.lng, e.lngLat.lat);
    const c = frame.cellM;
    const [i0, i1] = [Math.min(start.cell[0], end[0]), Math.max(start.cell[0], end[0]) + 1];
    const [j0, j1] = [Math.min(start.cell[1], end[1]), Math.max(start.cell[1], end[1]) + 1];
    const a = frame.toLonLat(i0 * c, j0 * c), b = frame.toLonLat(i1 * c, j1 * c);
    boxSrc().setData({ type: "FeatureCollection", features: [{ type: "Feature", properties: { color: start.remove ? "#f87171" : "#22d3ee" }, geometry: { type: "Polygon", coordinates: [[a, [b[0], a[1]], b, [a[0], b[1]], a]] } }] });
  });
  const finish = (e: maplibregl.MapMouseEvent) => {
    if (!start) return;
    const end = frame.cellOf(e.lngLat.lng, e.lngLat.lat);
    const s = start;
    start = null;
    map.dragPan.enable();
    boxSrc().setData(emptyFC());
    edit(s.remove ? "remove" : "add", [], [s.cell[0], s.cell[1], end[0], end[1]]);
  };
  map.on("mouseup", finish);

  map.on("click", (e) => {
    const oe = e.originalEvent;
    if (oe.shiftKey || oe.altKey) return;
    if (clickDivot(e)) return;
    const cell = frame.cellOf(e.lngLat.lng, e.lngLat.lat);
    if (!inGrid(cell)) return toast("That spot is outside the front-nine grid.");
    edit("toggle", [cell]);
  });

  map.on("contextmenu", (e) => {
    const cell = frame.cellOf(e.lngLat.lng, e.lngLat.lat);
    if (!inGrid(cell)) return;
    showCellPopup(cell);
  });
}

const offset = (m: number, pos: string, neg: string) => `${Math.abs(m).toFixed(1)} m ${m >= 0 ? pos : neg}`;

function showCellPopup([i, j]: [number, number]) {
  const c = frame.cellM;
  const center = frame.toLonLat((i + 0.5) * c, (j + 0.5) * c);
  const group = state?.groups.find((g) => g.cells.some(([a, b]) => a === i && b === j));
  const el = document.createElement("div");
  el.className = "cell-popup";
  el.innerHTML = `<b>Cell (${i}, ${j})</b>
    <div class="muted">${offset((i + 0.5) * c, "E", "W")} · ${offset((j + 0.5) * c, "N", "S")} of the dock</div>
    <div>${center[1].toFixed(6)}, ${center[0].toFixed(6)}</div>
    <div>${group ? group.label : "Not selected"}</div>
    <div class="w3w">${site.w3w_configured ? `<button class="small">Get what3words</button>` : `<span class="muted">what3words not configured</span>`}</div>`;
  const popup = new maplibregl.Popup({ closeButton: true, maxWidth: "260px" }).setLngLat(center).setDOMContent(el).addTo(map);
  el.querySelector("button")?.addEventListener("click", async () => {
    const out = el.querySelector(".w3w")!;
    out.textContent = "Looking up…";
    try {
      const r = await api.w3w(i, j);
      out.innerHTML = r.words ? `<span class="w3w-words">///${esc(r.words)}</span> <span class="muted">(square at cell center${r.cached ? ", cached" : ""})</span>` : `<span class="err">${esc(r.error ?? "No result")}</span>`;
    } catch (e) {
      out.innerHTML = `<span class="err">${esc((e as Error).message)}</span>`;
    }
    popup.setDOMContent(el);
  });
}

// ---------------------------------------------------------------- chat
function addChat(role: "user" | "agent" | "error", html: string) {
  const log = $("#chat-log");
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  el.innerHTML = html;
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

// A Fly button the agent offered under its reply. It does exactly what Fly
// (sweep) or the Plan panel's confirm button does, only when the user presses
// it. Only the newest offer is live, so an old button can't fly a plan that
// has changed since. (The agent can also start an offered plan itself when the
// user types "go"; see start_flight in backend/app/agent.py.)
type FlyOffer = Extract<AgentReply["actions"][number], { type: "offer_fly" }>;
/** The live Fly offer in the chat, and the plan stage it is for (so skipping that stage can retire it). */
let flyOffer: { btn: HTMLButtonElement; what: FlyOffer["what"]; used: boolean; stage: string; msg: HTMLElement } | null = null;

function offerFly(msg: HTMLElement, o: FlyOffer) {
  if (flyOffer) retireFlyOffer();
  const btn = document.createElement("button");
  btn.className = "chat-fly";
  const sensor = o.sensor ? sensorName(o.sensor) : "";
  const lower = sensor === "GPR" ? sensor : sensor.toLowerCase();
  const legs = state?.route?.sweep?.legs.length ?? 1;
  btn.textContent = o.what === "sweep" ? `Fly sweep (RGB + thermal)${legs > 1 ? `, ${legs} legs` : ""}` : `Fly ${lower} on ${o.suspects ?? ""} suspects`.replace("  ", " ");
  btn.title = o.what === "sweep"
    ? `Fly the previewed sweep now (same as Fly in the Flight panel)${legs > 1 ? `: ${legs} legs, landing to charge between them` : ""}`
    : `Swap to the ${lower} on the dock if needed, then visit each suspect, with charge stops`;
  // A sweep offered while the re-sweep is the next stage is the re-sweep offer.
  const stageOf = (id: string) => queueState()?.stages.find((st) => st.id === id)?.status;
  const stage = o.what === "confirm" ? (o.sensor ?? "") : stageOf("resweep") === "next" ? "resweep" : "sweep";
  const offer = { btn, what: o.what, used: false, stage, msg };
  btn.addEventListener("click", async () => {
    if (o.what === "sweep") {
      const t = $<HTMLButtonElement>("#btn-fly");
      if (t.disabled) return toast("Can't fly the sweep right now: a flight is running or nothing is previewed.");
      t.click();
    } else {
      try {
        await api.queueRun(o.sensor);
      } catch (e) {
        return toast((e as Error).message);
      }
    }
    offer.used = true;
    btn.disabled = true;
    btn.textContent = o.what === "sweep" ? "Sweep started" : `${sensor} run started`;
  });
  const row = document.createElement("div");
  row.className = "chat-fly-row";
  row.appendChild(btn);
  if (o.full_path) {
    const fp = document.createElement("button");
    fp.className = "ghost";
    fp.disabled = true;
    fp.textContent = `Full path: ${fmtFullPath(o.full_path)}`;
    fp.title = "Covering the whole area with this sensor needs a low strip coverage path, which isn't built yet. (Splitting into one-battery legs is built for sweeps.)";
    row.appendChild(fp);
  }
  msg.appendChild(row);
  if (o.swap_from && o.sensor) {
    const note = document.createElement("div");
    note.className = "chat-fly-note";
    note.textContent = `Swaps ${sensorName(o.swap_from)} → ${sensor} on the dock first. Or type "go" and I'll start it.`;
    msg.appendChild(note);
  }
  flyOffer = offer;
  syncFlyOffer();
}

/** Skipping the stage an offer is for makes its message stale: say so on it. A confirm run
 * flown another way (the Plan panel) just greys its button. */
function checkStaleOffer() {
  const o = flyOffer;
  if (!o || o.used) return;
  const st = queueState()?.stages.find((x) => x.id === o.stage);
  if (st?.status === "done" && o.what === "confirm") {
    o.used = true;
    o.btn.disabled = true;
    o.btn.textContent = "Already done";
    flyOffer = null;
    return;
  }
  if (st?.status !== "skipped") return;
  o.used = true;
  o.btn.disabled = true;
  o.btn.textContent = "Stage skipped";
  o.msg.classList.add("stale");
  const note = document.createElement("div");
  note.className = "stale-note";
  note.textContent = `You skipped "${st.title}" in the Plan panel, so this offer no longer applies.`;
  o.msg.appendChild(note);
  flyOffer = null;
  const log = $("#chat-log");
  log.scrollTop = log.scrollHeight;
}

function retireFlyOffer() {
  if (!flyOffer) return;
  flyOffer.btn.disabled = true;
  if (!flyOffer.used) flyOffer.btn.title = "This plan was replaced by a newer one";
  flyOffer = null;
}

function syncFlyOffer() {
  if (!flyOffer || flyOffer.used) return;
  flyOffer.btn.disabled = flyOffer.what === "sweep" ? $<HTMLButtonElement>("#btn-fly").disabled : queueRunning() || flying;
}

function describeTool(t: AgentReply["tool_calls"][number]): string {
  const a = t.input as Record<string, unknown>;
  const args = Object.entries(a).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(",") : v}`).join(" ");
  return `<span class="tool ${t.ok ? "" : "bad"}" title="${esc(t.error ?? "")}">${esc(t.name)}${args ? " " + esc(args) : ""}</span>`;
}

function showReply(el: HTMLElement, r: AgentReply) {
  for (const a of r.actions) if (a.type === "focus") focus(a.bounds);
  renderState(r.state);
  const cost = r.usage.input_tokens + r.usage.output_tokens;
  el.innerHTML = `<span class="reply-text">${esc(r.reply)}</span>${r.tool_calls.length ? `<div class="tools">${r.tool_calls.map(describeTool).join("")}</div>` : ""}<div class="usage">${esc(r.model)} · ${r.usage.calls} call${r.usage.calls === 1 ? "" : "s"} · ${fmtInt(cost)} tokens</div>`;
  const offers = r.actions.filter((x): x is Extract<typeof x, { type: "offer_fly" }> => x.type === "offer_fly");
  if (offers.length) offerFly(el, offers[offers.length - 1]);
  if (r.actions.some((a) => a.type === "show_results")) window.dispatchEvent(new Event("open-results"));
  if (r.actions.some((a) => a.type === "flight_started") && flyOffer) {
    flyOffer.used = true;
    flyOffer.btn.disabled = true;
    flyOffer.btn.textContent = "Started from the chat";
  }
  const log = $("#chat-log");
  log.scrollTop = log.scrollHeight;
}

// When a sweep or confirm run ends, the agent reports it and offers the next
// step on its own. The backend reports each flight once (409 for other tabs).
const REPORTING: Record<FlightEvent, string> = {
  sweep_done: "Sweep finished. Summarizing…",
  confirm_done: "Confirm run ended. Summarizing…",
  thermal_window: "A good thermal window just opened…",
};
async function reportFlight(kind: FlightEvent) {
  if (!site.agent.configured) return;
  const pending = addChat("agent", `<span class="typing">${REPORTING[kind]}</span>`);
  try {
    showReply(pending, await api.agentEvent(kind));
  } catch (e) {
    if ((e as Error).message.includes("409") || /already reported|no finished|no re-sweep|done or skipped/i.test((e as Error).message)) pending.remove();
    else {
      pending.className = "msg error";
      pending.textContent = (e as Error).message;
    }
  }
}

async function sendChat(text: string) {
  text = text.trim();
  if (!text) return;
  addChat("user", esc(text));
  const input = $<HTMLInputElement>("#chat-input");
  input.value = "";
  const send = $<HTMLButtonElement>("#chat-send");
  send.disabled = true;
  const pending = addChat("agent", `<span class="typing">Thinking…</span>`);
  try {
    showReply(pending, await api.chat(text));
  } catch (e) {
    pending.className = "msg error";
    pending.textContent = (e as Error).message;
  } finally {
    send.disabled = false;
    input.focus();
  }
}

function setupChat() {
  document.addEventListener("task-buttons", syncFlyOffer);
  window.addEventListener("flight-ended", (e) => reportFlight((e as CustomEvent<FlightEvent>).detail));
  $("#chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChat($<HTMLInputElement>("#chat-input").value);
  });
  const sug = $("#suggestions");
  for (const s of SUGGESTIONS) {
    const b = document.createElement("button");
    b.className = "suggestion";
    b.textContent = s;
    b.addEventListener("click", () => sendChat(s));
    sug.appendChild(b);
  }
  const reset = document.createElement("button");
  reset.className = "suggestion ghost";
  reset.textContent = "New conversation";
  reset.addEventListener("click", async () => {
    await api.chatReset();
    retireFlyOffer();
    $("#chat-log").innerHTML = "";
    addChat("agent", "New conversation. The selection on the map is unchanged.");
  });
  sug.appendChild(reset);
  if (!site.agent.configured) {
    addChat("error", "The agent is off: add ANTHROPIC_API_KEY to backend/.env and restart the backend. Manual selection still works.");
  } else {
    addChat("agent", `Hi! Ask me to plan a sweep, for example “sweep the east field”. When a plan is ready I’ll put a Fly button here; the drone only takes off when you press it.`);
  }
}

// ---------------------------------------------------------------- drone
const trail: [number, number][] = [];

function renderTelemetry(t: Telemetry) {
  const wasFlying = flying;
  flying = !["DOCKED"].includes(t.mode);
  const battColor = t.battery_pct > 50 ? "#4ade80" : t.battery_pct > 25 ? "#facc15" : "#f87171";
  $("#drone").innerHTML = `
    <div class="drone-status"><span class="mode mode-${t.mode.toLowerCase()}">${t.mode}</span> ${esc(t.message)}</div>
    <div class="battery"><div style="width:${Math.max(0, t.battery_pct)}%;background:${battColor}"></div><span>${t.battery_pct.toFixed(0)}% · ${t.voltage_v.toFixed(1)} V</span></div>
    ${t.route_m ? `<div class="progress" title="Mission progress"><div style="width:${Math.min(100, t.progress_pct)}%"></div><span>${t.progress_pct}%</span></div>` : ""}
    <div class="stats">
      <div><span>Altitude</span>${t.alt_m.toFixed(1)} m</div>
      <div><span>Speed</span>${t.groundspeed_ms.toFixed(1)} m/s</div>
      <div><span>Heading</span>${t.heading_deg}°</div>
      <div><span>GPS</span>${t.gps_fix} · ${t.satellites} sats</div>
      <div><span>Flown</span>${fmtInt(t.distance_flown_m)} / ${fmtInt(t.route_m)} m</div>
      ${t.waypoints_total ? `<div><span>Waypoints</span>${t.waypoints_reached} / ${t.waypoints_total} reached</div>` : ""}
      ${flying && t.nav?.wp_dist_m ? `<div><span>Next WP</span>${fmtInt(t.nav.wp_dist_m)} m${t.nav.xtrack_m ? ` · ${Math.abs(t.nav.xtrack_m).toFixed(1)} m off line` : ""}</div>` : ""}
      <div><span>Flight time</span>${fmtTime(t.elapsed_s)}${t.speedup !== 1 ? ` <em class="muted">(${t.speedup}× sim)</em>` : ""}</div>
    </div>`;
  const chip = $("#drone-chip");
  chip.textContent = t.source === "sitl" ? "ArduPilot SITL" : "Simulated";
  chip.title = t.source === "sitl" ? "Flown by ArduPilot SITL over MAVLink" : "Built-in simulated drone";
  updatePanels(t);
  if (!map || !droneMarker) return;
  flight3d?.update(t);
  if (flying) {
    if (!wasFlying) trail.length = 0;
    droneMarker.setLngLat([t.lon, t.lat]).setRotation(t.heading_deg);
    // In 3D the model is the drone; the flat arrow would sit on the ground under it.
    if (viewMode === "2d") droneMarker.addTo(map);
    else droneMarker.remove();
    trail.push([t.lon, t.lat]);
    (map.getSource("trail") as GeoJSONSource | undefined)?.setData({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: trail } });
  } else {
    droneMarker.remove();
  }
  if (wasFlying !== flying) updateButtons();
}

function connectTelemetry() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/telemetry`);
  ws.onmessage = (m) => renderTelemetry(JSON.parse(m.data));
  ws.onclose = () => setTimeout(connectTelemetry, 1500);
}

function updateButtons() {
  const hasGroups = !!state?.groups.length;
  $<HTMLButtonElement>("#btn-preview").disabled = !hasGroups;
  $<HTMLButtonElement>("#btn-clear").disabled = !hasGroups;
  $<HTMLButtonElement>("#btn-fly").disabled = flying || !state?.route || queueRunning();
  $<HTMLButtonElement>("#btn-abort").disabled = !flying && !surveyWaiting();
  refreshTaskButtons();
  syncFlyOffer();
}

function setupButtons() {
  $("#btn-preview").addEventListener("click", async () => {
    try {
      renderState(await api.preview());
    } catch (e) {
      toast((e as Error).message);
    }
  });
  $("#btn-clear").addEventListener("click", () => edit("clear"));
  $("#btn-fly").addEventListener("click", async () => {
    try {
      await api.fly();
      if (state?.route && viewMode !== "chase") focus(boundsOf(state.route.path));
    } catch (e) {
      toast((e as Error).message);
    }
  });
  $("#btn-abort").addEventListener("click", () => api.abort().catch((e) => toast(e.message)));
  document.querySelectorAll<HTMLButtonElement>("#basemap-toggle button").forEach((b) =>
    b.addEventListener("click", () => {
      basemap = b.dataset.basemap === "satellite" ? "satellite" : "map";
      const sat = basemap === "satellite";
      map.setLayoutProperty("satellite", "visibility", sat ? "visible" : "none");
      map.setLayoutProperty("osm", "visibility", sat ? "none" : "visible");
      document.querySelectorAll("#basemap-toggle button").forEach((x) => x.classList.toggle("active", x === b));
      // In 3D the basemap picks the 3D world too: Google photorealistic under Satellite, OSM under Map.
      if (viewMode !== "2d") setup3dWorld(true);
      updateLegend();
    }),
  );
}

// ---------------------------------------------------------------- compass
/** A compass rose on the map: the needle points to north as the map turns, and the dial leans with the tilt. */
function setupCompass() {
  const rose = document.querySelector<SVGGElement>("#compass .c-rose")!;
  const svg = document.querySelector<SVGSVGElement>("#compass svg")!;
  const deg = $("#compass-deg");
  const draw = () => {
    const b = map.getBearing();
    rose.setAttribute("transform", `rotate(${-b})`);
    svg.style.transform = `perspective(160px) rotateX(${map.getPitch() * 0.6}deg)`;
    const heading = ((Math.round(b) % 360) + 360) % 360;
    deg.textContent = `${heading}°`;
  };
  map.on("rotate", draw);
  map.on("pitch", draw);
  draw();
  $("#compass").addEventListener("click", () => {
    if (viewMode === "chase") setView("3d");
    map.easeTo({ bearing: 0, duration: 600 });
  });
}

// ---------------------------------------------------------------- 2D / 3D / chase views
let chaseBearing = 0;
let chaseQueued = false;
let chaseLast = 0;

function setView(mode: ViewMode) {
  viewMode = mode;
  document.querySelectorAll<HTMLButtonElement>("#view-toggle button").forEach((x) => x.classList.toggle("active", x.dataset.view === mode));
  flight3d.follow = mode === "chase";
  // MapLibre draws HTML markers at the camera center's height, which the chase
  // camera lifts to the drone's altitude; hide them there (the 3D dock stays).
  $("#map").classList.toggle("chase", mode === "chase");
  if (mode === "2d") {
    map.easeTo({ pitch: 0, bearing: 0, elevation: 0, duration: 900 });
    if (flying) droneMarker.addTo(map);
  } else {
    droneMarker.remove();
    if (mode === "3d") {
      const b = state?.route ? boundsOf(state.route.path) : null;
      const bearing = map.getBearing() || -20;
      map.setCenterElevation(0);
      if (b) map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: 90, pitch: 60, bearing, maxZoom: 19, duration: 1200 });
      else map.easeTo({ pitch: 60, bearing, duration: 900 });
    }
    else {
      chaseBearing = map.getBearing();
      chaseLast = performance.now();
      map.easeTo({ pitch: 68, zoom: Math.max(map.getZoom(), 19.2), duration: 900 });
    }
  }
  $("#legend-3d").hidden = mode === "2d";
  flight3d.markersOn = mode !== "2d";
  setup3dWorld(mode !== "2d");
  map.triggerRepaint();
}

// ---------------------------------------------------------------- 3D buildings
// The basemap toggle picks the 3D world. Map: OSM raster with OSM building
// boxes. Satellite: Google photorealistic 3D tiles (with a key); the boxes show
// while they load and stay if Google fails. Nothing 3D is fetched until the
// first switch to 3D or Chase, and Google is never contacted under Map.
const GROUND_OVERLAYS = ["area-fill", "area-line", "parking-line", "building-line",
  "cells-fill", "cells-outline", "route-transit", "path-casing", "path", "sweep-cuts", "trail", "legs-planned", "legs-flown", "placed", "divots"];
let buildingsRequested = false;
let basemap: "satellite" | "map" = "satellite";
/** Google photorealistic 3D is wanted: a 3D view with the Satellite basemap. */
const wantPhotoreal = () => viewMode !== "2d" && basemap === "satellite";
let photorealNote = "";
let attributionTimer = 0;

function setup3dWorld(on: boolean) {
  if (on && !buildingsRequested) {
    buildingsRequested = true;
    api.buildings().then((fc) => {
      map.addSource("buildings", { type: "geojson", data: fc });
      map.addLayer({
        id: "buildings", type: "fill-extrusion", source: "buildings",
        layout: { visibility: viewMode === "2d" ? "none" : "visible" },
        paint: {
          "fill-extrusion-color": "#cbd5e1",
          "fill-extrusion-height": ["get", "height"],
          "fill-extrusion-base": ["get", "min_height"],
          "fill-extrusion-opacity": flight3d.photoreal?.status === "ready" ? 0 : 0.85,
          "fill-extrusion-opacity-transition": { duration: 1200, delay: 0 },
        },
      }, "flight-3d");
      if (fc.error) toast(fc.error);
    }).catch((e) => toast(`Buildings: ${(e as Error).message}`));
  }
  if (on && basemap === "satellite" && site.google_3d_key && !flight3d.photoreal) {
    const pr = flight3d.enablePhotoreal(site.google_3d_key, site.dock.ellipsoid_m);
    pr.onStatus = (s) => {
      photorealNote = s === "failed" ? pr.error : "";
      if (s === "failed") toast(pr.error);
      applyWorldLayers();
      updateLegend();
    };
  }
  flight3d.photorealOn = on && basemap === "satellite";
  applyWorldLayers();
}

/** Which of boxes, photoreal and the flat 2D overlays show, for the current view and photoreal state. */
function applyWorldLayers() {
  const threeD = viewMode !== "2d";
  const real = wantPhotoreal() && flight3d.photoreal?.status === "ready";
  if (map.getLayer("buildings")) {
    map.setLayoutProperty("buildings", "visibility", threeD ? "visible" : "none");
    map.setPaintProperty("buildings", "fill-extrusion-opacity", real ? 0 : 0.85);
  }
  // Flat overlays would be painted across the mesh's trees and roofs; the 3D
  // route and track carry the plan there.
  for (const id of GROUND_OVERLAYS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", real ? "none" : "visible");
  // In 3D the scene draws suspects as pins and hidden targets as rings, so the
  // flat circles would show twice. Keep them on the map, but invisible, so
  // clicking a suspect still opens its popup.
  for (const id of ["placed", "divots"]) {
    if (!map.getLayer(id)) continue;
    map.setPaintProperty(id, "circle-opacity", threeD ? 0 : 1);
    map.setPaintProperty(id, "circle-stroke-opacity", threeD ? 0 : id === "placed" ? 0.9 : 1);
  }
  $("#map").classList.toggle("photoreal", real);
  const attr = $("#google-attribution");
  attr.hidden = !real;
  clearInterval(attributionTimer);
  if (real) {
    const tick = () => (attr.querySelector("span")!.textContent = flight3d.photoreal!.attribution());
    tick();
    attributionTimer = window.setInterval(tick, 1000);
  }
  map.triggerRepaint();
}

function updateLegend() {
  if (viewMode === "2d" || !flight3d) return;
  const alt = state?.assumptions.altitude_m ?? 15;
  const x = flight3d.enlarge;
  const st = wantPhotoreal() ? flight3d.photoreal?.status : undefined;
  const real = st === "ready";
  const world = basemap === "map"
    ? "Map: OpenStreetMap with OSM building footprints (heights estimated). Satellite switches to Google photorealistic 3D."
    : real ? "Satellite: Google photorealistic 3D, ground set to the dock's height"
    : st === "loading" ? "Loading Google photorealistic 3D… (OSM building boxes meanwhile)"
    : !site.google_3d_key ? "Satellite imagery with OSM building boxes (no Google key set for photorealistic 3D)"
    : "Satellite imagery with OSM building boxes";
  // Keep the note to the keys; the rest is on hover. Only a loading or failed 3D world earns a second line.
  const status = st === "loading" ? "Loading 3D…" : photorealNote && basemap === "satellite" ? photorealNote : "";
  const el = $("#legend-3d");
  el.innerHTML = `<span class="key white"></span>flown · <span class="key cyan"></span>planned (${alt} m)${status ? `<br><span class="${st === "loading" ? "muted" : "err"}">${esc(status)}</span>` : ""}`;
  el.title = `${world}. Altitudes to scale${real ? "" : ", ground flat at the dock"}. Drone and dock drawn ${x > 1.5 ? `${Math.round(x)}x real size so they stay visible` : "at real size"}. Right-drag or Ctrl+drag to tilt and turn.`;
}

/** Chase camera: keep the drone centered, swing slowly to look along its heading. */
function chaseCamera(lon: number, lat: number, alt: number, headingDeg: number) {
  if (chaseQueued || map.isEasing()) return;
  chaseQueued = true;
  requestAnimationFrame(() => {
    chaseQueued = false;
    if (viewMode !== "chase") return;
    // Turn toward the heading with a ~1.5 s lag so 180 degree turns at the end of a pass swing smoothly.
    const now = performance.now();
    const dt = Math.min(0.2, (now - chaseLast) / 1000);
    chaseLast = now;
    const d = ((headingDeg - chaseBearing + 540) % 360) - 180;
    chaseBearing += d * (1 - Math.exp(-dt / 1.5));
    map.jumpTo({ center: [lon, lat], elevation: alt, bearing: chaseBearing });
  });
}

function setupViews() {
  document.querySelectorAll<HTMLButtonElement>("#view-toggle button").forEach((b) =>
    b.addEventListener("click", () => {
      setView(b.dataset.view as ViewMode);
      setTimeout(updateLegend, 1300);
    }),
  );
  map.on("zoomend", updateLegend);
  map.on("pitchend", updateLegend);
  // Dragging the map by hand ends the chase and leaves you in free 3D.
  map.on("dragstart", (e) => {
    if (viewMode === "chase" && (e as { originalEvent?: Event }).originalEvent) setView("3d");
  });
}

function boundsOf(pts: [number, number][]): [number, number, number, number] {
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

function toast(msg: string) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

// ---------------------------------------------------------------- boot
async function boot() {
  try {
    site = await api.site();
  } catch (e) {
    $("#site-name").textContent = `Backend not reachable: ${(e as Error).message}`;
    return;
  }
  frame = new LocalFrame(site.frame.lat0, site.frame.lon0, site.frame.cell_m);
  $("#site-name").textContent = `${site.name} · dock on the south edge`;
  $("#model-chip").textContent = site.agent.model;
  new Dashboard($("#dock"));
  setupPanels();
  buildMap();
  setupSelection();
  setupChat();
  setupButtons();
  window.addEventListener("queue-state", () => updateButtons());
  setupTasks(focus, toast);
  setupResults(focus);
  window.addEventListener("queue-state", checkStaleOffer);
  setupViews();
  renderState(await api.state());
  connectTelemetry();
}

boot();
