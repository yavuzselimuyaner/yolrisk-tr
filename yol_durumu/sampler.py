"""3 aşamalı kritik rota örnekleme algoritması (Peak + Dinamik Aralık + Dedup)."""

from __future__ import annotations

import math
from typing import Sequence

from .models import RoutePoint, SampledPoint, SampleReason


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _find_prominent_peaks(
    points: Sequence[RoutePoint],
    window_km: float = 15.0,
    min_prominence_m: float = 150.0,
) -> list[int]:
    """
    Kayan pencere + çıkıntı eşiği (prominence) ile gerçek geçit/dağ zirvelerini bulur.
    Küçük GPS/arazi tümseklerini gürültü olarak eler.
    """
    n = len(points)
    if n < 3:
        return []

    peaks: list[int] = []
    left = 0
    right = 0

    for i in range(1, n - 1):
        d_i = points[i].cumulative_distance_km
        while left < i and d_i - points[left].cumulative_distance_km > window_km:
            left += 1
        while right + 1 < n and points[right + 1].cumulative_distance_km - d_i <= window_km:
            right += 1

        window_slice = points[left : right + 1]
        elev_i = points[i].elevation_m
        max_elev = max(p.elevation_m for p in window_slice)
        min_elev = min(p.elevation_m for p in window_slice)

        # Eşit yükseklikli düz plato varsa sadece soldaki ilk maksimumu al.
        if elev_i == max_elev and (elev_i - min_elev) >= min_prominence_m:
            if not peaks or (points[i].cumulative_distance_km - points[peaks[-1]].cumulative_distance_km) > 0.1:
                # Önceki nokta aynı platodaysa atla
                if points[i - 1].elevation_m < elev_i:
                    peaks.append(i)

    return peaks


def _deduplicate_peaks(
    points: Sequence[RoutePoint],
    peak_indices: Sequence[int],
    min_gap_km: float,
) -> list[int]:
    """
    Birbirine min_gap_km'den yakın iki zirve varsa rakımı yüksek olanı tutar.
    Başlangıç veya bitişe aşırı yakın zirveleri de eler (START/END önceliklidir).
    """
    if not peak_indices:
        return []

    total_km = points[-1].cumulative_distance_km
    # En yüksek rakımdan başlayarak greedy seçim (en kritik geçitler garanti korunur).
    sorted_by_elev = sorted(
        peak_indices,
        key=lambda idx: points[idx].elevation_m,
        reverse=True,
    )
    selected: list[int] = []

    for idx in sorted_by_elev:
        d = points[idx].cumulative_distance_km
        if d < min_gap_km or (total_km - d) < min_gap_km:
            continue
        if all(abs(d - points[s].cumulative_distance_km) >= min_gap_km for s in selected):
            selected.append(idx)

    return sorted(selected)


def _closest_point_index(
    points: Sequence[RoutePoint],
    start_idx: int,
    end_idx: int,
    target_km: float,
) -> int:
    best_idx = start_idx + 1
    best_diff = float("inf")
    for idx in range(start_idx + 1, end_idx):
        diff = abs(points[idx].cumulative_distance_km - target_km)
        if diff < best_diff:
            best_diff = diff
            best_idx = idx
    return best_idx


def sample_route(
    points: Sequence[RoutePoint],
    target_points: int = 20,
    min_step_km: float = 15.0,
    max_step_km: float = 50.0,
    peak_window_km: float = 15.0,
    min_prominence_m: float = 150.0,
    elev_change_threshold_m: float = 350.0,
) -> list[SampledPoint]:
    """
    Ham/rakımlı rota profilinden kritik kontrol noktalarını seçer:
    1. START ve END zorunlu eklenir.
    2. Belirgin rakım zirveleri (ELEVATION_PEAK) tespit edilip dedup edilir.
    3. Ardışık seçili noktalar arası büyük boşluklar dinamik step_km ile
       (INTERVAL) ve yüksek tırmanış/iniş geçişleriyle (ELEVATION_CHANGE) doldurulur.
    """
    if not points:
        raise ValueError("Rota noktaları boş olamaz.")
    if len(points) == 1:
        p = points[0]
        return [
            SampledPoint(
                index=0,
                lat=p.lat,
                lon=p.lon,
                elevation_m=p.elevation_m,
                cumulative_distance_km=p.cumulative_distance_km,
                cumulative_duration_sec=p.cumulative_duration_sec,
                reason=SampleReason.START,
                segment_km=0.0,
            )
        ]

    total_km = points[-1].cumulative_distance_km
    step_km = _clamp(total_km / float(target_points), min_step_km, max_step_km)
    min_gap_km = min(10.0, step_km * 0.6)

    # Aşama 1: Uç noktalar
    selected_map: dict[int, SampleReason] = {
        0: SampleReason.START,
        len(points) - 1: SampleReason.END,
    }

    # Aşama 2: Kritik rakım zirveleri + çakışma temizliği
    raw_peaks = _find_prominent_peaks(
        points,
        window_km=peak_window_km,
        min_prominence_m=min_prominence_m,
    )
    kept_peaks = _deduplicate_peaks(points, raw_peaks, min_gap_km=min_gap_km)
    for idx in kept_peaks:
        selected_map[idx] = SampleReason.ELEVATION_PEAK

    # Aşama 3: Boşluk doldurma (INTERVAL ve büyük rakım geçişleri)
    anchors = sorted(selected_map.keys())
    for a_idx, b_idx in zip(anchors[:-1], anchors[1:]):
        d_a = points[a_idx].cumulative_distance_km
        d_b = points[b_idx].cumulative_distance_km
        gap_km = d_b - d_a
        elev_diff = abs(points[b_idx].elevation_m - points[a_idx].elevation_m)

        if gap_km > step_km * 1.15:
            n_splits = max(2, math.ceil(gap_km / step_km))
            for k in range(1, n_splits):
                target_km = d_a + (gap_km * k / n_splits)
                cand_idx = _closest_point_index(points, a_idx, b_idx, target_km)
                if cand_idx not in selected_map:
                    # Önceki/sonraki sabit noktalara çok yakın düşmediğinden emin ol.
                    cand_d = points[cand_idx].cumulative_distance_km
                    if (cand_d - d_a) >= min_gap_km * 0.8 and (d_b - cand_d) >= min_gap_km * 0.8:
                        selected_map[cand_idx] = SampleReason.INTERVAL
        elif elev_diff >= elev_change_threshold_m and gap_km >= min_gap_km * 2.0:
            mid_km = (d_a + d_b) / 2.0
            cand_idx = _closest_point_index(points, a_idx, b_idx, mid_km)
            if cand_idx not in selected_map:
                selected_map[cand_idx] = SampleReason.ELEVATION_CHANGE

    # Her seçili noktanın temsil ettiği segment uzunluğunu (segment_km) hesapla.
    ordered_indices = sorted(selected_map.keys())
    sampled: list[SampledPoint] = []

    for pos, idx in enumerate(ordered_indices):
        p = points[idx]
        left_bound = (
            p.cumulative_distance_km
            if pos == 0
            else (points[ordered_indices[pos - 1]].cumulative_distance_km + p.cumulative_distance_km) / 2.0
        )
        right_bound = (
            p.cumulative_distance_km
            if pos == len(ordered_indices) - 1
            else (p.cumulative_distance_km + points[ordered_indices[pos + 1]].cumulative_distance_km) / 2.0
        )
        seg_km = max(1.0, right_bound - left_bound)
        sampled.append(
            SampledPoint(
                index=pos,
                lat=p.lat,
                lon=p.lon,
                elevation_m=p.elevation_m,
                cumulative_distance_km=p.cumulative_distance_km,
                cumulative_duration_sec=p.cumulative_duration_sec,
                reason=selected_map[idx],
                segment_km=seg_km,
            )
        )

    return sampled
