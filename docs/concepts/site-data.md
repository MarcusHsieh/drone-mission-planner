# Site data

## In this project

The test site is an open field at UC Riverside, near 33.978814,
-117.319722. It is two adjoining sports pitches, which are the planner's two
**survey areas**:

| Area | Name | OSM way | Size | Area |
| --- | --- | --- | --- | --- |
| 1 | West field | [192774533](https://www.openstreetmap.org/way/192774533) (pitch, multi) | about 114 x 100 m | about 11,300 m² |
| 2 | East field | [769213708](https://www.openstreetmap.org/way/769213708) (pitch, soccer) | about 60 x 100 m | about 6,000 m² |

The **dock** is on the south edge of the field where the two pitches meet,
at 33.978270, -117.319120, about 2 m outside both areas. The ground there is
about 345 m above sea level (USGS 3DEP 1 m elevation), which is also SITL's
home altitude.

| What | Where |
| --- | --- |
| Snapshot | [`backend/app/data/osm_field.json`](../../backend/app/data/osm_field.json) |
| Loading, areas, dock, grid extent | [`backend/app/survey_site.py`](../../backend/app/survey_site.py) (`Site`, `AREAS`, `DOCK_LAT`, `DOCK_LON`, `DOCK_ALT_M`) |
| SITL home | [`sitl/compose.yaml`](../../sitl/compose.yaml) (`HOME_LOC`), and the default in `sitl/run-sitl.sh` |
| API | `GET /api/site`: name, dock, frame, grid extent, area summary and the GeoJSON the map draws |

The snapshot also keeps the buildings and parking lots around the field.
They are drawn on the map for context (amber outlines and dashed lines) and
are not survey areas. The grid covers the two areas plus 60 m around them,
so a person can still select any cell nearby by hand.

The agent and the tools name areas by number: "survey area 2", or by name in
chat ("the west field"); `select_area`, `focus_map` and `plan_scan` take a
list of area numbers.

By the placeholder energy model, the whole field (both areas, about
2.6 km of route) does not fit on one battery, while each area on its own
does. That is the case the planned area partitioning is for (see
[D13](../decisions.md#d13-pivot-to-an-autonomous-survey-platform-with-mine-survey-as-the-demo)).

## Background

OpenStreetMap stores a sports pitch as a closed way tagged
`leisure=pitch`. The snapshot was read from the OSM API's `map` call for a
small box around the field on 2026-12-01, and trimmed to pitches,
buildings and parking lots near the field. Each ring is stored delta
encoded in micro-degrees (about 0.1 m), which keeps the file small and
diffable.

The planner works in a local frame in meters east and north of the dock
(see [Coordinate frame and grid](coordinate-frame-and-grid.md)). Every
outline is converted into that frame when the site loads.

## Our choices and limits

- **A snapshot, not live queries** (as in [D2](../decisions.md)): tests and
  demos are repeatable and work offline. If the field changes, refresh the
  snapshot and check the outlines against the satellite layer.
- **The pitches are the areas.** We did not hand-trace the grass. The OSM
  outlines include the pitch markings' extent, not the exact mowing edge, so
  a few metres of grass outside them are not in any area unless selected by
  hand.
- **The dock position is a choice, not a survey.** It is one constant
  (`DOCK_LAT`, `DOCK_LON`) plus SITL's `HOME_LOC`. Move both together; the
  grid moves with the dock, so selections and cached what3words addresses
  are per site (`SLUG`).
- **No obstacles in planning.** Buildings are drawn but the planner doesn't
  avoid them. The pitches are clear, and survey altitude is above the
  nearby rooftops, but a route that strays outside the areas is not checked.
- **Flat ground assumed.** Mission altitudes are relative to the dock, which
  is fine on a sports field and wrong on a slope.
- **Earlier site.** Until 2026-12-01 the test site was the front nine of a
  golf course, with holes, fairways and greens. Some screenshots in the
  concept pages are from that site.
