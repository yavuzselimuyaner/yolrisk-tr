"""Domain veri modelleri (girdi, ara yapılar ve analiz çıktıları)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class SampleReason(str, Enum):
    START = "START"
    END = "END"
    ELEVATION_PEAK = "ELEVATION_PEAK"
    ELEVATION_CHANGE = "ELEVATION_CHANGE"
    INTERVAL = "INTERVAL"


class RiskLevel(str, Enum):
    SAFE = "SAFE"             # 80 - 100
    CAUTION = "CAUTION"       # 60 - 79
    RISKY = "RISKY"           # 35 - 59
    DANGEROUS = "DANGEROUS"   # 0 - 34

    @classmethod
    def from_score(cls, score: int) -> "RiskLevel":
        if score >= 80:
            return cls.SAFE
        if score >= 60:
            return cls.CAUTION
        if score >= 35:
            return cls.RISKY
        return cls.DANGEROUS


class KgmAlertSeverity(str, Enum):
    CLOSED = "CLOSED"
    ROADWORK = "ROADWORK"


class KgmMatchScope(str, Enum):
    DIRECT = "DIRECT"        # Rotanın kendi karayolu kodu / güzergahı üzerinde
    CORRIDOR = "CORRIDOR"    # Geçilen il/bölgedeki yakın kapalı yol (bilgi amaçlı)


@dataclass(frozen=True)
class RoadRefAnchor:
    code: str                # Normalize yol kodu: O-4, D100, D200, D750, 06-75
    lat: float
    lon: float
    km: float
    total_km_on_route: float = 0.0
    road_name: str = ""


@dataclass(frozen=True)
class KgmAlert:
    id: str
    severity: KgmAlertSeverity
    scope: KgmMatchScope
    source: str              # "TRAFIGE_KAPALI" | "GUNLUK_BULTEN" | "BOLGE_CALISMA"
    road_code: str           # Normalize kod (ör. D750, O-4, 24-01) veya ""
    kk_no: str               # Ham KGM Kontrol Kesim No (ör. 750-03)
    region_no: int | None
    branch: str              # Şube / İl (ör. ERZİNCAN (164. Şube))
    road_name: str
    reason: str              # Kar ve Tipi, Yol Çalışması, Heyelan...
    km_range: str            # ör. "22-23 km"
    description: str
    updated_at: str
    matched_lat: float | None = None
    matched_lon: float | None = None
    matched_km: float | None = None


@dataclass(frozen=True)
class KgmSummary:
    status: str              # "ok" | "partial" | "unavailable"
    fetched_at: str
    direct_closed_count: int
    direct_roadwork_count: int
    corridor_closed_count: int
    matched_regions: list[int] = field(default_factory=list)
    route_road_codes: list[str] = field(default_factory=list)
    alerts: list[KgmAlert] = field(default_factory=list)
    error_message: str | None = None


@dataclass(frozen=True)
class GeoPlace:
    name: str
    lat: float
    lon: float
    admin1: str = ""

    @property
    def display_name(self) -> str:
        if self.admin1 and self.admin1.lower() != self.name.lower():
            return f"{self.name}, {self.admin1}"
        return self.name


@dataclass(frozen=True)
class RoutePoint:
    lat: float
    lon: float
    elevation_m: float
    cumulative_distance_km: float
    cumulative_duration_sec: float


@dataclass(frozen=True)
class SampledPoint:
    index: int
    lat: float
    lon: float
    elevation_m: float
    cumulative_distance_km: float
    cumulative_duration_sec: float
    reason: SampleReason
    segment_km: float = 0.0
    label: str | None = None


@dataclass(frozen=True)
class HourlyWeather:
    time: datetime
    temp_c: float
    dew_point_c: float
    precip_mm: float
    recent_precip_6h_mm: float
    snowfall_cm: float
    recent_snowfall_6h_cm: float
    snow_depth_m: float
    wind_speed_kmh: float
    wind_gust_kmh: float
    visibility_m: float
    wmo_code: int
    is_day: bool


@dataclass(frozen=True)
class RiskBreakdown:
    ice: float
    snow: float
    visibility: float
    rain: float
    wind: float
    night_multiplier: float
    combined_risk: float
    point_score: int
    tags: list[str] = field(default_factory=list)
    reasons_tr: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PointEvaluation:
    point: SampledPoint
    eta: datetime
    evaluated_hours: list[datetime]
    worst_hour: datetime
    weather: HourlyWeather
    risk: RiskBreakdown


@dataclass(frozen=True)
class TripEvaluation:
    departure_time: datetime
    arrival_time: datetime
    overall_score: int
    rank_score: float
    risk_level: RiskLevel
    hard_capped: bool
    worst_point: PointEvaluation
    point_evaluations: list[PointEvaluation]


@dataclass(frozen=True)
class TimeWindow:
    date_str: str
    start_time: datetime
    end_time: datetime
    best_departure: TripEvaluation
    min_score: int
    max_score: int
    avg_score: float


@dataclass(frozen=True)
class DaySummary:
    date_str: str
    day_name_tr: str
    best_trip: TripEvaluation
    recommended_windows: list[TimeWindow]
    main_reasons: list[str]


@dataclass(frozen=True)
class RouteAnalysisResult:
    origin: GeoPlace
    destination: GeoPlace
    total_distance_km: float
    total_duration_sec: float
    max_elevation_m: float
    sampled_points: list[SampledPoint]
    all_evaluations: list[TripEvaluation]
    best_overall: TripEvaluation
    best_window: TimeWindow | None
    daily_summaries: list[DaySummary]
    all_days_risky_warning: bool
    route_geometry: list[tuple[float, float, float]] = field(default_factory=list)
    elevation_profile: list[tuple[float, float]] = field(default_factory=list)
    kgm: KgmSummary | None = None
