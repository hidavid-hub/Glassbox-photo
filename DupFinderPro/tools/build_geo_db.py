"""Developer helper to build DupFinder Pro's offline GeoNames city database.

Downloads official GeoNames `cities15000.zip` and `countryInfo.txt` (CC-BY-4.0)
from `https://download.geonames.org/export/dump/` and emits a compact gzipped
JSON file at `DupFinderPro/data/cities_offline.json.gz`:

    {
      "license": "GeoNames (CC-BY-4.0)",
      "source": "cities15000",
      "countries": {"CH": "Switzerland", ...},
      "cities": [[lat, lon, "Bern", "CH"], ...]
    }
"""

from __future__ import annotations

import gzip
import io
import json
import os
import urllib.request
import zipfile

CITIES_URL = "https://download.geonames.org/export/dump/cities15000.zip"
COUNTRY_URL = "https://download.geonames.org/export/dump/countryInfo.txt"

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUTPUT = os.path.join(BASE_DIR, "data", "cities_offline.json.gz")


def _fetch_https(url: str, timeout: int = 30) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("Only https:// URLs are permitted.")
    req = urllib.request.Request(url, headers={"User-Agent": "DupFinderPro-GeoBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
        return resp.read()


def build_offline_geo_db(output_path: str = DEFAULT_OUTPUT) -> dict[str, int]:
    country_raw = _fetch_https(COUNTRY_URL).decode("utf-8", errors="replace")
    countries: dict[str, str] = {}
    for line in country_raw.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 5:
            cc = parts[0].strip().upper()
            cname = parts[4].strip()
            if cc and cname:
                countries[cc] = cname

    cities_zip_bytes = _fetch_https(CITIES_URL)
    cities: list[list[object]] = []
    with zipfile.ZipFile(io.BytesIO(cities_zip_bytes)) as zf:
        txt_name = next((n for n in zf.namelist() if n.endswith(".txt")), None)
        if not txt_name:
            raise RuntimeError("cities15000.zip did not contain a .txt file.")
        with zf.open(txt_name) as fh:
            for raw_line in fh:
                parts = raw_line.decode("utf-8", errors="replace").rstrip("\r\n").split("\t")
                if len(parts) < 9:
                    continue
                name = (parts[1] or parts[2]).strip()
                cc = parts[8].strip().upper()
                if not name or not cc:
                    continue
                try:
                    lat = round(float(parts[4]), 4)
                    lon = round(float(parts[5]), 4)
                except ValueError:
                    continue
                cities.append([lat, lon, name, cc])

    payload = {
        "license": "GeoNames (CC-BY-4.0)",
        "source": "cities15000",
        "countries": countries,
        "cities": cities,
    }

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    tmp_path = f"{output_path}.tmp"
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=9) as gz:
        json.dump(payload, gz, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_path, output_path)

    return {
        "countries": len(countries),
        "cities": len(cities),
        "size_bytes": os.path.getsize(output_path),
    }


if __name__ == "__main__":
    stats = build_offline_geo_db()
    print(
        f"Built {DEFAULT_OUTPUT}: {stats['cities']} cities, "
        f"{stats['countries']} countries, "
        f"{stats['size_bytes'] / 1024:.1f} KB"
    )
