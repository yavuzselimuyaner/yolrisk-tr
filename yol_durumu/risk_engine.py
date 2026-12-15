"""5 alt risk bileşenli, Noisy-OR birleşimli sürüş riski motoru."""

from __future__ import annotations

from typing import Sequence

from .models import HourlyWeather, RiskBreakdown

FREEZING_PRECIP_LIGHT = {56, 66}
FREEZING_PRECIP_HEAVY = {57, 67}
FOG_CODES = {45}
RIME_FOG_CODES = {48}
THUNDER_CODES = {95}
HAIL_CODES = {96, 99}


def _piecewise_linear(x: float, points: Sequence[tuple[float, float]]) -> float:
    """
    Sıralı (x_i, y_i) kırılım noktaları arasında pürüzsüz parçalı lineer interpolasyon.
    x değerleri artan sırada olmalıdır.
    """
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points[:-1], points[1:]):
        if x0 <= x <= x1:
            if x1 == x0:
                return y1
            t = (x - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return points[-1][1]


def compute_ice_risk(w: HourlyWeather) -> tuple[float, list[str], list[str]]:
    """
    Buzlanma riski (0..100):
    1) Donan yağmur / çisenti (WMO 56, 57, 66, 67)
    2) Islak asfaltın donması (mevcut veya son 6 saatlik yağış + sıcaklık <= 2 °C)
    3) Yağışsız gizli buzlanma / kırağı (düşük sıcaklık + yüksek nem / düşük çiğ noktası farkı)
    4) Kırağılı sis (WMO 48) ve yerde donmuş eski kar
    """
    tags: list[str] = []
    reasons: list[str] = []
    risk = 0.0

    # 1. Donan yağmur (cam gibi buz - en tehlikeli olay)
    if w.wmo_code in FREEZING_PRECIP_HEAVY:
        risk = max(risk, 98.0)
        tags.append("DONAN_YAGMUR")
        reasons.append(f"Yoğun donan yağmur ({w.temp_c:.1f}°C)")
    elif w.wmo_code in FREEZING_PRECIP_LIGHT:
        risk = max(risk, 92.0)
        tags.append("DONAN_YAGMUR")
        reasons.append(f"Donan yağmur/çisenti ({w.temp_c:.1f}°C)")

    # 2. Taze ıslak yolun donması (aktif yağış, son 6 saat yağış veya taze kar + sıcaklık <= 2 °C)
    # Not: Arazide günlerdir duran eski snow_depth burada değil, aşağıda daha gerçekçi ağırlıkla işlenir.
    wet_surface = (
        w.precip_mm >= 0.1
        or w.recent_precip_6h_mm >= 0.2
        or w.snowfall_cm >= 0.1
        or w.recent_snowfall_6h_cm >= 0.3
    )
    if wet_surface and w.temp_c <= 2.0:
        wet_risk = _piecewise_linear(
            -w.temp_c,
            [(-2.0, 25.0), (-1.5, 50.0), (-0.5, 72.0), (0.0, 82.0), (2.0, 92.0), (5.0, 95.0)],
        )
        if not w.is_day:
            wet_risk = min(96.0, wet_risk + 8.0)
        if wet_risk > risk:
            risk = wet_risk
        if "BUZLANMA" not in tags and "DONAN_YAGMUR" not in tags:
            if w.precip_mm < 0.1 and (w.recent_precip_6h_mm >= 0.2 or w.recent_snowfall_6h_cm >= 0.3):
                tags.append("GIZLI_BUZLANMA")
                reasons.append(
                    f"Islak zemin donma riski ({w.temp_c:.1f}°C, son 6s yağış {w.recent_precip_6h_mm:.1f} mm)"
                )
            else:
                tags.append("BUZLANMA")
                reasons.append(f"Yol yüzeyinde buzlanma riski ({w.temp_c:.1f}°C)")

    # 3. Kırağılı sis (WMO 48)
    if w.wmo_code in RIME_FOG_CODES:
        risk = max(risk, 62.0)
        if "GIZLI_BUZLANMA" not in tags and "BUZLANMA" not in tags:
            tags.append("GIZLI_BUZLANMA")
            reasons.append(f"Kırağılı sis kaynaklı gizli buzlanma ({w.temp_c:.1f}°C)")

    # 4. Yağışsız gizli buzlanma / kırağı (yüksek nem + soğuk asfalt)
    dew_spread = max(0.0, w.temp_c - w.dew_point_c)
    if w.temp_c <= 2.0 and dew_spread <= 1.8:
        temp_factor = _piecewise_linear(-w.temp_c, [(-2.0, 0.45), (-1.0, 0.7), (0.0, 1.0), (2.0, 1.0)])
        hum_factor = _piecewise_linear(-dew_spread, [(-1.8, 0.35), (-1.0, 0.75), (-0.4, 1.0), (0.0, 1.0)])
        frost_risk = 62.0 * temp_factor * hum_factor
        if not w.is_day:
            frost_risk = min(72.0, frost_risk + 6.0)
        if frost_risk > risk:
            risk = frost_risk
        if frost_risk >= 35.0 and not tags:
            tags.append("GIZLI_BUZLANMA")
            reasons.append(
                f"Gizli buzlanma / kırağı riski ({w.temp_c:.1f}°C, çiğ farkı {dew_spread:.1f}°C)"
            )

    # 5. Çevrede eski kar örtüsü + donma/erime-donma (otoyol kürünmüş olabilir, gölge/viyadükte lokal buzlanma)
    if w.snow_depth_m >= 0.03 and w.temp_c <= 1.5:
        if -1.5 <= w.temp_c <= 1.5 and not w.is_day:
            # Gündüz eriyen kenar kar sularının gece/sabah donması
            residual_risk = 42.0
            label = f"Erime-donma lokal buzlanma riski ({w.temp_c:.1f}°C, çevre kar {w.snow_depth_m*100:.0f} cm)"
        elif w.temp_c <= -1.0:
            residual_risk = _piecewise_linear(w.snow_depth_m, [(0.03, 22.0), (0.15, 32.0), (0.40, 44.0)])
            label = f"Soğuk zemin / gölge kesimde buzlanma dikkati ({w.temp_c:.1f}°C)"
        else:
            residual_risk = 18.0
            label = ""
        if residual_risk > risk:
            risk = residual_risk
        if residual_risk >= 28.0 and not tags and label:
            tags.append("LOKAL_BUZLANMA")
            reasons.append(label)

    return min(100.0, risk), tags, reasons


def compute_snow_risk(w: HourlyWeather, elevation_m: float) -> tuple[float, list[str], list[str]]:
    """Aktif kar yağışı, son 6 saat taze kar birikimi ve tipi riski (0..100)."""
    tags: list[str] = []
    reasons: list[str] = []

    fall_risk = _piecewise_linear(
        w.snowfall_cm,
        [(0.0, 0.0), (0.05, 18.0), (0.3, 36.0), (1.0, 60.0), (2.0, 78.0), (4.0, 94.0)],
    )
    # Son 6 saatte yağan taze kar (kar yeni durmuş olsa bile yol henüz temizlenmemiş olabilir)
    recent_snow_risk = _piecewise_linear(
        w.recent_snowfall_6h_cm,
        [(0.0, 0.0), (0.5, 16.0), (2.0, 38.0), (5.0, 62.0), (10.0, 80.0)],
    )
    # Arazideki eski kar örtüsü tek başına otoyolu kapatmaz; yalnızca düşük bağlam uyarısı verir.
    ambient_depth_risk = 0.0
    if w.temp_c <= 2.5 and w.snow_depth_m >= 0.10:
        ambient_depth_risk = _piecewise_linear(
            w.snow_depth_m,
            [(0.10, 8.0), (0.30, 16.0), (0.60, 24.0)],
        )
        if elevation_m >= 1400.0:
            ambient_depth_risk = min(28.0, ambient_depth_risk * 1.15)

    risk = max(fall_risk, recent_snow_risk, ambient_depth_risk)

    # Tipi etkileşimi: aktif kar + kuvvetli rüzgar hamlesi
    blizzard = w.snowfall_cm >= 0.25 and w.wind_gust_kmh >= 45.0
    if blizzard:
        risk = min(98.0, risk + 18.0)
        tags.append("TIPI")
        reasons.append(f"Tipi riski (kar {w.snowfall_cm:.1f} cm/s + rüzgar {w.wind_gust_kmh:.0f} km/s)")
    elif w.snowfall_cm >= 1.5:
        tags.append("YOGUN_KAR")
        reasons.append(f"Yoğun kar yağışı ({w.snowfall_cm:.1f} cm/s)")
    elif w.snowfall_cm >= 0.1:
        tags.append("KAR")
        reasons.append(f"Kar yağışı ({w.snowfall_cm:.1f} cm/s)")
    elif w.recent_snowfall_6h_cm >= 1.0:
        tags.append("TAZE_KAR")
        reasons.append(f"Son 6 saatte taze kar ({w.recent_snowfall_6h_cm:.1f} cm)")
    elif ambient_depth_risk >= 12.0:
        tags.append("CEVRE_KAR")
        reasons.append(f"Yüksek kesimde çevre kar örtüsü ({w.snow_depth_m*100:.0f} cm)")

    return min(100.0, risk), tags, reasons


def compute_visibility_risk(w: HourlyWeather) -> tuple[float, list[str], list[str]]:
    """Sis ve düşük görüş mesafesi riski (0..100)."""
    tags: list[str] = []
    reasons: list[str] = []

    # Görüş azaldıkça risk artar; negatif x ile artan breakpoint kullanıyoruz.
    risk = _piecewise_linear(
        -w.visibility_m,
        [(-5000.0, 0.0), (-2000.0, 12.0), (-1000.0, 28.0), (-500.0, 50.0), (-200.0, 78.0), (-80.0, 94.0)],
    )

    if w.wmo_code in RIME_FOG_CODES:
        risk = max(risk, 60.0)
    elif w.wmo_code in FOG_CODES:
        risk = max(risk, 45.0)

    if risk >= 50.0:
        tags.append("YOGUN_SIS")
        if w.visibility_m < 5000.0:
            reasons.append(f"Yoğun sis (görüş ~{int(w.visibility_m)} m)")
        else:
            reasons.append("Yerel yoğun sis / kırağılı sis uyarısı")
    elif risk >= 25.0:
        tags.append("SIS")
        if w.visibility_m < 5000.0:
            reasons.append(f"Sis / düşük görüş (~{int(w.visibility_m)} m)")
        else:
            reasons.append("Yerel sis ihtimali")

    return min(100.0, risk), tags, reasons


def compute_rain_risk(w: HourlyWeather) -> tuple[float, list[str], list[str]]:
    """Yağmur, sağanak ve aquaplaning (su yastığı) riski (0..100)."""
    tags: list[str] = []
    reasons: list[str] = []

    risk = 0.0
    if w.snowfall_cm < 0.05 and w.temp_c > 1.0:
        risk = _piecewise_linear(
            w.precip_mm,
            [(0.0, 0.0), (0.2, 5.0), (1.0, 15.0), (4.0, 36.0), (8.0, 58.0), (15.0, 82.0), (25.0, 92.0)],
        )

    if w.wmo_code in HAIL_CODES:
        risk = max(risk, 86.0)
        tags.append("DOLU_FIRTINA")
        reasons.append("Dolu / şiddetli fırtına")
    elif w.wmo_code in THUNDER_CODES:
        risk = max(risk, 65.0)
        tags.append("GOK_GURULTULU")
        reasons.append(f"Gök gürültülü sağanak ({w.precip_mm:.1f} mm/s)")
    elif risk >= 45.0:
        tags.append("SAGANAK")
        reasons.append(f"Kuvvetli sağanak ({w.precip_mm:.1f} mm/s)")
    elif risk >= 20.0:
        tags.append("YAGMUR")
        reasons.append(f"Yağmur ({w.precip_mm:.1f} mm/s)")

    return min(100.0, risk), tags, reasons


def compute_wind_risk(w: HourlyWeather, elevation_m: float) -> tuple[float, list[str], list[str]]:
    """Yan rüzgar ve ani hamle (gust) riski (0..100)."""
    tags: list[str] = []
    reasons: list[str] = []

    risk = _piecewise_linear(
        w.wind_gust_kmh,
        [(30.0, 0.0), (40.0, 12.0), (55.0, 32.0), (70.0, 58.0), (85.0, 80.0), (100.0, 95.0)],
    )
    # Yüksek geçit / viyadüklerde açık rüzgar etkisi daha sert hissedilir.
    if elevation_m >= 1200.0 and w.wind_gust_kmh >= 45.0:
        risk = min(96.0, risk + 6.0)

    if risk >= 55.0:
        tags.append("FIRTINA")
        reasons.append(f"Şiddetli rüzgar hamlesi ({w.wind_gust_kmh:.0f} km/s)")
    elif risk >= 28.0:
        tags.append("YAN_RUZGAR")
        reasons.append(f"Kuvvetli yan rüzgar ({w.wind_gust_kmh:.0f} km/s)")

    return min(100.0, risk), tags, reasons


def evaluate_weather_risk(w: HourlyWeather, elevation_m: float) -> RiskBreakdown:
    """
    5 alt riski Noisy-OR ile birleştirir ve varsa gece çarpanını (×1.15) uygular.
    Çıktı: 0 (çok tehlikeli) .. 100 (ideal sürüş)
    """
    ice, t_ice, r_ice = compute_ice_risk(w)
    snow, t_snow, r_snow = compute_snow_risk(w, elevation_m)
    vis, t_vis, r_vis = compute_visibility_risk(w)
    rain, t_rain, r_rain = compute_rain_risk(w)
    wind, t_wind, r_wind = compute_wind_risk(w, elevation_m)

    safe_prob = 1.0
    for r in (ice, snow, vis, rain, wind):
        safe_prob *= 1.0 - (r / 100.0)

    combined = 1.0 - safe_prob

    # Açık havada gece ceza yemez; yalnızca aktif risk varken tehlikeyi büyütür.
    night_mult = 1.15 if (not w.is_day and combined > 0.05) else 1.0
    final_risk = min(0.99, combined * night_mult)
    point_score = max(0, min(100, round((1.0 - final_risk) * 100.0)))

    tags = t_ice + t_snow + t_vis + t_rain + t_wind
    reasons = r_ice + r_snow + r_vis + r_rain + r_wind

    return RiskBreakdown(
        ice=round(ice, 1),
        snow=round(snow, 1),
        visibility=round(vis, 1),
        rain=round(rain, 1),
        wind=round(wind, 1),
        night_multiplier=night_mult,
        combined_risk=round(final_risk * 100.0, 1),
        point_score=point_score,
        tags=tags,
        reasons_tr=reasons,
    )
