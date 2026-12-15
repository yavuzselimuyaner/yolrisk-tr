"""Komut satırından 5 günlük yol durumu ve buzlanma analizi aracı."""

from __future__ import annotations

import argparse
import sys

from yol_durumu import KgmAlertSeverity, KgmMatchScope, RiskLevel, RouteAnalysisResult, analyze_route

# Windows PowerShell'de Türkçe karakterlerin temiz görünmesi için UTF-8 ayarla.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


RISK_LABELS_TR = {
    RiskLevel.SAFE: "GÜVENLİ",
    RiskLevel.CAUTION: "DİKKATLİ",
    RiskLevel.RISKY: "RİSKLİ",
    RiskLevel.DANGEROUS: "TEHLİKELİ",
}


def _fmt_duration(seconds: float) -> str:
    total_min = int(round(seconds / 60))
    hours, mins = divmod(total_min, 60)
    return f"{hours} sa {mins:02d} dk"


def print_report(result: RouteAnalysisResult, show_points: bool = False) -> None:
    best = result.best_overall
    wp = best.worst_point

    print("=" * 72)
    print(f"ROTA: {result.origin.display_name} -> {result.destination.display_name}")
    print(
        f"Mesafe: {result.total_distance_km:.0f} km | "
        f"Tahmini Süre: {_fmt_duration(result.total_duration_sec)} | "
        f"En Yüksek Rakım: {result.max_elevation_m:.0f} m | "
        f"Kontrol Noktası: {len(result.sampled_points)}"
    )
    print("=" * 72)

    if result.all_days_risky_warning:
        print(
            f"\n[!] UYARI: Önümüzdeki {len(result.daily_summaries)} gün boyunca tamamen güvenli bir çıkış penceresi görünmüyor!"
        )
        print("    Aşağıda en az riskli seçenek gösterilmektedir.\n")

    print("\n>>> EN İYİ ÇIKIŞ ÖNERİSİ")
    if result.best_window and result.best_window.start_time != result.best_window.end_time:
        w = result.best_window
        print(
            f"  Önerilen Pencere : {w.date_str} "
            f"{w.start_time.strftime('%H:%M')} - {w.end_time.strftime('%H:%M')} "
            f"(Skor: {w.min_score}-{w.max_score})"
        )
    print(
        f"  En Stabil Saat   : {best.departure_time.strftime('%Y-%m-%d %H:%M')} "
        f"(Varış ~{best.arrival_time.strftime('%H:%M')})"
    )
    print(
        f"  Genel Skor       : {best.overall_score}/100 [{RISK_LABELS_TR[best.risk_level]}] "
        f"(Stabilite: {best.rank_score})"
    )
    if wp.risk.reasons_tr:
        print(
            f"  En Kritik Kesim  : {wp.point.cumulative_distance_km:.0f}. km "
            f"({wp.point.elevation_m:.0f} m @ {wp.eta.strftime('%H:%M')}) -> "
            f"{', '.join(wp.risk.reasons_tr)}"
        )
    else:
        print(
            f"  En Kritik Kesim  : {wp.point.cumulative_distance_km:.0f}. km "
            f"({wp.point.elevation_m:.0f} m @ {wp.eta.strftime('%H:%M')}) -> "
            f"Belirgin hava tehlikesi yok ({wp.weather.temp_c:.1f}°C)"
        )

    print(f"\n>>> {len(result.daily_summaries)} GÜNLÜK KARŞILAŞTIRMA")
    print("-" * 72)
    for ds in result.daily_summaries:
        bt = ds.best_trip
        if ds.recommended_windows:
            w = ds.recommended_windows[0]
            if w.start_time != w.end_time:
                win_str = f"{w.start_time.strftime('%H:%M')}-{w.end_time.strftime('%H:%M')}"
            else:
                win_str = w.start_time.strftime("%H:%M")
        else:
            win_str = bt.departure_time.strftime("%H:%M")

        cap_tag = " [HARD-CAP]" if bt.hard_capped else ""
        print(
            f"  {ds.date_str} ({ds.day_name_tr:<9}) | "
            f"En iyi: {win_str:<11} | "
            f"Skor: {bt.overall_score:3d}/100 ({RISK_LABELS_TR[bt.risk_level]:<9}){cap_tag}"
        )
        bwp = bt.worst_point
        detail = ", ".join(ds.main_reasons) if ds.main_reasons else (
            f"Rota genelinde temiz ({bwp.weather.temp_c:.1f}°C, en yüksek {result.max_elevation_m:.0f} m)"
        )
        print(
            f"     Darboğaz: {bwp.point.cumulative_distance_km:.0f}. km "
            f"({bwp.point.elevation_m:.0f} m @ {bwp.eta.strftime('%H:%M')}) — {detail}"
        )

    if result.kgm is not None:
        k = result.kgm
        print("\n>>> KGM CANLI YOL DURUMU (KAPALI YOLLAR & ÇALIŞMALAR)")
        print("-" * 72)
        if k.status == "unavailable":
            print(f"  [!] {k.error_message}")
        else:
            print(
                f"  Güncelleme: {k.fetched_at} | Güzergah Kapalı: {k.direct_closed_count} | "
                f"Yol Çalışması: {k.direct_roadwork_count} | Çevre Kapalı: {k.corridor_closed_count}"
            )
            direct_alerts = [a for a in k.alerts if a.scope == KgmMatchScope.DIRECT]
            corridor_alerts = [a for a in k.alerts if a.scope == KgmMatchScope.CORRIDOR]
            for a in direct_alerts[:6]:
                icon = "[KAPALI]" if a.severity == KgmAlertSeverity.CLOSED else "[ÇALIŞMA]"
                code = f" {a.road_code}" if a.road_code else ""
                print(f"  {icon}{code} ({a.km_range or a.branch}): {a.description[:110]}")
            if len(direct_alerts) > 6:
                print(f"  ... ve {len(direct_alerts) - 6} güzergah çalışması daha.")
            if corridor_alerts:
                print("  Güzergah illerindeki kapalı yan/il yolları:")
                for a in corridor_alerts[:4]:
                    print(f"    - {a.branch} ({a.road_code or a.kk_no}) [{a.reason}]: {a.road_name[:85]}")
                if len(corridor_alerts) > 4:
                    print(f"    ... ve {len(corridor_alerts) - 4} çevre kapalı yolu daha.")

    if show_points:
        print("\n>>> EN İYİ ÇIKIŞ SAATİ NOKTA DETAYLARI")
        print("-" * 72)
        for pe in best.point_evaluations:
            p = pe.point
            w = pe.weather
            r = pe.risk
            tags = ",".join(r.tags) if r.tags else "-"
            print(
                f"  #{p.index:02d} {p.cumulative_distance_km:5.0f} km | "
                f"{p.elevation_m:5.0f} m | {p.reason.value:<16} | "
                f"ETA {pe.eta.strftime('%H:%M')} | "
                f"{w.temp_c:5.1f}°C | Skor {r.point_score:3d} | {tags}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Türkiye uzun yol 7 günlük hava ve buzlanma riski analiz aracı"
    )
    parser.add_argument("origin", help="Başlangıç şehri/ilçesi (ör: Ankara)")
    parser.add_argument("destination", help="Varış şehri/ilçesi (ör: İstanbul)")
    parser.add_argument("--days", type=int, default=7, help="Kaç günlük tahmin (varsayılan: 7)")
    parser.add_argument("--min-hour", type=int, default=6, help="En erken çıkış saati (varsayılan: 6)")
    parser.add_argument("--max-hour", type=int, default=20, help="En geç çıkış saati (varsayılan: 20)")
    parser.add_argument(
        "--points", action="store_true", help="Örneklenen kontrol noktalarının detaylarını göster"
    )
    parser.add_argument(
        "--no-kgm", action="store_true", help="KGM canlı kapalı yol/çalışma sorgusunu atla"
    )
    args = parser.parse_args()

    result = analyze_route(
        origin_query=args.origin,
        destination_query=args.destination,
        days=args.days,
        min_dep_hour=args.min_hour,
        max_dep_hour=args.max_hour,
        include_kgm=not args.no_kgm,
    )
    print_report(result, show_points=args.points)


if __name__ == "__main__":
    main()
