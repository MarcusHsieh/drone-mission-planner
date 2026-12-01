"""Snapshot the OSM buildings around the survey site into the repo.

    uv run python -m tools.fetch_buildings

Writes app/data/osm_buildings_<site>.json (commit it). The backend uses that
file first, so the 3D view's building boxes then work offline and don't
depend on the Overpass API.
"""

from __future__ import annotations

import json

from app.buildings import SNAPSHOT_DIR, bbox, fetch
from app.survey_site import Site


def main() -> None:
    site = Site()
    data = fetch(site)
    path = SNAPSHOT_DIR / f"osm_buildings_{site.slug}.json"
    path.write_text(json.dumps(data, separators=(",", ":")))
    print(f"{len(data['features'])} buildings in {bbox(site)} -> {path}")


if __name__ == "__main__":
    main()
