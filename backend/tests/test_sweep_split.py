from shapely.geometry import LineString

from app.energy import EnergyModel
from app.state import MissionState
from app.survey_site import Site
from app.sweep_split import plan_summary, split_sweep


def _route(areas):
    site = Site()
    st = MissionState(site)
    st.edit("add", set().union(*[site.area_cells(a) for a in areas]))
    st.preview()
    return st.route()


def test_big_sweep_splits_into_legs_that_cover_the_whole_path():
    model = EnergyModel.from_env()
    r = _route([1, 2])
    legs = split_sweep(r["waypoints"], model)
    assert len(legs) >= 2 and all(leg.mah <= model.usable_mah + 1e-6 for leg in legs)
    assert all(leg.waypoints[0] == leg.waypoints[-1] == (0.0, 0.0) for leg in legs)
    # Each leg starts where the last one stopped, so the coverage path is flown exactly once.
    for a, b in zip(legs, legs[1:]):
        assert a.waypoints[-2] == b.waypoints[1]
    flown = sum(LineString(leg.waypoints[1:-1]).length for leg in legs if len(leg.waypoints) > 3)
    assert abs(flown - LineString(r["waypoints"][1:-1]).length) < 0.01
    s = plan_summary(r["waypoints"], model)
    assert s["fits_one_battery"] is False and s["charge_stops"] == len(legs) - 1 and len(s["cuts"]) == len(legs) - 1


def test_small_sweep_is_one_leg():
    model = EnergyModel.from_env()
    r = _route([2])
    legs = split_sweep(r["waypoints"], model)
    assert len(legs) == 1 and legs[0].waypoints == r["waypoints"]
    assert plan_summary(r["waypoints"], model)["charge_stops"] == 0


def test_tiny_battery_splits_more_and_unreachable_points_are_refused():
    import dataclasses

    model = EnergyModel.from_env()
    r = _route([1, 2])
    n = len(split_sweep(r["waypoints"], model))
    small = dataclasses.replace(model, pack_mah=model.pack_mah / 2)
    assert len(split_sweep(r["waypoints"], small)) > n
    tiny = dataclasses.replace(model, pack_mah=50)
    assert "error" in plan_summary(r["waypoints"], tiny)
