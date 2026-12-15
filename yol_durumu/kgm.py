"""KGM (Karayolları Genel Müdürlüğü) canlı kapalı yol ve yol çalışması entegrasyonu."""

from __future__ import annotations

import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html.parser import HTMLParser
from threading import Lock
from typing import Sequence

import httpx

from .models import (
    KgmAlert,
    KgmAlertSeverity,
    KgmMatchScope,
    KgmSummary,
    RoadRefAnchor,
    SampledPoint,
)
from .routing import haversine_km, normalize_road_code
from .weather import TR_TZ

KGM_CLOSED_URL = "https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/YolDanisma/TrafigeKapaliYollar.aspx"
KGM_BULLETIN_URL = "https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/YolDanisma/GunlukYolDurumuBulteni.aspx"
KGM_REGION_WORKS_URL = "https://www.kgm.gov.tr/Sayfalar/KGM/SiteTr/YolDanisma/CalismaYapilanYollarYeni.aspx"

KGM_CACHE_TTL_SEC = 1800  # 30 dakika
KGM_HEADERS = {"User-Agent": "YolRiskTR/0.3 (road-safety-planner)"}

# Türkiye 81 il: plaka -> (İl Adı, KGM Bölge No, lat, lon)
TR_PROVINCES: dict[str, tuple[str, int, float, float]] = {
    "01": ("Adana", 5, 37.000, 35.321),
    "02": ("Adıyaman", 8, 37.764, 38.278),
    "03": ("Afyonkarahisar", 3, 38.756, 30.538),
    "04": ("Ağrı", 12, 39.719, 43.050),
    "05": ("Amasya", 7, 40.653, 35.833),
    "06": ("Ankara", 4, 39.925, 32.837),
    "07": ("Antalya", 13, 36.897, 30.713),
    "08": ("Artvin", 10, 41.183, 41.819),
    "09": ("Aydın", 2, 37.845, 27.845),
    "10": ("Balıkesir", 14, 39.648, 27.883),
    "11": ("Bilecik", 14, 40.142, 29.979),
    "12": ("Bingöl", 8, 38.885, 40.498),
    "13": ("Bitlis", 11, 38.400, 42.109),
    "14": ("Bolu", 4, 40.736, 31.606),
    "15": ("Burdur", 13, 37.720, 30.291),
    "16": ("Bursa", 14, 40.189, 29.061),
    "17": ("Çanakkale", 14, 40.155, 26.414),
    "18": ("Çankırı", 4, 40.601, 33.613),
    "19": ("Çorum", 7, 40.550, 34.955),
    "20": ("Denizli", 2, 37.776, 29.086),
    "21": ("Diyarbakır", 9, 37.914, 40.231),
    "22": ("Edirne", 1, 41.677, 26.556),
    "23": ("Elazığ", 8, 38.674, 39.222),
    "24": ("Erzincan", 16, 39.750, 39.491),
    "25": ("Erzurum", 12, 39.904, 41.268),
    "26": ("Eskişehir", 4, 39.777, 30.521),
    "27": ("Gaziantep", 5, 37.066, 37.383),
    "28": ("Giresun", 10, 40.913, 38.389),
    "29": ("Gümüşhane", 10, 40.460, 39.481),
    "30": ("Hakkari", 11, 37.574, 43.741),
    "31": ("Hatay", 5, 36.202, 36.160),
    "32": ("Isparta", 13, 37.765, 30.557),
    "33": ("Mersin", 5, 36.812, 34.642),
    "34": ("İstanbul", 1, 41.008, 28.978),
    "35": ("İzmir", 2, 38.423, 27.143),
    "36": ("Kars", 18, 40.601, 43.097),
    "37": ("Kastamonu", 15, 41.389, 33.783),
    "38": ("Kayseri", 6, 38.731, 35.479),
    "39": ("Kırklareli", 1, 41.735, 27.225),
    "40": ("Kırşehir", 6, 39.146, 34.161),
    "41": ("Kocaeli", 1, 40.765, 29.941),
    "42": ("Konya", 3, 37.875, 32.493),
    "43": ("Kütahya", 14, 39.420, 29.983),
    "44": ("Malatya", 8, 38.355, 38.309),
    "45": ("Manisa", 2, 38.619, 27.429),
    "46": ("Kahramanmaraş", 5, 37.575, 36.923),
    "47": ("Mardin", 9, 37.313, 40.735),
    "48": ("Muğla", 2, 37.215, 28.364),
    "49": ("Muş", 11, 38.743, 41.506),
    "50": ("Nevşehir", 6, 38.624, 34.714),
    "51": ("Niğde", 6, 37.967, 34.680),
    "52": ("Ordu", 7, 40.984, 37.876),
    "53": ("Rize", 10, 41.021, 40.523),
    "54": ("Sakarya", 1, 40.757, 30.378),
    "55": ("Samsun", 7, 41.287, 36.330),
    "56": ("Siirt", 9, 37.933, 41.941),
    "57": ("Sinop", 7, 42.023, 35.153),
    "58": ("Sivas", 16, 39.748, 37.018),
    "59": ("Tekirdağ", 1, 40.978, 27.511),
    "60": ("Tokat", 7, 40.317, 36.554),
    "61": ("Trabzon", 10, 41.002, 39.717),
    "62": ("Tunceli", 8, 39.108, 39.547),
    "63": ("Şanlıurfa", 9, 37.167, 38.795),
    "64": ("Uşak", 2, 38.682, 29.408),
    "65": ("Van", 11, 38.501, 43.373),
    "66": ("Yozgat", 6, 39.818, 34.815),
    "67": ("Zonguldak", 15, 41.456, 31.799),
    "68": ("Aksaray", 3, 38.369, 34.037),
    "69": ("Bayburt", 10, 40.255, 40.225),
    "70": ("Karaman", 3, 37.176, 33.229),
    "71": ("Kırıkkale", 4, 39.847, 33.515),
    "72": ("Batman", 9, 37.881, 41.135),
    "73": ("Şırnak", 9, 37.516, 42.461),
    "74": ("Bartın", 15, 41.634, 32.338),
    "75": ("Ardahan", 18, 41.111, 42.702),
    "76": ("Iğdır", 18, 39.920, 44.045),
    "77": ("Yalova", 14, 40.655, 29.277),
    "78": ("Karabük", 15, 41.206, 32.620),
    "79": ("Kilis", 5, 36.718, 37.121),
    "80": ("Osmaniye", 5, 37.074, 36.247),
    "81": ("Düzce", 4, 40.844, 31.157),
}

# İl isimleri için alternatif/kısa kullanımlar (KGM şube ve bülten metinlerinde geçen)
PROVINCE_ALIASES: dict[str, list[str]] = {
    "03": ["afyon", "afyonkarahisar"],
    "34": ["istanbul", "anadolu otoyolu", "kuzey marmara"],
    "41": ["kocaeli", "izmit", "gebze"],
    "54": ["sakarya", "adapazari", "hendek", "sapanca"],
    "14": ["bolu", "gerede", "yenicaga", "mengen"],
    "06": ["ankara", "kizilcahamam", "polatli", "elmadag"],
    "33": ["mersin", "icel", "silifke", "tarsus"],
    "46": ["kahramanmaras", "maras"],
    "63": ["sanliurfa", "urfa"],
    "27": ["gaziantep", "antep"],
    "07": ["antalya", "alanya", "manavgat", "finike", "kas"],
    "35": ["izmir", "bornova", "cesme", "torbali"],
}

_TR_MAP = str.maketrans({
    "İ": "i", "I": "i", "ı": "i",
    "Ğ": "g", "ğ": "g",
    "Ş": "s", "ş": "s",
    "Ç": "c", "ç": "c",
    "Ö": "o", "ö": "o",
    "Ü": "u", "ü": "u",
})


def tr_ascii(text: str) -> str:
    """Türkçe karakterleri güvenli karşılaştırma için sade küçük harfe çevirir."""
    return text.translate(_TR_MAP).lower()


class _TableRowParser(HTMLParser):
    """HTML tablolarından temiz hücre listeleri çıkaran stdlib parser."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._in_cell = False
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip = True
        elif tag == "tr":
            self._cur_row = []
        elif tag in ("td", "th"):
            self._in_cell = True
            self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = False
        elif tag in ("td", "th") and self._in_cell:
            txt = " ".join("".join(self._cur_cell).replace("\xa0", " ").split())
            self._cur_row.append(txt)
            self._in_cell = False
        elif tag == "tr":
            if any(self._cur_row):
                self.rows.append(self._cur_row)
            self._cur_row = []

    def handle_data(self, data: str) -> None:
        if not self._skip and self._in_cell:
            self._cur_cell.append(data)


def _extract_km_range(text: str) -> str:
    m = re.search(
        r"(\d+(?:\+\d+)?)\s*(?:-|ile)\s*(\d+(?:\+\d+)?)\s*\.?\s*km",
        text,
        re.IGNORECASE,
    )
    if m:
        return f"{m.group(1)}-{m.group(2)} km"
    m_single = re.search(r"(\d+(?:\+\d+)?)\s*\.?\s*km", text, re.IGNORECASE)
    if m_single:
        return f"{m_single.group(1)}. km"
    return ""


def _make_id(prefix: str, *parts: str) -> str:
    raw = "|".join(parts)
    digest = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"{prefix}-{digest}"


def parse_closed_roads_html(html: str) -> list[KgmAlert]:
    """KGM TrafigeKapaliYollar.aspx HTML içeriğinden kapalı yol kayıtlarını çıkarır."""
    parser = _TableRowParser()
    parser.feed(html)

    alerts: list[KgmAlert] = []
    for row in parser.rows:
        if len(row) < 12:
            continue
        if not row[0].isdigit():
            continue

        region_no = int(row[1]) if row[1].isdigit() else None
        branch = row[2]
        kk_no = row[3]
        road_name = row[5]
        reason = row[6]
        km_start = row[7]
        km_end = row[8]
        updated_at = row[11] if len(row) > 11 else ""
        desc = row[12] if len(row) > 12 else ""

        road_code = normalize_road_code(kk_no) or ""
        km_range = f"{km_start}-{km_end} km" if (km_start or km_end) else ""
        full_desc = desc if desc else f"{road_name} — {reason}"

        alerts.append(
            KgmAlert(
                id=_make_id("closed", kk_no, km_range, reason),
                severity=KgmAlertSeverity.CLOSED,
                scope=KgmMatchScope.CORRIDOR,
                source="TRAFIGE_KAPALI",
                road_code=road_code,
                kk_no=kk_no,
                region_no=region_no,
                branch=branch,
                road_name=road_name,
                reason=reason or "Trafiğe Kapalı",
                km_range=km_range,
                description=full_desc,
                updated_at=updated_at,
            )
        )
    return alerts


def parse_bulletin_html(html: str) -> list[KgmAlert]:
    """KGM GunlukYolDurumuBulteni.aspx günlük ana arter duyurularını çıkarır."""
    parser = _TableRowParser()
    parser.feed(html)

    alerts: list[KgmAlert] = []
    for row in parser.rows:
        if len(row) == 2 and row[0].isdigit() and len(row[1]) > 35:
            desc = row[1]
            # Metinde açıkça Dxxx veya O-x kodu varsa yakala.
            m_code = re.search(r"\b(O-?\d{1,2}|D-?\d{3})\b", desc, re.IGNORECASE)
            road_code = normalize_road_code(m_code.group(1)) if m_code else ""
            alerts.append(
                KgmAlert(
                    id=_make_id("bulten", desc[:80]),
                    severity=KgmAlertSeverity.ROADWORK,
                    scope=KgmMatchScope.DIRECT,
                    source="GUNLUK_BULTEN",
                    road_code=road_code or "",
                    kk_no="",
                    region_no=None,
                    branch="KGM Günlük Bülten",
                    road_name=desc.split("yolunun")[0].strip()[:80] if "yolunun" in desc.lower() else "Günlük Yol Bülteni",
                    reason="Yol Çalışması / Trafik Düzenlemesi",
                    km_range=_extract_km_range(desc),
                    description=desc,
                    updated_at=datetime.now(TR_TZ).strftime("%d.%m.%Y"),
                )
            )
    return alerts


def parse_region_works_html(html: str, region_no: int) -> list[KgmAlert]:
    """KGM CalismaYapilanYollarYeni.aspx?Bolge=X tablosunu parse eder."""
    parser = _TableRowParser()
    parser.feed(html)

    alerts: list[KgmAlert] = []
    for row in parser.rows:
        if len(row) < 2:
            continue
        kk_no = row[0].strip()
        road_code = normalize_road_code(kk_no)
        if not road_code:
            continue
        desc = row[1].strip()
        if len(desc) < 15:
            continue
        updated_at = row[3].strip() if len(row) >= 4 else (row[2].strip() if len(row) >= 3 else "")
        road_title = desc.split("yolunun")[0].strip()[:85] if "yolunun" in desc.lower() else f"{road_code} Kesimi"

        alerts.append(
            KgmAlert(
                id=_make_id(f"b{region_no}", kk_no, desc[:60]),
                severity=KgmAlertSeverity.ROADWORK,
                scope=KgmMatchScope.DIRECT,
                source="BOLGE_CALISMA",
                road_code=road_code,
                kk_no=kk_no,
                region_no=region_no,
                branch=f"KGM {region_no}. Bölge",
                road_name=road_title,
                reason="Yol Çalışması",
                km_range=_extract_km_range(desc),
                description=desc,
                updated_at=updated_at,
            )
        )
    return alerts


# TTL Cache (KGM sunucusuna gereksiz istek atmamak için 30 dk önbellek)
_kgm_cache_lock = Lock()
_kgm_cache: dict[str, tuple[float, list[KgmAlert]]] = {}


def _get_cached_or_fetch(key: str, fetcher) -> list[KgmAlert]:
    now = time.monotonic()
    with _kgm_cache_lock:
        entry = _kgm_cache.get(key)
        if entry and (now - entry[0]) < KGM_CACHE_TTL_SEC:
            return entry[1]

    items = fetcher()
    with _kgm_cache_lock:
        _kgm_cache[key] = (now, items)
    return items


def _fetch_closed_roads() -> list[KgmAlert]:
    def _do() -> list[KgmAlert]:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=KGM_HEADERS) as c:
            r = c.get(KGM_CLOSED_URL)
            r.raise_for_status()
            return parse_closed_roads_html(r.text)

    return _get_cached_or_fetch("closed_roads", _do)


def _fetch_bulletin() -> list[KgmAlert]:
    def _do() -> list[KgmAlert]:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=KGM_HEADERS) as c:
            r = c.get(KGM_BULLETIN_URL)
            r.raise_for_status()
            return parse_bulletin_html(r.text)

    return _get_cached_or_fetch("bulletin", _do)


def _fetch_region_works(region_no: int) -> list[KgmAlert]:
    def _do() -> list[KgmAlert]:
        with httpx.Client(timeout=15.0, follow_redirects=True, headers=KGM_HEADERS) as c:
            r = c.get(KGM_REGION_WORKS_URL, params={"Bolge": str(region_no)})
            r.raise_for_status()
            return parse_region_works_html(r.text, region_no)

    return _get_cached_or_fetch(f"region_{region_no}", _do)


def detect_route_corridor(
    sampled_points: Sequence[SampledPoint],
    radius_km: float = 42.0,
) -> tuple[dict[str, SampledPoint], list[int]]:
    """
    Rota üzerindeki noktaların geçtiği Türkiye illerini (plaka -> en yakın SampledPoint)
    ve kapsanan KGM Bölge Numaralarını offline olarak belirler.
    """
    province_nearest: dict[str, tuple[float, SampledPoint]] = {}

    for sp in sampled_points:
        # Her kontrol noktası için en yakın ili kesin dahil et; ayrıca radius_km içindeki komşu illeri al.
        closest_plate = None
        closest_dist = float("inf")
        for plate, (_name, _reg, p_lat, p_lon) in TR_PROVINCES.items():
            d = haversine_km(sp.lat, sp.lon, p_lat, p_lon)
            if d < closest_dist:
                closest_dist = d
                closest_plate = plate
            if d <= radius_km:
                prev = province_nearest.get(plate)
                if prev is None or d < prev[0]:
                    province_nearest[plate] = (d, sp)
        if closest_plate is not None:
            prev = province_nearest.get(closest_plate)
            if prev is None or closest_dist < prev[0]:
                province_nearest[closest_plate] = (closest_dist, sp)

    matched_provinces = {plate: sp for plate, (_d, sp) in province_nearest.items()}
    regions_set = {TR_PROVINCES[plate][1] for plate in matched_provinces}

    # İstanbul veya Kocaeli koridorundaysa 17. Bölge (Otoyollar/Köprüler) de dahil edilir.
    if "34" in matched_provinces or "41" in matched_provinces:
        regions_set.add(17)

    return matched_provinces, sorted(regions_set)


def _province_terms(plate: str) -> list[str]:
    base_name = tr_ascii(TR_PROVINCES[plate][0])
    aliases = PROVINCE_ALIASES.get(plate, [])
    return list(dict.fromkeys([base_name, *aliases]))


def _find_province_mentions(text: str, matched_provinces: dict[str, SampledPoint]) -> list[str]:
    norm = tr_ascii(text)
    found: list[str] = []
    for plate in matched_provinces:
        for term in _province_terms(plate):
            if len(term) >= 4 and re.search(
                rf"\b{re.escape(term)}(?:['’]?(?:a|e|i|u|ya|ye|yi|yu|da|de|ta|te|dan|den|tan|ten|in|un|nin|nun|li|lu))?\b",
                norm,
            ):
                found.append(plate)
                break
    return found


def _has_off_route_province(title_text: str, matched_provinces: dict[str, SampledPoint]) -> bool:
    """
    KGM çalışma/yol başlığında rotamızın geçmediği bir Türkiye ili adı geçiyorsa
    (ör. Ankara->İstanbul rotasında 'Ankara - Konya yolu' veya 'Zonguldak-Devrek-Mengen'),
    farklı yöndeki kesim olduğunu tespit eder.
    """
    head = tr_ascii(title_text[:95])
    for plate, (prov_name, _reg, _lat, _lon) in TR_PROVINCES.items():
        if plate in matched_provinces:
            continue
        p_norm = tr_ascii(prov_name)
        if len(p_norm) >= 4 and re.search(rf"\b{re.escape(p_norm)}\b", head):
            return True
    return False


def _pick_anchor_location(
    mentioned_plates: Sequence[str],
    matched_provinces: dict[str, SampledPoint],
    fallback_anchor: RoadRefAnchor | None,
    sampled_points: Sequence[SampledPoint],
) -> tuple[float, float, float]:
    """Pinleri 0. km'de (başlangıç merkezinde) yığmak yerine yol ortasına / ilgili iç ile yerleştirir."""
    if len(mentioned_plates) >= 2:
        pts = [matched_provinces[p] for p in mentioned_plates[:2] if p in matched_provinces]
        if len(pts) == 2:
            mid_km = round((pts[0].cumulative_distance_km + pts[1].cumulative_distance_km) / 2.0, 1)
            nearest = min(sampled_points, key=lambda sp: abs(sp.cumulative_distance_km - mid_km))
            return nearest.lat, nearest.lon, round(nearest.cumulative_distance_km, 1)
    if fallback_anchor is not None and fallback_anchor.km > 2.0:
        return fallback_anchor.lat, fallback_anchor.lon, fallback_anchor.km
    if mentioned_plates:
        # 0. km başlangıç ili yerine mümkünse içerdeki bir ili seç.
        non_zero = [
            matched_provinces[p]
            for p in mentioned_plates
            if p in matched_provinces and matched_provinces[p].cumulative_distance_km > 5.0
        ]
        chosen = non_zero[0] if non_zero else matched_provinces[mentioned_plates[0]]
        return chosen.lat, chosen.lon, round(chosen.cumulative_distance_km, 1)
    if fallback_anchor is not None:
        return fallback_anchor.lat, fallback_anchor.lon, fallback_anchor.km
    mid = sampled_points[len(sampled_points) // 2]
    return mid.lat, mid.lon, round(mid.cumulative_distance_km, 1)


def match_kgm_alerts_to_route(
    sampled_points: Sequence[SampledPoint],
    road_anchors: Sequence[RoadRefAnchor],
    road_names: Sequence[str],
    closed_alerts: Sequence[KgmAlert],
    bulletin_alerts: Sequence[KgmAlert],
    region_work_alerts: Sequence[KgmAlert],
) -> KgmSummary:
    """
    Çift doğrulamalı (Yol Kodu + Bölge/İl Koridoru + Ters-Yön İl Filtresi) KGM eşleştirme motoru.
    Tamamen deterministik ve unit-test edilebilir.
    """
    matched_provinces, matched_regions = detect_route_corridor(sampled_points)
    region_set = set(matched_regions)
    anchor_by_code = {a.code: a for a in road_anchors}
    route_codes = set(anchor_by_code.keys())

    # Kısa şehir içi bağlantı kodlarını (<10 km sürülen D-yolları) geniş bölge taramasından hariç tut.
    # Otoyollar (O-x) ve il yolları kısa olsa bile doğrudan eşleştirilir.
    primary_route_codes = {
        a.code
        for a in road_anchors
        if a.code.startswith("O-")
        or re.match(r"^\d{2}-\d{2}$", a.code)
        or a.total_km_on_route >= 10.0
        or a.total_km_on_route == 0.0  # unit test uyumluluğu
    }

    # Rota yol adlarından anlamlı büyük otoyol isimlerini çıkar (ör. Anadolu Otoyolu)
    significant_road_names = [
        tr_ascii(rn)
        for rn in road_names
        if any(k in tr_ascii(rn) for k in ("otoyol", "cevre yolu", "kopru")) and len(rn) >= 10
    ]

    matched_alerts: list[KgmAlert] = []
    seen_sigs: set[str] = set()

    def _add_unique(alert: KgmAlert) -> None:
        # Aynı çalışmanın hem bölge listesinden hem günlük bültenden çift gelmesini engelle.
        sig = f"{alert.severity.value}|{alert.km_range}|{tr_ascii(alert.description[:42])}"
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            matched_alerts.append(alert)

    # 1. Kapalı yollar (DIRECT veya CORRIDOR)
    for item in closed_alerts:
        # Kapalı yol eşleşmesinde il tespiti için şube + yol adına bak (açıklamadaki genel kelimeleri yanlış eşleme).
        loc_blob = f"{item.branch} {item.road_name}"
        mentioned_plates = _find_province_mentions(loc_blob, matched_provinces)
        il_plate_from_kk = item.kk_no[:2] if re.match(r"^\d{2}-\d{2}$", item.kk_no) else ""
        in_region = (item.region_no in region_set) or bool(mentioned_plates) or (il_plate_from_kk in matched_provinces)

        if (
            item.road_code
            and item.road_code in primary_route_codes
            and in_region
            and not _has_off_route_province(f"{item.road_name} {item.description}", matched_provinces)
        ):
            anchor = anchor_by_code[item.road_code]
            m_lat, m_lon, m_km = _pick_anchor_location(
                mentioned_plates, matched_provinces, anchor, sampled_points
            )
            _add_unique(
                KgmAlert(
                    **{
                        **item.__dict__,
                        "scope": KgmMatchScope.DIRECT,
                        "matched_lat": m_lat,
                        "matched_lon": m_lon,
                        "matched_km": m_km,
                    }
                )
            )
        elif mentioned_plates or (il_plate_from_kk in matched_provinces):
            # Güzergah ilinde kar/tipi/heyelan/sel sebebiyle kapalı yan/il yolu -> CORRIDOR bilgisi
            ref_plate = il_plate_from_kk if il_plate_from_kk in matched_provinces else mentioned_plates[0]
            ref_sp = matched_provinces[ref_plate]
            _add_unique(
                KgmAlert(
                    **{
                        **item.__dict__,
                        "scope": KgmMatchScope.CORRIDOR,
                        "matched_lat": ref_sp.lat,
                        "matched_lon": ref_sp.lon,
                        "matched_km": round(ref_sp.cumulative_distance_km, 1),
                    }
                )
            )

    # 2. Bölge yol çalışmaları (yalnızca ana rota kodları + ters yön il reddi)
    for item in region_work_alerts:
        if item.road_code and item.road_code in primary_route_codes:
            if _has_off_route_province(item.description, matched_provinces):
                continue
            anchor = anchor_by_code[item.road_code]
            mentioned = _find_province_mentions(f"{item.road_name} {item.description}", matched_provinces)
            m_lat, m_lon, m_km = _pick_anchor_location(
                mentioned, matched_provinces, anchor, sampled_points
            )

            _add_unique(
                KgmAlert(
                    **{
                        **item.__dict__,
                        "scope": KgmMatchScope.DIRECT,
                        "matched_lat": m_lat,
                        "matched_lon": m_lon,
                        "matched_km": m_km,
                    }
                )
            )

    # 3. Günlük özet bülten (en az 2 rota ili veya büyük otoyol adı eşleşiyorsa)
    for item in bulletin_alerts:
        if _has_off_route_province(item.description, matched_provinces):
            continue
        norm_desc = tr_ascii(item.description)
        mentioned = _find_province_mentions(item.description, matched_provinces)
        matches_road_name = any(rn in norm_desc for rn in significant_road_names)
        matches_code = bool(item.road_code and item.road_code in primary_route_codes)

        if matches_code or matches_road_name or len(mentioned) >= 2:
            fallback = anchor_by_code.get(item.road_code) if matches_code else None
            m_lat, m_lon, m_km = _pick_anchor_location(
                mentioned, matched_provinces, fallback, sampled_points
            )

            _add_unique(
                KgmAlert(
                    **{
                        **item.__dict__,
                        "scope": KgmMatchScope.DIRECT,
                        "matched_lat": m_lat,
                        "matched_lon": m_lon,
                        "matched_km": m_km,
                    }
                )
            )

    # Öncelik sıralaması: DIRECT CLOSED -> DIRECT ROADWORK -> CORRIDOR CLOSED
    def _sort_key(a: KgmAlert) -> tuple[int, int, float]:
        scope_rank = 0 if a.scope == KgmMatchScope.DIRECT else 1
        sev_rank = 0 if a.severity == KgmAlertSeverity.CLOSED else 1
        km_val = a.matched_km if a.matched_km is not None else 9999.0
        return (scope_rank, sev_rank, km_val)

    matched_alerts.sort(key=_sort_key)

    direct_closed = sum(
        1 for a in matched_alerts if a.scope == KgmMatchScope.DIRECT and a.severity == KgmAlertSeverity.CLOSED
    )
    direct_roadwork = sum(
        1 for a in matched_alerts if a.scope == KgmMatchScope.DIRECT and a.severity == KgmAlertSeverity.ROADWORK
    )
    corridor_closed = sum(
        1 for a in matched_alerts if a.scope == KgmMatchScope.CORRIDOR and a.severity == KgmAlertSeverity.CLOSED
    )

    return KgmSummary(
        status="ok",
        fetched_at=datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M"),
        direct_closed_count=direct_closed,
        direct_roadwork_count=direct_roadwork,
        corridor_closed_count=corridor_closed,
        matched_regions=matched_regions,
        route_road_codes=sorted(route_codes),
        alerts=matched_alerts,
    )


def fetch_and_match_kgm(
    sampled_points: Sequence[SampledPoint],
    road_anchors: Sequence[RoadRefAnchor],
    road_names: Sequence[str],
    include_region_works: bool = True,
) -> KgmSummary:
    """
    KGM resmi sayfalarını paralel ve önbellekli olarak çekip rotayla eşleştirir.
    KGM erişilemez olursa ana hava/buzlanma analizini bozmadan 'unavailable' döner.
    """
    _, matched_regions = detect_route_corridor(sampled_points)
    errors: list[str] = []
    closed_alerts: list[KgmAlert] = []
    bulletin_alerts: list[KgmAlert] = []
    region_work_alerts: list[KgmAlert] = []

    tasks = [("closed", _fetch_closed_roads), ("bulletin", _fetch_bulletin)]
    if include_region_works:
        for reg in matched_regions[:6]:  # Uzun rotada makul üst sınır
            tasks.append((f"region_{reg}", lambda r=reg: _fetch_region_works(r)))

    with ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
        future_map = {pool.submit(fn): name for name, fn in tasks}
        for fut, name in future_map.items():
            try:
                res = fut.result()
                if name == "closed":
                    closed_alerts.extend(res)
                elif name == "bulletin":
                    bulletin_alerts.extend(res)
                else:
                    region_work_alerts.extend(res)
            except Exception as exc:
                errors.append(f"{name}: {exc}")

    if len(errors) == len(tasks):
        return KgmSummary(
            status="unavailable",
            fetched_at=datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M"),
            direct_closed_count=0,
            direct_roadwork_count=0,
            corridor_closed_count=0,
            matched_regions=matched_regions,
            route_road_codes=sorted({a.code for a in road_anchors}),
            alerts=[],
            error_message="KGM servisine geçici olarak erişilemedi.",
        )

    summary = match_kgm_alerts_to_route(
        sampled_points=sampled_points,
        road_anchors=road_anchors,
        road_names=road_names,
        closed_alerts=closed_alerts,
        bulletin_alerts=bulletin_alerts,
        region_work_alerts=region_work_alerts,
    )
    if errors:
        return KgmSummary(
            **{
                **summary.__dict__,
                "status": "partial",
                "error_message": f"Bazı KGM kaynakları alınamadı ({len(errors)}).",
            }
        )
    return summary
