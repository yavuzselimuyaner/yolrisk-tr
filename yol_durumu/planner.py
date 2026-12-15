"""Zaman kaydırma, mola/gecikme penceresi, darboğaz skoru ve 5 günlük öneri motoru."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Sequence

import httpx

from .kgm import fetch_and_match_kgm
from .models import (
    DaySummary,
    GeoPlace,
    HourlyWeather,
    KgmSummary,
    PointEvaluation,
    RiskLevel,
    RouteAnalysisResult,
    SampledPoint,
    TimeWindow,
    TripEvaluation,
)
from .risk_engine import evaluate_weather_risk
from .routing import fetch_route_profile, geocode_tr
from .sampler import sample_route
from .weather import TR_TZ, fetch_route_weather

DAY_NAMES_TR = [
    "Pazartesi",
    "Salı",
    "Çarşamba",
    "Perşembe",
    "Cuma",
    "Cumartesi",
    "Pazar",
]


def _floor_hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _ceil_hour(dt: datetime) -> datetime:
    floored = _floor_hour(dt)
    if dt > floored:
        return floored + timedelta(hours=1)
    return floored


def _candidate_window_hours(eta: datetime, cumulative_duration_sec: float) -> list[datetime]:
    """
    Seçenek B (Mola/gecikme paylı muhafazakar pencere):
    - [floor(ETA), ceil(ETA)] saatleri kontrol edilir.
    - Yolculuğun 3. saatinden sonraki kesimlerde +1 saat mola/yavaşlama payı eklenir.
    """
    h0 = _floor_hour(eta)
    h1 = _ceil_hour(eta)
    hours = [h0]
    if h1 != h0:
        hours.append(h1)
    if cumulative_duration_sec >= 3 * 3600:
        hours.append(hours[-1] + timedelta(hours=1))
    return hours


def _evaluate_single_departure(
    departure_time: datetime,
    sampled_points: Sequence[SampledPoint],
    weather_by_point: dict[int, dict[datetime, HourlyWeather]],
) -> TripEvaluation | None:
    point_evals: list[PointEvaluation] = []

    for p in sampled_points:
        eta = departure_time + timedelta(seconds=p.cumulative_duration_sec)
        window_hours = _candidate_window_hours(eta, p.cumulative_duration_sec)
        p_weather = weather_by_point.get(p.index, {})

        available_hours = [h for h in window_hours if h in p_weather]
        if not available_hours:
            return None

        best_match: tuple[datetime, HourlyWeather, object] | None = None
        worst_score = 101
        worst_tuple = None

        for h in available_hours:
            w = p_weather[h]
            rb = evaluate_weather_risk(w, p.elevation_m)
            if rb.point_score < worst_score:
                worst_score = rb.point_score
                worst_tuple = (h, w, rb)

        assert worst_tuple is not None
        worst_h, worst_w, worst_rb = worst_tuple
        point_evals.append(
            PointEvaluation(
                point=p,
                eta=eta,
                evaluated_hours=available_hours,
                worst_hour=worst_h,
                weather=worst_w,
                risk=worst_rb,
            )
        )

    # Darboğaz ağırlıklı hibrit skor: 0.70 * min + 0.30 * ağırlıklı ortalama
    worst_point = min(point_evals, key=lambda pe: pe.risk.point_score)
    min_score = worst_point.risk.point_score
    total_seg = sum(pe.point.segment_km for pe in point_evals) or 1.0
    weighted_avg = sum(pe.risk.point_score * pe.point.segment_km for pe in point_evals) / total_seg

    overall = round(0.70 * min_score + 0.30 * weighted_avg)
    hard_capped = False
    if min_score < 25:
        overall = min(overall, 35)
        hard_capped = True

    overall = max(0, min(100, overall))
    arrival_time = departure_time + timedelta(seconds=sampled_points[-1].cumulative_duration_sec)

    return TripEvaluation(
        departure_time=departure_time,
        arrival_time=arrival_time,
        overall_score=overall,
        rank_score=float(overall),  # Stabilite adımı sonrası güncellenecek
        risk_level=RiskLevel.from_score(overall),
        hard_capped=hard_capped,
        worst_point=worst_point,
        point_evaluations=point_evals,
    )


def _apply_stability_ranking(evaluations: list[TripEvaluation]) -> list[TripEvaluation]:
    """
    Tahmin kayması / geç çıkma koruması:
    rank_score(t) = 0.70 * S(t) + 0.15 * S(t-1) + 0.15 * S(t+1)
    """
    by_time = {e.departure_time: e for e in evaluations}
    updated: list[TripEvaluation] = []

    for e in evaluations:
        prev_e = by_time.get(e.departure_time - timedelta(hours=1))
        next_e = by_time.get(e.departure_time + timedelta(hours=1))

        weighted_sum = 0.70 * e.overall_score
        total_w = 0.70
        if prev_e is not None:
            weighted_sum += 0.15 * prev_e.overall_score
            total_w += 0.15
        if next_e is not None:
            weighted_sum += 0.15 * next_e.overall_score
            total_w += 0.15

        rank_score = round(weighted_sum / total_w, 2)
        updated.append(
            TripEvaluation(
                departure_time=e.departure_time,
                arrival_time=e.arrival_time,
                overall_score=e.overall_score,
                rank_score=rank_score,
                risk_level=e.risk_level,
                hard_capped=e.hard_capped,
                worst_point=e.worst_point,
                point_evaluations=e.point_evaluations,
            )
        )
    return updated


def _group_contiguous_windows(day_evals: Sequence[TripEvaluation]) -> list[TimeWindow]:
    """Bir gün içindeki en uygun ardışık çıkış saatlerini tek blokta toplar."""
    if not day_evals:
        return []

    sorted_evals = sorted(day_evals, key=lambda e: e.departure_time)
    best_score = max(e.overall_score for e in sorted_evals)
    if best_score >= 60:
        threshold = max(60, best_score - 8)
    else:
        threshold = max(0, best_score - 5)

    good = [e for e in sorted_evals if e.overall_score >= threshold]
    if not good:
        return []

    blocks: list[list[TripEvaluation]] = [[good[0]]]
    for e in good[1:]:
        if (e.departure_time - blocks[-1][-1].departure_time) == timedelta(hours=1):
            blocks[-1].append(e)
        else:
            blocks.append([e])

    windows: list[TimeWindow] = []
    for block in blocks:
        best_dep = max(block, key=lambda x: (x.rank_score, x.overall_score))
        scores = [x.overall_score for x in block]
        windows.append(
            TimeWindow(
                date_str=block[0].departure_time.strftime("%Y-%m-%d"),
                start_time=block[0].departure_time,
                end_time=block[-1].departure_time,
                best_departure=best_dep,
                min_score=min(scores),
                max_score=max(scores),
                avg_score=round(sum(scores) / len(scores), 1),
            )
        )

    windows.sort(key=lambda w: (w.best_departure.rank_score, w.avg_score), reverse=True)
    return windows


def evaluate_all_departures(
    origin: GeoPlace,
    destination: GeoPlace,
    total_distance_km: float,
    total_duration_sec: float,
    max_elevation_m: float,
    sampled_points: Sequence[SampledPoint],
    weather_by_point: dict[int, dict[datetime, HourlyWeather]],
    start_time: datetime,
    days: int = 7,
    min_dep_hour: int = 6,
    max_dep_hour: int = 20,
    route_geometry: list[tuple[float, float, float]] | None = None,
    elevation_profile: list[tuple[float, float]] | None = None,
    kgm: KgmSummary | None = None,
) -> RouteAnalysisResult:
    """
    Saf hesaplama çekirdeği (I/O yok — unit test ve backend için doğrudan çağrılabilir).
    """
    start_hour = _ceil_hour(start_time)
    # Gece geç saatlerde 7. takvim gününün akşam saatleri kesilmesin diye +1 gün tampon tara.
    total_hours = (days + 1) * 24

    raw_evals: list[TripEvaluation] = []
    for h_offset in range(total_hours):
        dep = start_hour + timedelta(hours=h_offset)
        ev = _evaluate_single_departure(dep, sampled_points, weather_by_point)
        if ev is not None:
            raw_evals.append(ev)

    if not raw_evals:
        raise RuntimeError("Seçilen zaman aralığı için değerlendirilebilir hava verisi bulunamadı.")

    all_evals = _apply_stability_ranking(raw_evals)

    # Tercih edilen çıkış saatlerine göre filtrele (varsayılan 06:00-20:00).
    preferred = [
        e for e in all_evals if min_dep_hour <= e.departure_time.hour <= max_dep_hour
    ]
    base_pool = preferred if preferred else all_evals

    # Günlük özetler ile en iyi genel öneri birebir aynı `days` takvim günü havuzundan seçilir.
    by_day: dict[str, list[TripEvaluation]] = defaultdict(list)
    for e in base_pool:
        by_day[e.departure_time.strftime("%Y-%m-%d")].append(e)

    selected_dates = sorted(by_day.keys())[:days]
    pool = [e for d in selected_dates for e in by_day[d]]
    best_overall = max(pool, key=lambda e: (e.rank_score, e.overall_score))

    daily_summaries: list[DaySummary] = []
    for date_str in selected_dates:
        day_evals = by_day[date_str]
        day_best = max(day_evals, key=lambda e: (e.rank_score, e.overall_score))
        windows = _group_contiguous_windows(day_evals)
        dt_ref = day_best.departure_time
        day_name = DAY_NAMES_TR[dt_ref.weekday()]

        # O gün en çok tekrar eden / en kritik nedenleri topla.
        seen_reasons: list[str] = []
        for reason in day_best.worst_point.risk.reasons_tr:
            if reason not in seen_reasons:
                seen_reasons.append(reason)
        if not seen_reasons:
            # En iyi saat temizse bile gün içinde başka saatte tehlike var mı göster.
            day_worst = min(day_evals, key=lambda e: e.overall_score)
            if day_worst.overall_score < 70:
                for reason in day_worst.worst_point.risk.reasons_tr[:2]:
                    seen_reasons.append(
                        f"Diğer saatlerde ({day_worst.departure_time.strftime('%H:%M')}): {reason}"
                    )

        daily_summaries.append(
            DaySummary(
                date_str=date_str,
                day_name_tr=day_name,
                best_trip=day_best,
                recommended_windows=windows,
                main_reasons=seen_reasons,
            )
        )

    best_window: TimeWindow | None = None
    for ds in daily_summaries:
        if ds.date_str == best_overall.departure_time.strftime("%Y-%m-%d") and ds.recommended_windows:
            best_window = ds.recommended_windows[0]
            break

    all_days_risky_warning = best_overall.overall_score < 50

    return RouteAnalysisResult(
        origin=origin,
        destination=destination,
        total_distance_km=total_distance_km,
        total_duration_sec=total_duration_sec,
        max_elevation_m=max_elevation_m,
        sampled_points=list(sampled_points),
        all_evaluations=all_evals,
        best_overall=best_overall,
        best_window=best_window,
        daily_summaries=daily_summaries,
        all_days_risky_warning=all_days_risky_warning,
        route_geometry=route_geometry or [],
        elevation_profile=elevation_profile or [],
        kgm=kgm,
    )


def analyze_route(
    origin_query: str,
    destination_query: str,
    days: int = 7,
    min_dep_hour: int = 6,
    max_dep_hour: int = 20,
    start_time: datetime | None = None,
    include_kgm: bool = True,
) -> RouteAnalysisResult:
    """
    Uçtan uca rota analizi:
    1. Şehir adlarını koordinata çevir (Geocoding)
    2. OSRM rota + yol kodları + Open-Meteo rakım profili çek
    3. 3 aşamalı kritik örnekleme uygula
    4. Paralel olarak Open-Meteo saatlik hava verisi + KGM kapalı/çalışmalı yol verisi çek
    5. Tüm aday çıkış saatlerini simüle edip 7 günlük öneri + KGM uyarıları üret
    """
    now = start_time or datetime.now(TR_TZ)
    with httpx.Client(timeout=25.0) as client:
        origin = geocode_tr(origin_query, client=client)
        destination = geocode_tr(destination_query, client=client)
        profile, total_km, total_sec, map_geometry, road_anchors, road_names = fetch_route_profile(
            origin, destination, client=client
        )
        sampled = sample_route(profile)

        # Hava verisi ile KGM verisini paralel çek (toplam gecikmeyi minimize eder).
        if include_kgm:
            with ThreadPoolExecutor(max_workers=2) as pool:
                weather_fut = pool.submit(
                    fetch_route_weather,
                    sampled,
                    total_sec,
                    days,
                    None,
                )
                kgm_fut = pool.submit(
                    fetch_and_match_kgm,
                    sampled,
                    road_anchors,
                    road_names,
                )
                weather_by_point = weather_fut.result()
                kgm_summary = kgm_fut.result()
        else:
            weather_by_point = fetch_route_weather(
                sampled_points=sampled,
                total_duration_sec=total_sec,
                forecast_window_days=days,
                client=client,
            )
            kgm_summary = None

    max_elev = max(p.elevation_m for p in profile)
    elev_profile = [
        (round(p.cumulative_distance_km, 1), round(p.elevation_m, 1)) for p in profile
    ]
    return evaluate_all_departures(
        origin=origin,
        destination=destination,
        total_distance_km=total_km,
        total_duration_sec=total_sec,
        max_elevation_m=max_elev,
        sampled_points=sampled,
        weather_by_point=weather_by_point,
        start_time=now,
        days=days,
        min_dep_hour=min_dep_hour,
        max_dep_hour=max_dep_hour,
        route_geometry=map_geometry,
        elevation_profile=elev_profile,
        kgm=kgm_summary,
    )
