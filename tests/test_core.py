"""Çekirdek algoritma unit testleri (offline, deterministik)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from yol_durumu.kgm import (
    match_kgm_alerts_to_route,
    parse_closed_roads_html,
    parse_region_works_html,
)
from yol_durumu.models import (
    GeoPlace,
    HourlyWeather,
    KgmAlert,
    KgmAlertSeverity,
    KgmMatchScope,
    RoadRefAnchor,
    RoutePoint,
    SampledPoint,
    SampleReason,
)
from yol_durumu.planner import evaluate_all_departures
from yol_durumu.risk_engine import evaluate_weather_risk
from yol_durumu.routing import normalize_road_code
from yol_durumu.sampler import sample_route
from yol_durumu.weather import TR_TZ


def _make_weather(
    dt: datetime,
    *,
    temp_c: float = 15.0,
    dew_point_c: float = 5.0,
    precip_mm: float = 0.0,
    recent_precip_6h_mm: float = 0.0,
    snowfall_cm: float = 0.0,
    recent_snowfall_6h_cm: float = 0.0,
    snow_depth_m: float = 0.0,
    wind_speed_kmh: float = 10.0,
    wind_gust_kmh: float = 15.0,
    visibility_m: float = 10000.0,
    wmo_code: int = 0,
    is_day: bool = True,
) -> HourlyWeather:
    return HourlyWeather(
        time=dt,
        temp_c=temp_c,
        dew_point_c=dew_point_c,
        precip_mm=precip_mm,
        recent_precip_6h_mm=recent_precip_6h_mm,
        snowfall_cm=snowfall_cm,
        recent_snowfall_6h_cm=recent_snowfall_6h_cm,
        snow_depth_m=snow_depth_m,
        wind_speed_kmh=wind_speed_kmh,
        wind_gust_kmh=wind_gust_kmh,
        visibility_m=visibility_m,
        wmo_code=wmo_code,
        is_day=is_day,
    )


class TestSampler(unittest.TestCase):
    def test_detects_prominent_peak_and_deduplicates_close_peaks(self) -> None:
        # 200 km rota, her 2 km'de bir nokta (101 nokta)
        # 100. km'de 1500m ana zirve, 106. km'de 1420m ikincil yakın tepe,
        # 40. km'de 20m küçük gürültü tümseği.
        points: list[RoutePoint] = []
        for km in range(0, 202, 2):
            elev = 800.0
            if km == 40:
                elev = 820.0  # gürültü (prominence < 150)
            elif 80 <= km <= 120:
                # 100. km'de 1500m, 106. km'de 1420m ikincil tepe
                if km == 100:
                    elev = 1500.0
                elif km == 106:
                    elev = 1420.0
                elif km == 102 or km == 104:
                    elev = 1350.0
                else:
                    elev = 800.0 + max(0.0, 500.0 - abs(km - 100) * 25.0)

            points.append(
                RoutePoint(
                    lat=40.0 + km * 0.005,
                    lon=32.0,
                    elevation_m=elev,
                    cumulative_distance_km=float(km),
                    cumulative_duration_sec=km * 40.0,
                )
            )

        sampled = sample_route(points)
        peaks = [p for p in sampled if p.reason == SampleReason.ELEVATION_PEAK]

        self.assertEqual(len(peaks), 1)
        self.assertEqual(peaks[0].cumulative_distance_km, 100.0)
        self.assertEqual(peaks[0].elevation_m, 1500.0)
        self.assertEqual(sampled[0].reason, SampleReason.START)
        self.assertEqual(sampled[-1].reason, SampleReason.END)


class TestRiskEngine(unittest.TestCase):
    def test_freezing_rain_is_critical(self) -> None:
        dt = datetime(2026, 12, 16, 10, 0, tzinfo=TR_TZ)
        w = _make_weather(dt, temp_c=-0.5, precip_mm=2.0, wmo_code=66)
        rb = evaluate_weather_risk(w, elevation_m=1200.0)
        self.assertLessEqual(rb.point_score, 15)
        self.assertIn("DONAN_YAGMUR", rb.tags)

    def test_recent_rain_plus_freezing_detects_black_ice(self) -> None:
        dt = datetime(2026, 12, 16, 7, 0, tzinfo=TR_TZ)
        # Şu an yağış 0 ama son 6 saatte 2 mm yağmur yağmış ve sıcaklık 0 °C
        w = _make_weather(dt, temp_c=0.0, precip_mm=0.0, recent_precip_6h_mm=2.0, is_day=False)
        rb = evaluate_weather_risk(w, elevation_m=1100.0)
        self.assertIn("GIZLI_BUZLANMA", rb.tags)
        self.assertLessEqual(rb.point_score, 20)

    def test_night_multiplier_only_amplifies_existing_risk(self) -> None:
        dt = datetime(2026, 12, 16, 22, 0, tzinfo=TR_TZ)
        clear_night = _make_weather(dt, is_day=False)
        rb_clear = evaluate_weather_risk(clear_night, elevation_m=800.0)
        self.assertEqual(rb_clear.point_score, 100)
        self.assertEqual(rb_clear.night_multiplier, 1.0)

        fog_day = _make_weather(dt, visibility_m=300.0, is_day=True)
        fog_night = _make_weather(dt, visibility_m=300.0, is_day=False)
        rb_day = evaluate_weather_risk(fog_day, elevation_m=800.0)
        rb_night = evaluate_weather_risk(fog_night, elevation_m=800.0)
        self.assertGreater(rb_day.point_score, rb_night.point_score)
        self.assertEqual(rb_night.night_multiplier, 1.15)


class TestPlanner(unittest.TestCase):
    def test_hard_cap_and_stability_ranking(self) -> None:
        origin = GeoPlace(name="Ankara", lat=39.9, lon=32.8)
        dest = GeoPlace(name="İstanbul", lat=41.0, lon=29.0)
        sampled = [
            SampledPoint(0, 39.9, 32.8, 850.0, 0.0, 0.0, SampleReason.START, segment_km=150.0),
            SampledPoint(1, 40.7, 31.4, 1450.0, 200.0, 7200.0, SampleReason.ELEVATION_PEAK, segment_km=100.0),
            SampledPoint(2, 41.0, 29.0, 100.0, 450.0, 14400.0, SampleReason.END, segment_km=200.0),
        ]

        start = datetime(2026, 12, 16, 6, 0, tzinfo=TR_TZ)
        weather_by_point: dict[int, dict[datetime, HourlyWeather]] = {0: {}, 1: {}, 2: {}}

        # 48 saat boyunca temel temiz hava doldur
        for h in range(0, 60):
            t = start + timedelta(hours=h)
            for idx in (0, 1, 2):
                weather_by_point[idx][t] = _make_weather(t, temp_c=12.0, is_day=True)

        # Senaryo 1 (Hard cap): 16 Aralık 08:00 çıkış -> 10:00'da 1. noktada donan yağmur!
        # Diğer iki nokta (350 km) tamamen 100 puan olsa bile overall <= 35 olmalı.
        weather_by_point[1][datetime(2026, 12, 16, 10, 0, tzinfo=TR_TZ)] = _make_weather(
            datetime(2026, 12, 16, 10, 0, tzinfo=TR_TZ),
            temp_c=-1.0,
            precip_mm=3.0,
            wmo_code=67,
        )

        res = evaluate_all_departures(
            origin=origin,
            destination=dest,
            total_distance_km=450.0,
            total_duration_sec=14400.0,
            max_elevation_m=1450.0,
            sampled_points=sampled,
            weather_by_point=weather_by_point,
            start_time=start,
            days=2,
        )

        dep_8 = next(e for e in res.all_evaluations if e.departure_time == datetime(2026, 12, 16, 8, 0, tzinfo=TR_TZ))
        self.assertTrue(dep_8.hard_capped)
        self.assertLessEqual(dep_8.overall_score, 35)

    def test_stability_prefers_wide_safe_window_over_narrow_gap(self) -> None:
        origin = GeoPlace(name="A", lat=39.9, lon=32.8)
        dest = GeoPlace(name="B", lat=40.5, lon=32.8)
        sampled = [
            SampledPoint(0, 39.9, 32.8, 900.0, 0.0, 0.0, SampleReason.START, segment_km=50.0),
            SampledPoint(1, 40.5, 32.8, 900.0, 100.0, 3600.0, SampleReason.END, segment_km=50.0),
        ]
        start = datetime(2026, 12, 16, 6, 0, tzinfo=TR_TZ)
        weather_by_point: dict[int, dict[datetime, HourlyWeather]] = {0: {}, 1: {}}

        for h in range(0, 30):
            t = start + timedelta(hours=h)
            for idx in (0, 1):
                # Varsayılan: hafif yağmurlu (skor ~88 civarı stabil)
                weather_by_point[idx][t] = _make_weather(t, temp_c=10.0, precip_mm=0.8)

        # 09:00 ve 11:00 saatlerinde ağır fırtına/kar koy, ama 10:00 tamamen güneşli olsun!
        # 10:00 çıkış -> 11:00'de varışta etkilenmemesi için p0/p1 sürelerini tam 0 sn gibi düşünelim:
        # Daha net test için 10:00 çıkış (t=10 ve t=11 temiz), ama 09:00 çıkış (t=9 fırtına) ve 11:00 çıkış (t=12 fırtına) kötü olsun.
        for bad_h in (9, 12):
            t_bad = datetime(2026, 12, 16, bad_h, 0, tzinfo=TR_TZ)
            for idx in (0, 1):
                weather_by_point[idx][t_bad] = _make_weather(t_bad, temp_c=-2.0, precip_mm=2.0, wmo_code=67)
        for clear_h in (10, 11):
            t_clear = datetime(2026, 12, 16, clear_h, 0, tzinfo=TR_TZ)
            for idx in (0, 1):
                weather_by_point[idx][t_clear] = _make_weather(t_clear, temp_c=15.0, precip_mm=0.0)

        res = evaluate_all_departures(
            origin=origin,
            destination=dest,
            total_distance_km=100.0,
            total_duration_sec=3600.0,
            max_elevation_m=900.0,
            sampled_points=sampled,
            weather_by_point=weather_by_point,
            start_time=start,
            days=1,
        )

        # 10:00'ın ham skoru 100 ama etrafı (09:00 ve 11:00) çok kötü (<=35) -> rank_score düşük!
        # 15:00'ın ham skoru ~88 ama etrafı stabil ~88 -> rank_score yüksek!
        dep_10 = next(e for e in res.all_evaluations if e.departure_time.hour == 10)
        dep_15 = next(e for e in res.all_evaluations if e.departure_time.hour == 15)
        self.assertGreater(dep_10.overall_score, dep_15.overall_score)
        self.assertGreater(dep_15.rank_score, dep_10.rank_score)


class TestKgm(unittest.TestCase):
    def test_road_code_normalization(self) -> None:
        self.assertEqual(normalize_road_code("750-03"), "D750")
        self.assertEqual(normalize_road_code("D-200"), "D200")
        self.assertEqual(normalize_road_code("010-17"), "D010")
        self.assertEqual(normalize_road_code("O4"), "O-4")
        self.assertEqual(normalize_road_code("O-04"), "O-4")
        self.assertEqual(normalize_road_code("54-52"), "54-52")

    def test_parsers_extract_structured_rows(self) -> None:
        closed_html = """
        <table>
          <tr><td>1</td><td>16</td><td>ERZİNCAN (164. Şube)</td><td>24-01</td><td>D</td>
              <td>ERZİNCAN - GÜMÜŞHANE İL SN.</td><td>Kar ve Tipi</td><td>10</td><td>22</td>
              <td>07.12.2026</td><td>08:30:00</td><td>15.12.2026 12:00</td><td>Kar nedeniyle kapalı</td></tr>
        </table>
        """
        closed = parse_closed_roads_html(closed_html)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].road_code, "24-01")
        self.assertEqual(closed[0].region_no, 16)
        self.assertEqual(closed[0].km_range, "10-22 km")

        works_html = """
        <table>
          <tr><td>200-14</td><td>Ankara-Kırıkkale yolunun 28-29.km.leri arasında yapım çalışması vardır.</td>
              <td>01.10.2026</td><td>15.12.2026 13:00</td></tr>
        </table>
        """
        works = parse_region_works_html(works_html, region_no=4)
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].road_code, "D200")
        self.assertEqual(works[0].km_range, "28-29 km")

    def test_corridor_matching_filters_off_route_and_turkish_word_boundary(self) -> None:
        # Ankara -> Bolu -> İstanbul basitleştirilmiş rota
        sampled = [
            SampledPoint(0, 39.92, 32.85, 850.0, 0.0, 0.0, SampleReason.START, 100.0),
            SampledPoint(1, 40.73, 31.60, 1450.0, 180.0, 7200.0, SampleReason.ELEVATION_PEAK, 150.0),
            SampledPoint(2, 41.00, 28.98, 50.0, 440.0, 16000.0, SampleReason.END, 190.0),
        ]
        anchors = [
            RoadRefAnchor(code="O-4", lat=40.73, lon=31.60, km=180.0, total_km_on_route=360.0, road_name="Anadolu Otoyolu"),
            RoadRefAnchor(code="D750", lat=40.20, lon=32.60, km=40.0, total_km_on_route=20.0),
        ]

        # 1) Afyon kaydı içinde 'bölümü' kelimesi geçiyor -> 'Bolu' ile eşleşmemeli!
        afyon_closed = KgmAlert(
            id="c1", severity=KgmAlertSeverity.CLOSED, scope=KgmMatchScope.CORRIDOR,
            source="TRAFIGE_KAPALI", road_code="03-54", kk_no="03-54", region_no=3,
            branch="AFYON (31. Şube)", road_name="AFYONKARAHİSAR - ŞUHUT",
            reason="Kar ve Tipi", km_range="5-20 km",
            description="Sandıklı Şuhut yolunun il sınırına kadar ki bölümü kapalıdır.",
            updated_at="15.12.2026",
        )
        # 2) D750 ama 'Ankara - Konya yolu' -> Konya rotada yok -> elenmeli!
        konya_work = KgmAlert(
            id="w1", severity=KgmAlertSeverity.ROADWORK, scope=KgmMatchScope.DIRECT,
            source="BOLGE_CALISMA", road_code="D750", kk_no="750-08", region_no=4,
            branch="KGM 4. Bölge", road_name="Ankara - Konya yolu",
            reason="Yol Çalışması", km_range="49-51 km",
            description="Ankara - Konya yolunun 49-51. km arası yapım çalışması.",
            updated_at="15.12.2026",
        )
        # 3) O-4 üzerinde gerçek kapalı yol -> DIRECT / CLOSED olmalı!
        o4_closed = KgmAlert(
            id="c2", severity=KgmAlertSeverity.CLOSED, scope=KgmMatchScope.CORRIDOR,
            source="TRAFIGE_KAPALI", road_code="O-4", kk_no="O-4", region_no=4,
            branch="BOLU (41. Şube)", road_name="ANADOLU OTOYOLU BOLU DAĞI",
            reason="Heyelan", km_range="110-115 km",
            description="Bolu Dağı Tüneli İstanbul yönü heyelan çalışması nedeniyle kapalı.",
            updated_at="15.12.2026",
        )

        summary = match_kgm_alerts_to_route(
            sampled_points=sampled,
            road_anchors=anchors,
            road_names=["Anadolu Otoyolu"],
            closed_alerts=[afyon_closed, o4_closed],
            bulletin_alerts=[],
            region_work_alerts=[konya_work],
        )

        self.assertEqual(summary.direct_closed_count, 1)
        self.assertEqual(summary.direct_roadwork_count, 0)
        self.assertEqual(summary.corridor_closed_count, 0)
        self.assertEqual(summary.alerts[0].id, "c2")
        self.assertEqual(summary.alerts[0].scope, KgmMatchScope.DIRECT)


if __name__ == "__main__":
    unittest.main()
