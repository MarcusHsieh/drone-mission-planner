// The results view: the probability map handed off as a table, with the areas
// that showed nothing and a GeoJSON download. Opened from the Plan panel's
// Hand off button, from the agent (hand_off_map), or with "open-results".
import { api, SurveyReport } from "./api";
import { P_COLOR, sensorName } from "./tasks";

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
let focusFn: (b: [number, number, number, number]) => void = () => {};

export function setupResults(focus: (b: [number, number, number, number]) => void): void {
  focusFn = focus;
  window.addEventListener("open-results", (e) => openResults((e as CustomEvent<SurveyReport | undefined>).detail));
}

/** Show the report (fetched if not given) over the app. */
export async function openResults(rep?: SurveyReport): Promise<void> {
  rep = rep ?? (await api.report());
  document.querySelector("#results")?.remove();
  const box = document.createElement("div");
  box.id = "results";
  box.innerHTML = render(rep);
  document.body.appendChild(box);
  box.querySelector("[data-close]")!.addEventListener("click", () => box.remove());
  box.addEventListener("click", (e) => e.target === box && box.remove());
  box.querySelector("[data-geojson]")!.addEventListener("click", () => download());
  box.querySelectorAll<HTMLTableRowElement>("tr[data-lon]").forEach((tr) =>
    tr.addEventListener("click", () => {
      const lon = Number(tr.dataset.lon), lat = Number(tr.dataset.lat);
      const d = 0.0002;
      focusFn([lon - d, lat - d, lon + d, lat + d]);
    }),
  );
  if (rep.suspects.length) {
    const lons = rep.suspects.map((r) => r.lon), lats = rep.suspects.map((r) => r.lat);
    const d = 0.0003;
    focusFn([Math.min(...lons) - d, Math.min(...lats) - d, Math.max(...lons) + d, Math.max(...lats) + d]);
  }
}

function render(r: SurveyReport): string {
  const b = r.bands;
  const notDone = r.stages.filter((s) => s.status !== "done");
  const rows = r.suspects
    .map(
      (s) => `<tr data-lon="${s.lon}" data-lat="${s.lat}" title="Click to zoom to ${esc(s.id)}">
        <td><span class="dot" style="background:${P_COLOR[s.band]}"></span>${esc(s.id)}</td>
        <td>${s.area ?? "–"}</td>
        <td><b>${Math.round(s.p_mine * 100)}%</b> <span class="muted">${s.band}</span></td>
        <td>${s.readings.length ? s.readings.map((x) => `${esc(sensorName(x.sensor))} ${x.positive ? "+" : "−"}`).join(", ") : '<span class="muted">sweep only</span>'}</td>
        <td class="mono">${s.lat.toFixed(6)}, ${s.lon.toFixed(6)}</td>
      </tr>`,
    )
    .join("");
  return `<div class="results-card" role="dialog" aria-label="Survey results">
    <div class="results-head">
      <div><b>Survey results</b> <span class="muted">${esc(r.site)} · ${r.handoff ? `handed off at ${r.handoff.time}` : `as of ${r.time}`}</span></div>
      <button class="small ghost" data-close>Close</button>
    </div>
    <div class="results-bands">
      <span style="color:${P_COLOR.likely}">● ${b.likely} likely</span>
      <span style="color:${P_COLOR.unclear}">● ${b.unclear} unclear</span>
      <span style="color:${P_COLOR.unlikely}">● ${b.unlikely} unlikely</span>
      <span class="muted">${r.suspects.length} suspects from ${r.sweeps} sweep${r.sweeps === 1 ? "" : "s"}</span>
    </div>
    ${notDone.length ? `<div class="results-warn">Not done: ${notDone.map((s) => `${esc(s.title)} (${s.status})`).join("; ")}.</div>` : ""}
    <div class="muted small">Areas swept: ${r.areas_swept.join(", ") || "–"}. ${r.areas_nothing_found.length ? `Surveyed, nothing found: area ${r.areas_nothing_found.join(", ")}.` : ""}</div>
    <div class="results-table"><table>
      <thead><tr><th>Suspect</th><th>Area</th><th>Probability</th><th>Readings</th><th>Position</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="5" class="muted">No suspects.</td></tr>`}</tbody>
    </table></div>
    <div class="results-foot">
      <span class="chip warn">simulated</span> <span class="muted small">${esc(r.caveat)}</span>
      <button class="small" data-geojson>Download GeoJSON</button>
    </div>
  </div>`;
}

async function download() {
  const r = await fetch("/api/report?format=geojson");
  const blob = new Blob([JSON.stringify(await r.json(), null, 2)], { type: "application/geo+json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "probability-map.geojson";
  a.click();
  URL.revokeObjectURL(a.href);
}
