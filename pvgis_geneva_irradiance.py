#!/usr/bin/env python3
"""
Fetch hourly solar irradiance for Geneva (CH) from the PVGIS non-interactive API.

Uses the `seriescalc` tool (hourly radiation) documented at:
https://joint-research-centre.ec.europa.eu/pvgis-online-tool/getting-started-pvgis/api-non-interactive-service_en

PVGIS 5.3 base URL: https://re.jrc.ec.europa.eu/api/v5_3/
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


PVGIS_BASE_URL = "https://re.jrc.ec.europa.eu/api/v5_3/seriescalc"

# City centre, WGS84 (decimal degrees)
GENEVA_LATITUDE = 46.2044
GENEVA_LONGITUDE = 6.1432

# Europe / Geneva: SARAH3 is the typical radiation database for PVGIS 5.3
DEFAULT_RADIATION_DATABASE = "PVGIS-SARAH3"


def build_seriescalc_query(
    latitude: float,
    longitude: float,
    start_year: int,
    end_year: int,
    radiation_database: str,
    panel_slope_deg: float,
    panel_azimuth_deg: float,
    include_irradiance_components: bool,
    use_optimal_inclination: bool,
    use_optimal_angles: bool,
) -> str:
    """
    Build query string for PVGIS seriescalc (hourly irradiance).

    Azimuth: 0 = south, 90 = west, -90 = east (PVGIS convention).

    If use_optimal_angles is True, PVGIS chooses both tilt and azimuth (angle/aspect omitted).
    If use_optimal_inclination is True, PVGIS chooses tilt only; aspect is still sent.
    """
    params = {
        "lat": latitude,
        "lon": longitude,
        "raddatabase": radiation_database,
        "startyear": start_year,
        "endyear": end_year,
        "pvcalculation": 0,
        "outputformat": "json",
    }
    if use_optimal_angles:
        params["optimalangles"] = 1
    elif use_optimal_inclination:
        params["optimalinclination"] = 1
        params["aspect"] = panel_azimuth_deg
    else:
        params["angle"] = panel_slope_deg
        params["aspect"] = panel_azimuth_deg
    if include_irradiance_components:
        params["components"] = 1
    return urllib.parse.urlencode(params, doseq=True)


def fetch_hourly_irradiance_json(query_string: str, timeout_seconds: float = 120.0) -> dict:
    """GET PVGIS seriescalc and parse JSON. Raises on HTTP errors or JSON errors."""
    request_url = f"{PVGIS_BASE_URL}?{query_string}"
    http_request = urllib.request.Request(
        request_url,
        headers={"User-Agent": "energy-manager-cirque/pvgis_geneva_irradiance"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(http_request, timeout=timeout_seconds) as http_response:
            response_body = http_response.read().decode("utf-8")
    except urllib.error.HTTPError as http_error:
        error_body = http_error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"PVGIS HTTP {http_error.code}: {error_body[:500]}"
        ) from http_error
    except urllib.error.URLError as url_error:
        raise RuntimeError(f"PVGIS request failed: {url_error}") from url_error

    return json.loads(response_body)


def global_inplane_irradiance_w_per_m2(hourly_row: dict) -> float:
    """Global in-plane G(i) from components, or use G(i) if API returns a single field."""
    if "G(i)" in hourly_row:
        return float(hourly_row["G(i)"])
    beam = float(hourly_row.get("Gb(i)", 0.0))
    diffuse = float(hourly_row.get("Gd(i)", 0.0))
    reflected = float(hourly_row.get("Gr(i)", 0.0))
    return beam + diffuse + reflected


def summarize_irradiance(hourly_rows: list[dict], interval_hours: float) -> None:
    """Print a short text summary to stdout."""
    if not hourly_rows:
        print("No hourly rows in response.", file=sys.stderr)
        return

    global_irradiances = [global_inplane_irradiance_w_per_m2(row) for row in hourly_rows]
    energy_kwh_per_m2 = sum(global_irradiances) * interval_hours / 1000.0
    peak_irradiance = max(global_irradiances)

    print(f"Hours in series: {len(hourly_rows)}")
    print(f"Assumed interval length: {interval_hours} h (PVGIS hourly series)")
    print(f"Peak global in-plane irradiance (interval max): {peak_irradiance:.1f} W/m²")
    print(f"Sum of interval irradiance (Σ G(i)·Δt): {energy_kwh_per_m2:.3f} kWh/m² (per plane)")

    print("\nFirst 3 hourly samples (UTC timestamps):")
    for row in hourly_rows[:3]:
        time_label = row.get("time", "?")
        g_total = global_inplane_irradiance_w_per_m2(row)
        print(
            f"  {time_label}: G(i)≈{g_total:.1f} W/m² "
            f"(Gb={row.get('Gb(i)', '—')} Gd={row.get('Gd(i)', '—')} Gr={row.get('Gr(i)', '—')})"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download hourly irradiance from PVGIS for Geneva (or custom lat/lon)."
    )
    parser.add_argument(
        "--latitude",
        type=float,
        default=GENEVA_LATITUDE,
        help=f"Latitude deg N (default: Geneva {GENEVA_LATITUDE})",
    )
    parser.add_argument(
        "--longitude",
        type=float,
        default=GENEVA_LONGITUDE,
        help=f"Longitude deg E (default: Geneva {GENEVA_LONGITUDE})",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        default=2020,
        help="First calendar year of hourly data (database-dependent)",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        default=2020,
        help="Last calendar year (inclusive)",
    )
    parser.add_argument(
        "--raddatabase",
        type=str,
        default=DEFAULT_RADIATION_DATABASE,
        help="PVGIS radiation database name",
    )
    parser.add_argument(
        "--angle",
        type=float,
        default=0.0,
        help="Collector slope from horizontal (deg); 0 = horizontal plane. Ignored if an optimal mounting flag is set.",
    )
    parser.add_argument(
        "--aspect",
        type=float,
        default=0.0,
        help="Azimuth: 0=south, 90=west, -90=east (deg). Ignored with --optimal-angles.",
    )
    mounting_mode = parser.add_mutually_exclusive_group()
    mounting_mode.add_argument(
        "--optimal-inclination",
        action="store_true",
        help="Let PVGIS choose the tilt for maximum in-plane irradiance; you still set --aspect.",
    )
    mounting_mode.add_argument(
        "--optimal-angles",
        action="store_true",
        help="Let PVGIS choose both tilt and azimuth (overrides --angle and --aspect).",
    )
    parser.add_argument(
        "--json-out",
        type=str,
        default="",
        help="If set, write full API JSON response to this path",
    )
    parsed = parser.parse_args()
    if parsed.optimal_inclination and parsed.angle != 0.0:
        parser.error(
            "--optimal-inclination lets PVGIS set tilt; do not pass a non-zero --angle."
        )
    if parsed.optimal_angles and (parsed.angle != 0.0 or parsed.aspect != 0.0):
        parser.error(
            "--optimal-angles lets PVGIS set tilt and azimuth; use default --angle 0 and --aspect 0."
        )
    return parsed


def main() -> None:
    cli_args = parse_args()
    query_string = build_seriescalc_query(
        latitude=cli_args.latitude,
        longitude=cli_args.longitude,
        start_year=cli_args.start_year,
        end_year=cli_args.end_year,
        radiation_database=cli_args.raddatabase,
        panel_slope_deg=cli_args.angle,
        panel_azimuth_deg=cli_args.aspect,
        include_irradiance_components=True,
        use_optimal_inclination=cli_args.optimal_inclination,
        use_optimal_angles=cli_args.optimal_angles,
    )

    print(f"Requesting: {PVGIS_BASE_URL}?{query_string[:120]}...", flush=True)
    payload = fetch_hourly_irradiance_json(query_string)

    if "message" in payload and "outputs" not in payload:
        raise SystemExit(f"PVGIS error: {payload}")

    hourly_block = payload.get("outputs", {}).get("hourly")
    if not isinstance(hourly_block, list):
        raise SystemExit("Unexpected response: missing outputs.hourly list")

    location_meta = payload.get("inputs", {}).get("location", {})
    print(
        f"Location: lat={location_meta.get('latitude')} lon={location_meta.get('longitude')} "
        f"elevation_m={location_meta.get('elevation')}"
    )
    meteo_meta = payload.get("inputs", {}).get("meteo_data", {})
    print(
        f"Radiation DB: {meteo_meta.get('radiation_db')} "
        f"period {meteo_meta.get('year_min')}–{meteo_meta.get('year_max')}"
    )
    mounting = payload.get("inputs", {}).get("mounting_system", {})
    fixed_mount = mounting.get("fixed", {})
    if fixed_mount:
        slope_info = fixed_mount.get("slope", {})
        az_info = fixed_mount.get("azimuth", {})
        print(
            "Mounting (from PVGIS): "
            f"tilt={slope_info.get('value')}° optimal_tilt={slope_info.get('optimal')} | "
            f"azimuth={az_info.get('value')}° optimal_azimuth={az_info.get('optimal')} | "
            f"type={fixed_mount.get('type')}"
        )

    if cli_args.json_out:
        out_path = cli_args.json_out
        with open(out_path, "w", encoding="utf-8") as json_file:
            json.dump(payload, json_file, indent=2)
        print(f"Wrote full JSON to {out_path}")

    # PVGIS hourly series uses 1-hour intervals; energy = sum(G * 1h)
    summarize_irradiance(hourly_block, interval_hours=1.0)


if __name__ == "__main__":
    main()
