"""Open-Meteo batch hava tahmini istemcisi (rakım düzeltmeli + geçmiş 6 saat yağış)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Sequence

import httpx

from .models import HourlyWeather, SampledPoint

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TR_TZ = timezone(timedelta(hours=3))

HOURLY_VARS = [
    "temperature_2m",
    "dew_point_2m",
    "precipitation",
    "snowfall",
    "snow_depth",
    "wind_speed_10m",
    "wind_gusts_10m",
    "visibility",
    "weather_code",
    "is_day",
]


def _safe_float(arr: Sequence[float | None], idx: int, default: float = 0.0) -> float:
    if idx >= len(arr) or arr[idx] is None:
        return default
    return float(arr[idx])


def _safe_int(arr: Sequence[int | float | None], idx: int, default: int = 0) -> int:
    if idx >= len(arr) or arr[idx] is None:
        return default
    return int(arr[idx])


def _parse_tr_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TR_TZ)
    return dt.astimezone(TR_TZ)


def fetch_route_weather(
    sampled_points: Sequence[SampledPoint],
    total_duration_sec: float,
    forecast_window_days: int = 7,
    client: httpx.Client | None = None,
) -> dict[int, dict[datetime, HourlyWeather]]:
    """
    Tüm kritik rota noktaları için tek batch istekle saatlik hava verisi çeker.

    Edge-case korumaları:
    - past_days=1: Bugün yola çıkacaklar için son 6 saat yağışını hesaplayabilmek adına.
    - forecast_days = 5 + ceil(yolculuk_günü) + 1: 5. gün gece başlayan yolculuğun taşmaması için.
    - elevation: Her noktanın gerçek rakımını göndererek geçit sıcaklığı düzeltmesi sağlar.

    Dönüş: {point.index: {hour_datetime: HourlyWeather}}
    """
    if not sampled_points:
        return {}

    overflow_days = max(1, math.ceil(total_duration_sec / 86400.0))
    forecast_days = min(16, forecast_window_days + overflow_days + 2)

    lats = ",".join(f"{p.lat:.5f}" for p in sampled_points)
    lons = ",".join(f"{p.lon:.5f}" for p in sampled_points)
    elevs = ",".join(f"{max(0.0, p.elevation_m):.0f}" for p in sampled_points)

    close_client = client is None
    client = client or httpx.Client(timeout=25.0)
    try:
        resp = client.get(
            FORECAST_URL,
            params={
                "latitude": lats,
                "longitude": lons,
                "elevation": elevs,
                "hourly": ",".join(HOURLY_VARS),
                "past_days": 1,
                "forecast_days": forecast_days,
                "timezone": "Europe/Istanbul",
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        # Tek koordinat gönderilirse dict, birden fazla gönderilirse list döner.
        items = [payload] if isinstance(payload, dict) else payload
        if len(items) != len(sampled_points):
            raise RuntimeError(
                f"Hava API nokta uyuşmazlığı: beklenen {len(sampled_points)}, gelen {len(items)}"
            )

        weather_by_point: dict[int, dict[datetime, HourlyWeather]] = {}
        for point, item in zip(sampled_points, items):
            hourly = item.get("hourly") or {}
            times = hourly.get("time") or []
            temps = hourly.get("temperature_2m") or []
            dews = hourly.get("dew_point_2m") or []
            precips = hourly.get("precipitation") or []
            snowfalls = hourly.get("snowfall") or []
            snow_depths = hourly.get("snow_depth") or []
            wind_speeds = hourly.get("wind_speed_10m") or []
            wind_gusts = hourly.get("wind_gusts_10m") or []
            visibilities = hourly.get("visibility") or []
            wmo_codes = hourly.get("weather_code") or []
            is_days = hourly.get("is_day") or []

            clean_precips = [_safe_float(precips, i, 0.0) for i in range(len(times))]
            clean_snowfalls = [_safe_float(snowfalls, i, 0.0) for i in range(len(times))]

            point_map: dict[datetime, HourlyWeather] = {}
            for i, ts in enumerate(times):
                dt = _parse_tr_iso(ts)
                recent_6h = sum(clean_precips[max(0, i - 6) : i])
                recent_snow_6h = sum(clean_snowfalls[max(0, i - 6) : i])
                point_map[dt] = HourlyWeather(
                    time=dt,
                    temp_c=_safe_float(temps, i, 10.0),
                    dew_point_c=_safe_float(dews, i, 5.0),
                    precip_mm=clean_precips[i],
                    recent_precip_6h_mm=round(recent_6h, 2),
                    snowfall_cm=clean_snowfalls[i],
                    recent_snowfall_6h_cm=round(recent_snow_6h, 2),
                    snow_depth_m=_safe_float(snow_depths, i, 0.0),
                    wind_speed_kmh=_safe_float(wind_speeds, i, 0.0),
                    wind_gust_kmh=_safe_float(wind_gusts, i, 0.0),
                    visibility_m=_safe_float(visibilities, i, 10000.0),
                    wmo_code=_safe_int(wmo_codes, i, 0),
                    is_day=_safe_int(is_days, i, 1) == 1,
                )
            weather_by_point[point.index] = point_map

        return weather_by_point
    finally:
        if close_client:
            client.close()
