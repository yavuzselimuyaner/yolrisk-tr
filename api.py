"""Yol Durumu FastAPI backend sunucusu."""

from __future__ import annotations

import time
from pathlib import Path
from threading import Lock
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from yol_durumu import RouteAnalysisResult, TripEvaluation, analyze_route

STATIC_DIR = Path(__file__).parent / "static"
CACHE_TTL_SECONDS = 600  # 10 dakika

app = FastAPI(
    title="Yol Durumu & Buzlanma Analiz API",
    version="0.2.0",
    description="Türkiye uzun yol güzergahları için 7 günlük zaman-kaymalı hava ve buzlanma riski motoru.",
)
app.add_middleware(GZipMiddleware, minimum_size=1000)

_cache: dict[tuple[str, str, int, int, int], tuple[float, dict[str, Any]]] = {}
_cache_lock = Lock()


def _serialize_trip(ev: TripEvaluation) -> dict[str, Any]:
    return {
        "departure_iso": ev.departure_time.isoformat(),
        "date_str": ev.departure_time.strftime("%Y-%m-%d"),
        "hour": ev.departure_time.hour,
        "departure_hm": ev.departure_time.strftime("%H:%M"),
        "arrival_hm": ev.arrival_time.strftime("%H:%M"),
        "overall_score": ev.overall_score,
        "rank_score": ev.rank_score,
        "risk_level": ev.risk_level.value,
        "hard_capped": ev.hard_capped,
        "worst_point_index": ev.worst_point.point.index,
        "points": [
            {
                "idx": pe.point.index,
                "eta_hm": pe.eta.strftime("%H:%M"),
                "worst_hour_hm": pe.worst_hour.strftime("%H:%M"),
                "score": pe.risk.point_score,
                "temp_c": round(pe.weather.temp_c, 1),
                "dew_point_c": round(pe.weather.dew_point_c, 1),
                "precip_mm": round(pe.weather.precip_mm, 1),
                "recent_precip_6h_mm": round(pe.weather.recent_precip_6h_mm, 1),
                "snowfall_cm": round(pe.weather.snowfall_cm, 1),
                "recent_snowfall_6h_cm": round(pe.weather.recent_snowfall_6h_cm, 1),
                "snow_depth_cm": round(pe.weather.snow_depth_m * 100.0, 0),
                "wind_gust_kmh": round(pe.weather.wind_gust_kmh, 0),
                "visibility_m": int(round(pe.weather.visibility_m)),
                "is_day": pe.weather.is_day,
                "tags": pe.risk.tags,
                "reasons": pe.risk.reasons_tr,
                "breakdown": {
                    "ice": pe.risk.ice,
                    "snow": pe.risk.snow,
                    "visibility": pe.risk.visibility,
                    "rain": pe.risk.rain,
                    "wind": pe.risk.wind,
                    "night_multiplier": pe.risk.night_multiplier,
                },
            }
            for pe in ev.point_evaluations
        ],
    }


def _serialize_result(res: RouteAnalysisResult) -> dict[str, Any]:
    selected_dates = {ds.date_str for ds in res.daily_summaries}
    filtered_evals = [
        e for e in res.all_evaluations if e.departure_time.strftime("%Y-%m-%d") in selected_dates
    ]

    daily_out = []
    for ds in res.daily_summaries:
        bt = ds.best_trip
        if ds.recommended_windows:
            w = ds.recommended_windows[0]
            win_label = (
                f"{w.start_time.strftime('%H:%M')}–{w.end_time.strftime('%H:%M')}"
                if w.start_time != w.end_time
                else w.start_time.strftime("%H:%M")
            )
        else:
            win_label = bt.departure_time.strftime("%H:%M")

        daily_out.append(
            {
                "date_str": ds.date_str,
                "day_name_tr": ds.day_name_tr,
                "best_departure_iso": bt.departure_time.isoformat(),
                "best_score": bt.overall_score,
                "rank_score": bt.rank_score,
                "risk_level": bt.risk_level.value,
                "hard_capped": bt.hard_capped,
                "window_label": win_label,
                "worst_point_index": bt.worst_point.point.index,
                "worst_point_km": round(bt.worst_point.point.cumulative_distance_km, 0),
                "worst_point_elev": round(bt.worst_point.point.elevation_m, 0),
                "worst_point_eta": bt.worst_point.eta.strftime("%H:%M"),
                "main_reasons": ds.main_reasons,
            }
        )

    best_win_out = None
    if res.best_window:
        bw = res.best_window
        best_win_out = {
            "date_str": bw.date_str,
            "start_hm": bw.start_time.strftime("%H:%M"),
            "end_hm": bw.end_time.strftime("%H:%M"),
            "min_score": bw.min_score,
            "max_score": bw.max_score,
            "avg_score": bw.avg_score,
        }

    kgm_out = None
    if res.kgm is not None:
        kgm_out = {
            "status": res.kgm.status,
            "fetched_at": res.kgm.fetched_at,
            "direct_closed_count": res.kgm.direct_closed_count,
            "direct_roadwork_count": res.kgm.direct_roadwork_count,
            "corridor_closed_count": res.kgm.corridor_closed_count,
            "matched_regions": res.kgm.matched_regions,
            "route_road_codes": res.kgm.route_road_codes,
            "error_message": res.kgm.error_message,
            "alerts": [
                {
                    "id": a.id,
                    "severity": a.severity.value,
                    "scope": a.scope.value,
                    "source": a.source,
                    "road_code": a.road_code,
                    "kk_no": a.kk_no,
                    "region_no": a.region_no,
                    "branch": a.branch,
                    "road_name": a.road_name,
                    "reason": a.reason,
                    "km_range": a.km_range,
                    "description": a.description,
                    "updated_at": a.updated_at,
                    "lat": round(a.matched_lat, 5) if a.matched_lat is not None else None,
                    "lon": round(a.matched_lon, 5) if a.matched_lon is not None else None,
                    "km": a.matched_km,
                }
                for a in res.kgm.alerts
            ],
        }

    return {
        "route": {
            "origin": {
                "name": res.origin.display_name,
                "lat": res.origin.lat,
                "lon": res.origin.lon,
            },
            "destination": {
                "name": res.destination.display_name,
                "lat": res.destination.lat,
                "lon": res.destination.lon,
            },
            "total_distance_km": round(res.total_distance_km, 1),
            "total_duration_sec": round(res.total_duration_sec),
            "max_elevation_m": round(res.max_elevation_m),
            "geometry": res.route_geometry,
            "elevation_profile": res.elevation_profile,
        },
        "sampled_points": [
            {
                "index": p.index,
                "lat": round(p.lat, 5),
                "lon": round(p.lon, 5),
                "elevation_m": round(p.elevation_m),
                "km": round(p.cumulative_distance_km, 1),
                "duration_sec": round(p.cumulative_duration_sec),
                "reason": p.reason.value,
                "segment_km": round(p.segment_km, 1),
            }
            for p in res.sampled_points
        ],
        "best_overall_iso": res.best_overall.departure_time.isoformat(),
        "best_window": best_win_out,
        "all_days_risky_warning": res.all_days_risky_warning,
        "daily_summaries": daily_out,
        "evaluations": [_serialize_trip(ev) for ev in filtered_evals],
        "kgm": kgm_out,
    }


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/analyze")
def api_analyze(
    origin: str = Query(..., min_length=2, max_length=80, description="Başlangıç şehri/ilçesi"),
    destination: str = Query(..., min_length=2, max_length=80, description="Varış şehri/ilçesi"),
    days: int = Query(7, ge=1, le=10),
    min_hour: int = Query(6, ge=0, le=23),
    max_hour: int = Query(20, ge=0, le=23),
) -> dict[str, Any]:
    if min_hour > max_hour:
        raise HTTPException(status_code=400, detail="Başlangıç saati bitiş saatinden büyük olamaz.")

    cache_key = (
        origin.strip().casefold(),
        destination.strip().casefold(),
        days,
        min_hour,
        max_hour,
    )
    now_mono = time.monotonic()

    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached and (now_mono - cached[0]) < CACHE_TTL_SECONDS:
            return {**cached[1], "cached": True}

    try:
        result = analyze_route(
            origin_query=origin,
            destination_query=destination,
            days=days,
            min_dep_hour=min_hour,
            max_dep_hour=max_hour,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (httpx.HTTPError, RuntimeError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Dış rota/hava servisinden veri alınamadı: {exc}",
        ) from exc

    payload = _serialize_result(result)
    with _cache_lock:
        # Bellek şişmesini önlemek için eski kayıtları temizle.
        if len(_cache) > 64:
            expired = [k for k, (ts, _) in _cache.items() if (now_mono - ts) >= CACHE_TTL_SECONDS]
            for k in expired:
                _cache.pop(k, None)
        _cache[cache_key] = (now_mono, payload)

    return {**payload, "cached": False}


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
