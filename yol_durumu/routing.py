"""Geocoding, OSRM rota çekme ve Open-Meteo rakım profili modülü."""

from __future__ import annotations

import math
import re
from typing import Sequence

import httpx

from .models import GeoPlace, RoadRefAnchor, RoutePoint

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"

# Open-Meteo Elevation API tek istekte max 100 koordinat kabul eder.
ELEVATION_BATCH_LIMIT = 95


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """İki koordinat arası kuş uçuşu mesafe (km)."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def geocode_tr(query: str, client: httpx.Client | None = None) -> GeoPlace:
    """Türkiye içi şehir/ilçe adını koordinata çevirir (API key gerektirmez)."""
    close_client = client is None
    client = client or httpx.Client(timeout=15.0)
    try:
        resp = client.get(
            GEOCODING_URL,
            params={
                "name": query.strip(),
                "count": 10,
                "language": "tr",
                "format": "json",
                "countryCode": "TR",
            },
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        if not results:
            raise ValueError(f"Konum bulunamadı: '{query}'")

        # Türkiye içindeki en yüksek nüfuslu/merkezi eşleşmeyi tercih et.
        q_norm = query.strip().casefold()
        exact = [
            r
            for r in results
            if str(r.get("name", "")).casefold() == q_norm
            or str(r.get("admin1", "")).casefold() == q_norm
        ]
        pool = exact if exact else results
        best = max(pool, key=lambda r: r.get("population") or 0)
        return GeoPlace(
            name=best["name"],
            admin1=best.get("admin1", ""),
            lat=float(best["latitude"]),
            lon=float(best["longitude"]),
        )
    finally:
        if close_client:
            client.close()


def _coarse_downsample(
    points: Sequence[RoutePoint],
    max_points: int = 180,
    min_spacing_km: float = 4.0,
) -> list[RoutePoint]:
    """
    Rakım profilini çıkarmadan önce binlerce OSRM noktasını ~4-8 km aralığa indirger.
    Böylece tüm Türkiye rotalarının rakım profili 1-2 batch HTTP isteğinde çekilir.
    """
    if len(points) <= max_points:
        return list(points)

    total_km = points[-1].cumulative_distance_km
    spacing_km = max(min_spacing_km, total_km / max(max_points - 1, 1))

    kept: list[RoutePoint] = [points[0]]
    last_km = points[0].cumulative_distance_km

    for p in points[1:-1]:
        if p.cumulative_distance_km - last_km >= spacing_km:
            kept.append(p)
            last_km = p.cumulative_distance_km

    if kept[-1] != points[-1]:
        kept.append(points[-1])
    return kept


def fetch_elevations(
    coords: Sequence[tuple[float, float]],
    client: httpx.Client | None = None,
) -> list[float]:
    """Open-Meteo Elevation API ile toplu rakım (metre) çeker."""
    if not coords:
        return []

    close_client = client is None
    client = client or httpx.Client(timeout=20.0)
    elevations: list[float] = []
    try:
        for i in range(0, len(coords), ELEVATION_BATCH_LIMIT):
            chunk = coords[i : i + ELEVATION_BATCH_LIMIT]
            lats = ",".join(f"{lat:.5f}" for lat, _ in chunk)
            lons = ",".join(f"{lon:.5f}" for _, lon in chunk)
            resp = client.get(
                ELEVATION_URL,
                params={"latitude": lats, "longitude": lons},
            )
            resp.raise_for_status()
            data = resp.json()
            chunk_elevs = data.get("elevation") or []
            if len(chunk_elevs) != len(chunk):
                raise RuntimeError("Rakım API beklenen sayıda nokta döndürmedi.")
            elevations.extend(float(e) for e in chunk_elevs)
        return elevations
    finally:
        if close_client:
            client.close()


def normalize_road_code(raw: str) -> str | None:
    """
    OSRM ref veya KGM K.K. No değerini ortak standart koda çevirir:
    - 'D-200' / 'D200' / '200-22' -> 'D200'
    - '010-17' / 'D010' / 'D-010' -> 'D010'
    - 'O-4' / 'O4' / 'O-04'       -> 'O-4'
    - '54-52' / '06-88'           -> '54-52' (İl yolu)
    """
    s = raw.strip().upper().replace(" ", "")
    if not s:
        return None

    # Otoyol: O-4, O4, O-20, O-04, O4-02
    m_o = re.match(r"^O-?0*(\d{1,2})(?:-\d+)?$", s)
    if m_o:
        return f"O-{int(m_o.group(1))}"

    # Devlet yolu (OSRM formatı): D100, D-100, D010, D-750
    m_d = re.match(r"^D-?(\d{3})$", s)
    if m_d:
        return f"D{m_d.group(1)}"
    m_d2 = re.match(r"^D-?(\d{2})$", s)
    if m_d2:
        return f"D0{m_d2.group(1)}"

    # KGM Kontrol Kesim No (Devlet yolu: 3 hane - kesim, ör. 750-03, 010-17)
    m_kk_d = re.match(r"^(\d{3})-\d{1,2}$", s)
    if m_kk_d:
        return f"D{m_kk_d.group(1)}"

    # İl yolu (2 hane plaka - 2 hane yol no, ör. 54-52, 06-75)
    m_il = re.match(r"^(\d{2}-\d{2})$", s)
    if m_il:
        return m_il.group(1)

    return None


def _extract_road_anchors(route: dict) -> tuple[list[RoadRefAnchor], list[str]]:
    """
    OSRM steps verisinden rotanın kullandığı karayolu kodlarını, toplam sürüş mesafelerini
    ve her yol kodunun rota üzerindeki orta noktasına yakın anchor konumunu çıkarır.
    """
    # code -> list of (cum_km_mid, step_km, lat, lon, name)
    segments_by_code: dict[str, list[tuple[float, float, float, float, str]]] = {}
    road_names: list[str] = []
    seen_names: set[str] = set()

    cum_m = 0.0
    for leg in route.get("legs", []):
        for step in leg.get("steps", []):
            step_dist = float(step.get("distance") or 0.0)
            step_km = step_dist / 1000.0
            name = str(step.get("name") or "").strip()
            if name and name not in seen_names:
                seen_names.add(name)
                road_names.append(name)

            raw_ref = str(step.get("ref") or "").strip()
            loc = (step.get("maneuver") or {}).get("location") or []
            lon = float(loc[0]) if len(loc) == 2 else 0.0
            lat = float(loc[1]) if len(loc) == 2 else 0.0
            mid_km = (cum_m + step_dist / 2.0) / 1000.0

            if raw_ref:
                for token in re.split(r"[;/,]", raw_ref):
                    code = normalize_road_code(token)
                    if code:
                        segments_by_code.setdefault(code, []).append(
                            (mid_km, step_km, lat, lon, name)
                        )
            cum_m += step_dist

    anchors: list[RoadRefAnchor] = []
    for code, segs in segments_by_code.items():
        total_km = sum(s[1] for s in segs)
        # Mesafe ağırlıklı orta segmente en yakın noktayı anchor seç.
        half = total_km / 2.0
        acc = 0.0
        chosen = segs[len(segs) // 2]
        for s in segs:
            acc += s[1]
            if acc >= half:
                chosen = s
                break
        anchors.append(
            RoadRefAnchor(
                code=code,
                lat=chosen[2],
                lon=chosen[3],
                km=round(chosen[0], 1),
                total_km_on_route=round(total_km, 1),
                road_name=chosen[4],
            )
        )

    return anchors, road_names


def fetch_route_profile(
    origin: GeoPlace,
    destination: GeoPlace,
    client: httpx.Client | None = None,
) -> tuple[
    list[RoutePoint],
    float,
    float,
    list[tuple[float, float, float]],
    list[RoadRefAnchor],
    list[str],
]:
    """
    OSRM'den gerçek yol geometrisini, karayolu kodlarını ve segment süre/mesafelerini çeker,
    ardından Open-Meteo Elevation ile ~5 km çözünürlüklü rakım profili çıkarır.

    Dönüş: (rakımlı_noktalar, toplam_km, toplam_süre_sn, harita_geometrisi, yol_kodları, yol_adları)
    """
    close_client = client is None
    client = client or httpx.Client(timeout=25.0)
    try:
        url = (
            f"{OSRM_ROUTE_URL}/{origin.lon:.6f},{origin.lat:.6f};"
            f"{destination.lon:.6f},{destination.lat:.6f}"
        )
        resp = client.get(
            url,
            params={
                "overview": "full",
                "geometries": "geojson",
                "annotations": "duration,distance",
                "steps": "true",
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise RuntimeError(f"OSRM rota oluşturamadı: {payload.get('message', payload.get('code'))}")

        route = payload["routes"][0]
        total_dist_km = float(route["distance"]) / 1000.0
        total_dur_sec = float(route["duration"])
        raw_coords: list[list[float]] = route["geometry"]["coordinates"]

        # OSRM annotation segment mesafe ve sürelerini birleştir.
        seg_distances: list[float] = []
        seg_durations: list[float] = []
        for leg in route.get("legs", []):
            ann = leg.get("annotation") or {}
            seg_distances.extend(ann.get("distance") or [])
            seg_durations.extend(ann.get("duration") or [])

        use_annotations = (
            len(seg_distances) == len(raw_coords) - 1
            and len(seg_durations) == len(raw_coords) - 1
        )

        raw_points: list[RoutePoint] = []
        cum_km = 0.0
        cum_sec = 0.0

        if use_annotations:
            for idx, (lon, lat) in enumerate(raw_coords):
                if idx > 0:
                    cum_km += float(seg_distances[idx - 1]) / 1000.0
                    cum_sec += float(seg_durations[idx - 1])
                raw_points.append(
                    RoutePoint(
                        lat=float(lat),
                        lon=float(lon),
                        elevation_m=0.0,
                        cumulative_distance_km=cum_km,
                        cumulative_duration_sec=cum_sec,
                    )
                )
        else:
            # Fallback: haversine ağırlıklı mesafe/süre dağılımı
            hv_segs = [
                haversine_km(
                    raw_coords[i - 1][1],
                    raw_coords[i - 1][0],
                    raw_coords[i][1],
                    raw_coords[i][0],
                )
                for i in range(1, len(raw_coords))
            ]
            hv_total = sum(hv_segs) or 1.0
            for idx, (lon, lat) in enumerate(raw_coords):
                if idx > 0:
                    ratio = hv_segs[idx - 1] / hv_total
                    cum_km += ratio * total_dist_km
                    cum_sec += ratio * total_dur_sec
                raw_points.append(
                    RoutePoint(
                        lat=float(lat),
                        lon=float(lon),
                        elevation_m=0.0,
                        cumulative_distance_km=cum_km,
                        cumulative_duration_sec=cum_sec,
                    )
                )

        # Haritada otoyol kıvrımlarını pürüzsüz çizmek için ~1.2 km çözünürlüklü hafif geometri.
        map_points = _coarse_downsample(raw_points, max_points=450, min_spacing_km=1.2)
        map_geometry = [
            (round(p.lat, 5), round(p.lon, 5), round(p.cumulative_distance_km, 2))
            for p in map_points
        ]

        # Rakım sorgusu için ~4-8 km çözünürlüğe indirge.
        profile_points = _coarse_downsample(raw_points, max_points=180, min_spacing_km=4.0)
        elevs = fetch_elevations([(p.lat, p.lon) for p in profile_points], client=client)

        road_anchors, road_names = _extract_road_anchors(route)

        enriched = [
            RoutePoint(
                lat=p.lat,
                lon=p.lon,
                elevation_m=elev,
                cumulative_distance_km=p.cumulative_distance_km,
                cumulative_duration_sec=p.cumulative_duration_sec,
            )
            for p, elev in zip(profile_points, elevs)
        ]
        return enriched, total_dist_km, total_dur_sec, map_geometry, road_anchors, road_names
    finally:
        if close_client:
            client.close()
