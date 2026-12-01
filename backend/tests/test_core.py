import math

import pytest
from shapely.geometry import Point

from app.geo import LocalFrame, cell_of
from app.planner import components, preview_path, regroup
from app.state import MissionState
from app.survey_site import DOCK_LAT, DOCK_LON, Site


@pytest.fixture(scope="module")
def site():
    return Site()


def test_frame_roundtrip():
    f = LocalFrame(DOCK_LAT, DOCK_LON)
    lon, lat = f.to_lonlat(300.0, -450.0)
    x, y = f.to_xy(lon, lat)
    assert math.isclose(x, 300.0, abs_tol=1e-6) and math.isclose(y, -450.0, abs_tol=1e-6)
    assert cell_of(0.1, 0.1) == (0, 0)
    assert cell_of(-0.1, 2.9) == (-1, 0)


def test_site_loaded(site):
    assert sorted(site.areas) == [1, 2]
    # The two pitches: about 114 x 100 m and 60 x 100 m.
    assert 10500 < site.areas[1].geom.area < 12000
    assert 5500 < site.areas[2].geom.area < 6500
    # The dock is on the field's south edge, just outside both areas.
    for a in site.areas.values():
        assert 0 < a.geom.distance(Point(0, 0)) < 6
    # Everything selectable is on the grid.
    assert all(site.in_bounds(c) for a in site.areas for c in site.area_cells(a))
    assert site.area_at(*site.areas[2].geom.representative_point().coords[0]) == 2
    assert site.area_at(0, -30) is None


def test_four_connectivity():
    cells = {(0, 0), (1, 0), (2, 2), (3, 3)}  # diagonal touch stays separate
    sizes = sorted(len(c) for c in components(cells))
    assert sizes == [1, 1, 2]


def test_group_ids_stable():
    a = {(i, 0) for i in range(5)}
    b = {(i, 10) for i in range(5)}
    g1 = regroup(a | b, {})
    gid_b = next(k for k, v in g1.items() if (0, 10) in v)
    # Editing group A (shrinking it) must not renumber group B.
    g2 = regroup((a - {(4, 0)}) | b, g1)
    assert next(k for k, v in g2.items() if (0, 10) in v) == gid_b
    # A new disconnected piece gets the next free number.
    g3 = regroup(a | b | {(50, 50)}, g2)
    assert set(g3) == {1, 2, 3}


def test_area_selection_and_preview(site):
    s = MissionState(site)
    s.edit("add", site.area_cells(1) | site.area_cells(2))
    assert len(s.groups) == 2  # the pitches are about 4 m apart, more than a cell
    s.preview()
    snap = s.snapshot()
    assert snap["route"]["total_m"] > snap["route"]["survey_m"] > 0
    assert sorted(g["areas"] for g in snap["groups"]) == [[1], [2]]
    for g in snap["groups"]:
        assert g["preview"]["passes"] >= 2
    # Editing a group drops its stale preview.
    any_cell = next(iter(s.groups[1]))
    s.edit("remove", {any_cell})
    assert 1 not in s.previews or s.previews[1]._cells == s.groups[1]


def test_preview_covers_rectangle():
    cells = {(i, j) for i in range(30) for j in range(10)}  # 90 m x 30 m
    p = preview_path(cells, spacing_m=7.5)
    assert p.passes == 4  # 30 m / 7.5 m
    assert p.heading_deg in (90, 270) or round(p.heading_deg) == 90
    assert 300 < p.length_m < 400


def _area_paths():
    from app.planner import cells_polygon

    site = Site()
    for area in site.areas:
        for comp in components(site.area_cells(area)):
            yield area, comp, preview_path(comp), cells_polygon(comp)


def test_paths_cover_every_area_cell():
    import numpy as np
    import shapely
    from shapely.geometry import LineString

    from app.geo import CELL_M
    from app.planner import pass_spacing_m

    limit = pass_spacing_m() / 2 + CELL_M  # well inside the camera's half footprint (12.6 m)
    for area, comp, p, _ in _area_paths():
        centers = shapely.points(np.array([((i + 0.5) * CELL_M, (j + 0.5) * CELL_M) for i, j in comp]))
        d = shapely.distance(LineString(p.waypoints), centers)
        assert d.max() <= limit, (area, float(d.max()))


def test_paths_stay_over_the_area():
    from shapely.geometry import LineString

    for area, comp, p, poly in _area_paths():
        line = LineString(p.waypoints)
        outside = line.difference(poly.buffer(1.5)).length
        assert outside <= max(0.12 * line.length, 20), (area, outside, line.length)


def test_l_shape_is_split_not_bridged():
    # An L: a 60 x 15 m bar plus a 15 x 60 m leg. A sweep along either arm
    # would cross the empty corner on every pass; the planner must avoid that
    # (by splitting, or by picking a diagonal sweep that keeps rows whole).
    from shapely.geometry import LineString

    from app.planner import cells_polygon

    cells = {(i, j) for i in range(20) for j in range(5)} | {(i, j) for i in range(5) for j in range(5, 20)}
    p = preview_path(cells, spacing_m=7.5)
    poly = cells_polygon(cells)
    assert LineString(p.waypoints).difference(poly.buffer(1.5)).length < 10


def test_plan_tour_orders_and_flips():
    from app.planner import plan_tour

    a = [(10.0, 0.0), (20.0, 0.0)]
    b = [(30.0, 0.0), (40.0, 0.0)]
    c = [(60.0, 0.0), (50.0, 0.0)]  # best flown reversed
    order, picks, cost = plan_tour([[c, c[::-1]], [a, a[::-1]], [b, b[::-1]]], home=(0.0, 0.0))
    assert order in ([1, 2, 0], [0, 2, 1])
    assert abs(cost - 120.0) < 1e-6  # out and back along the line, no detours
