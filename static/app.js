/* YolRisk TR — Harita, Rakım Profili, 7 Günlük Karar Matrisi ve KGM İstemcisi */

const RISK_META = {
  SAFE: { label: "Güvenli", color: "#22c55e", bg: "rgba(34, 197, 94, 0.16)", text: "#86efac" },
  CAUTION: { label: "Dikkatli", color: "#eab308", bg: "rgba(234, 179, 8, 0.16)", text: "#fde047" },
  RISKY: { label: "Riskli", color: "#f97316", bg: "rgba(249, 115, 22, 0.18)", text: "#fdba74" },
  DANGEROUS: { label: "Tehlikeli", color: "#ef4444", bg: "rgba(239, 68, 68, 0.2)", text: "#fca5a5" },
};

const TR_PLACES = [
  "Adana", "Adıyaman", "Afyonkarahisar", "Ağrı", "Aksaray", "Amasya", "Ankara", "Antalya",
  "Ardahan", "Artvin", "Aydın", "Balıkesir", "Bartın", "Batman", "Bayburt", "Bilecik",
  "Bingöl", "Bitlis", "Bolu", "Burdur", "Bursa", "Çanakkale", "Çankırı", "Çorum",
  "Denizli", "Diyarbakır", "Düzce", "Edirne", "Elazığ", "Erzincan", "Erzurum", "Eskişehir",
  "Gaziantep", "Giresun", "Gümüşhane", "Hakkari", "Hatay", "Iğdır", "Isparta", "İstanbul",
  "İzmir", "Kahramanmaraş", "Karabük", "Karaman", "Kars", "Kastamonu", "Kayseri", "Kırıkkale",
  "Kırklareli", "Kırşehir", "Kilis", "Kocaeli", "Konya", "Kütahya", "Malatya", "Manisa",
  "Mardin", "Mersin", "Muğla", "Muş", "Nevşehir", "Niğde", "Ordu", "Osmaniye",
  "Rize", "Sakarya", "Samsun", "Siirt", "Sinop", "Sivas", "Şanlıurfa", "Şırnak",
  "Tekirdağ", "Tokat", "Trabzon", "Tunceli", "Uşak", "Van", "Yalova", "Yozgat", "Zonguldak",
  "Alanya", "Bodrum", "Çeşme", "Fethiye", "Gebze", "Gerede", "İskenderun", "Kuşadası",
  "Marmaris", "Merzifon", "Polatlı", "Safranbolu", "Sapanca", "Tarsus", "Ünye",
];

const SVG_ICONS = {
  closed:
    '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M4.5 8h7"/></svg>',
  work:
    '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M8 2L14 13H2L8 2Z"/><path d="M8 6.5v3"/><circle cx="8" cy="11.2" r="0.6" fill="currentColor"/></svg>',
  corridor:
    '<svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M3 13L6 3m7 10L10 3M8 5v2m0 3v2"/></svg>',
};

function scoreToLevel(score) {
  if (score >= 80) return "SAFE";
  if (score >= 60) return "CAUTION";
  if (score >= 35) return "RISKY";
  return "DANGEROUS";
}

function scoreToColor(score) {
  return RISK_META[scoreToLevel(score)].color;
}

function fmtDuration(seconds) {
  const totalMin = Math.round(seconds / 60);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return `${h} sa ${String(m).padStart(2, "0")} dk`;
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function roadShieldClass(code) {
  if (!code) return "road-shield";
  if (code.startsWith("O-")) return "road-shield road-shield-otoyol";
  if (code.startsWith("D")) return "road-shield road-shield-devlet";
  return "road-shield";
}

function getForecastConfidence(dateStr, dailySummaries) {
  const dayIdx = dailySummaries.findIndex((d) => d.date_str === dateStr);
  if (dayIdx <= 2) {
    return { label: "Yüksek tahmin güveni", short: "Yüksek güven" };
  }
  if (dayIdx <= 4) {
    return { label: "Orta tahmin güveni (4-5. gün)", short: "Orta güven" };
  }
  return { label: "Düşük tahmin güveni (6-7. gün, ±2-3°C oynayabilir)", short: "Düşük güven" };
}

const state = {
  data: null,
  evalByIso: new Map(),
  selectedIso: null,
  visibleIsos: [],
  playTimer: null,
  map: null,
  routeLayer: null,
  markerLayer: null,
  kgmLayer: null,
  markersByIdx: new Map(),
  kgmMarkersByAlertId: new Map(),
  activeKgmTab: "DIRECT",
};

function populatePlacesDatalist() {
  const dl = document.getElementById("tr-places");
  dl.innerHTML = TR_PLACES.map((p) => `<option value="${escapeHtml(p)}"></option>`).join("");
}

function initMap() {
  state.map = L.map("map", { zoomControl: true }).setView([39.9, 32.85], 6);
  L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OSM</a> &copy; CARTO',
    subdomains: "abcd",
    maxZoom: 18,
  }).addTo(state.map);

  state.routeLayer = L.layerGroup().addTo(state.map);
  state.markerLayer = L.layerGroup().addTo(state.map);
  state.kgmLayer = L.layerGroup().addTo(state.map);
}

function readUrlParams() {
  const params = new URLSearchParams(window.location.search);
  return {
    origin: params.get("from") || "Ankara",
    destination: params.get("to") || "İstanbul",
    night: params.get("night") === "1",
    dep: params.get("dep") || null,
  };
}

function syncUrl({ origin, destination, night, dep }, pushHistory) {
  const params = new URLSearchParams();
  params.set("from", origin);
  params.set("to", destination);
  if (night) params.set("night", "1");
  if (dep) params.set("dep", dep.slice(0, 16));
  const nextUrl = `${window.location.pathname}?${params.toString()}`;
  if (pushHistory) {
    window.history.pushState({ origin, destination, night, dep }, "", nextUrl);
  } else {
    window.history.replaceState({ origin, destination, night, dep }, "", nextUrl);
  }
}

function showError(msg) {
  const el = document.getElementById("error-banner");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.classList.remove("hidden");
}

function setLoading(isLoading) {
  document.getElementById("loading-overlay").classList.toggle("hidden", !isLoading);
  document.getElementById("analyze-btn").disabled = isLoading;
}

function stopPlayback() {
  if (state.playTimer) {
    clearInterval(state.playTimer);
    state.playTimer = null;
  }
  const btn = document.getElementById("play-btn");
  document.getElementById("play-btn-label").textContent = "Zaman akışı";
  document.getElementById("play-icon").innerHTML = '<path d="M4 3l9 5-9 5V3z" />';
  btn.classList.remove("playing");
}

async function fetchAnalysis(origin, destination, { targetDep = null, pushHistory = true } = {}) {
  stopPlayback();
  showError("");
  setLoading(true);

  const show24h = document.getElementById("night-toggle").checked;
  const minHour = show24h ? 0 : 6;
  const maxHour = show24h ? 23 : 20;

  try {
    const params = new URLSearchParams({
      origin,
      destination,
      days: "7",
      min_hour: String(minHour),
      max_hour: String(maxHour),
    });
    const resp = await fetch(`/api/analyze?${params.toString()}`);
    const payload = await resp.json();
    if (!resp.ok) {
      throw new Error(payload.detail || "Güzergah analizi tamamlanamadı. Şehir adlarını kontrol edip tekrar deneyin.");
    }

    state.data = payload;
    state.evalByIso = new Map(payload.evaluations.map((e) => [e.departure_iso, e]));
    renderStaticOverview();

    // URL'de seçili saat varsa ve hâlâ geçerliyse onu seç, yoksa en iyi saati aç.
    let initialIso = payload.best_overall_iso;
    if (targetDep) {
      const match = payload.evaluations.find((e) => e.departure_iso.startsWith(targetDep));
      if (match) initialIso = match.departure_iso;
    }

    selectDeparture(initialIso, true, false);
    syncUrl({ origin, destination, night: show24h, dep: initialIso }, pushHistory);
  } catch (err) {
    showError(err.message || "Sunucuya bağlanılamadı. Bağlantıyı kontrol edip tekrar deneyin.");
  } finally {
    setLoading(false);
  }
}

function applyScoreBadge(el, score) {
  const level = scoreToLevel(score);
  const meta = RISK_META[level];
  el.style.background = meta.bg;
  el.style.color = meta.text;
  el.style.borderColor = meta.color;
  el.innerHTML = `${score}<small>${meta.label}</small>`;
}

function renderStaticOverview() {
  const { data } = state;
  const { route } = data;

  document.getElementById("route-title").textContent = `${route.origin.name} - ${route.destination.name}`;
  document.getElementById("cache-badge").classList.toggle("hidden", !data.cached);
  document.getElementById("stat-distance").textContent = `${Math.round(route.total_distance_km)} km`;
  document.getElementById("stat-duration").textContent = fmtDuration(route.total_duration_sec);
  document.getElementById("stat-elevation").textContent = `${route.max_elevation_m} m`;
  document.getElementById("stat-points").textContent = `${data.sampled_points.length} nokta`;
  document.getElementById("all-risky-banner").classList.toggle("hidden", !data.all_days_risky_warning);

  // Türkiye karayolu kalkanları (O-4, D200, D750...)
  const shieldsEl = document.getElementById("route-shields");
  const codes = data.kgm?.route_road_codes || [];
  shieldsEl.innerHTML = codes
    .map((code) => `<span class="${roadShieldClass(code)}">${escapeHtml(code)}</span>`)
    .join("");

  // En iyi çıkış önerisi
  const bestEv = state.evalByIso.get(data.best_overall_iso);
  const bw = data.best_window;
  const dayObj = data.daily_summaries.find((d) => d.date_str === bestEv.date_str);
  const dayLabel = dayObj ? `${dayObj.day_name_tr}, ${bestEv.date_str.slice(8)}.${bestEv.date_str.slice(5, 7)}` : bestEv.date_str;

  if (bw && bw.start_hm !== bw.end_hm) {
    document.getElementById("best-window-text").textContent = `${dayLabel}, ${bw.start_hm}-${bw.end_hm}`;
  } else {
    document.getElementById("best-window-text").textContent = `${dayLabel}, ${bestEv.departure_hm}`;
  }
  document.getElementById("best-meta-text").textContent =
    `En stabil çıkış ${bestEv.departure_hm}, tahmini varış ${bestEv.arrival_hm}`;

  const conf = getForecastConfidence(bestEv.date_str, data.daily_summaries);
  document.getElementById("best-confidence-text").textContent = conf.label;
  applyScoreBadge(document.getElementById("best-score-badge"), bestEv.overall_score);

  // 7 günlük liste (gerçek <button> elemanları)
  const dailyList = document.getElementById("daily-list");
  dailyList.innerHTML = "";
  for (const ds of data.daily_summaries) {
    const meta = RISK_META[ds.risk_level];
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "day-item";
    btn.dataset.date = ds.date_str;
    btn.innerHTML = `
      <div class="day-item-top">
        <div class="day-title-group">
          <span class="day-name">${escapeHtml(ds.day_name_tr)}</span>
          <span class="day-window">${ds.date_str.slice(8)}.${ds.date_str.slice(5, 7)} / ${escapeHtml(ds.window_label)}</span>
        </div>
        <span class="day-score-pill" style="background:${meta.bg};color:${meta.text}">
          ${ds.best_score} ${meta.label}
        </span>
      </div>
      <div class="day-reason">${
        ds.main_reasons.length
          ? escapeHtml(ds.main_reasons[0])
          : `${ds.worst_point_km}. km (${ds.worst_point_elev} m), belirgin hava tehlikesi yok`
      }</div>
    `;
    btn.addEventListener("click", () => {
      stopPlayback();
      selectDeparture(ds.best_departure_iso, false, true);
    });
    dailyList.appendChild(btn);
  }

  renderHeatmap();
  renderKgmPanel();
  renderKgmMapLayer();
}

function renderKgmPanel() {
  const kgm = state.data?.kgm;
  const closedBanner = document.getElementById("kgm-closed-banner");
  const updatedEl = document.getElementById("kgm-updated-at");
  const countersEl = document.getElementById("kgm-counters");
  const listEl = document.getElementById("kgm-alert-list");

  if (!kgm) {
    closedBanner.classList.add("hidden");
    updatedEl.textContent = "Devre dışı";
    countersEl.innerHTML = "";
    listEl.innerHTML = '<div class="secondary-line">KGM verisi devre dışı.</div>';
    return;
  }

  closedBanner.classList.toggle("hidden", !(kgm.direct_closed_count > 0));
  updatedEl.textContent = kgm.status === "unavailable" ? "Erişilemedi" : kgm.fetched_at;

  if (kgm.status === "unavailable") {
    countersEl.innerHTML = "";
    listEl.innerHTML = `<div class="secondary-line">${escapeHtml(kgm.error_message || "KGM servisine geçici ulaşılamadı.")}</div>`;
    return;
  }

  const directAlerts = kgm.alerts.filter((a) => a.scope === "DIRECT");
  const corridorAlerts = kgm.alerts.filter((a) => a.scope === "CORRIDOR");

  document.getElementById("kgm-tab-direct-cnt").textContent = String(directAlerts.length);
  document.getElementById("kgm-tab-corridor-cnt").textContent = String(corridorAlerts.length);

  countersEl.innerHTML = `
    <span class="kgm-pill kgm-pill-closed">${SVG_ICONS.closed} Kapalı: ${kgm.direct_closed_count}</span>
    <span class="kgm-pill kgm-pill-work">${SVG_ICONS.work} Çalışma: ${kgm.direct_roadwork_count}</span>
    <span class="kgm-pill kgm-pill-corridor">${SVG_ICONS.corridor} Çevre kapalı: ${kgm.corridor_closed_count}</span>
  `;

  const activeList = state.activeKgmTab === "DIRECT" ? directAlerts : corridorAlerts;

  if (!activeList.length) {
    listEl.innerHTML =
      state.activeKgmTab === "DIRECT"
        ? '<div class="secondary-line">Ana güzergahta aktif KGM kapalı yol veya çalışma kaydı yok.</div>'
        : '<div class="secondary-line">Geçilen illerde kapalı yan veya il yolu kaydı yok.</div>';
    return;
  }

  listEl.innerHTML = "";
  for (const a of activeList) {
    const isClosed = a.severity === "CLOSED";
    const isDirectClickable = a.scope === "DIRECT" && a.lat != null && a.lon != null;
    const el = document.createElement(isDirectClickable ? "button" : "article");
    if (isDirectClickable) el.type = "button";
    el.className = `kgm-alert-item${isClosed ? " is-closed" : ""}`;

    const codeText = a.road_code || a.kk_no || a.branch;
    const kmBadge = a.km_range ? `<span class="secondary-line">${escapeHtml(a.km_range)}</span>` : "";

    el.innerHTML = `
      <div class="kgm-alert-top">
        <div>
          <span class="${roadShieldClass(a.road_code)}">${escapeHtml(codeText)}</span>
          ${kmBadge}
        </div>
        <span class="kgm-reason-tag">${escapeHtml(a.reason)}</span>
      </div>
      <div class="kgm-desc">${escapeHtml(a.description)}</div>
      <div class="kgm-meta">${escapeHtml(a.branch)}${a.updated_at ? `, ${escapeHtml(a.updated_at)}` : ""}</div>
    `;

    if (isDirectClickable) {
      el.addEventListener("click", () => {
        const marker = state.kgmMarkersByAlertId.get(a.id);
        state.map.setView([a.lat, a.lon], Math.max(state.map.getZoom(), 9), { animate: true });
        if (marker) marker.openPopup();
      });
    }
    listEl.appendChild(el);
  }
}

function renderKgmMapLayer() {
  state.kgmLayer.clearLayers();
  state.kgmMarkersByAlertId.clear();

  const showLayer = document.getElementById("kgm-layer-toggle")?.checked ?? true;
  const kgm = state.data?.kgm;
  if (!showLayer || !kgm || !kgm.alerts) return;

  const direct = kgm.alerts.filter((a) => a.scope === "DIRECT" && a.lat != null && a.lon != null);
  const groups = new Map();

  for (const a of direct) {
    const key = `${a.lat.toFixed(2)}|${a.lon.toFixed(2)}|${a.severity}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(a);
  }

  for (const items of groups.values()) {
    const first = items[0];
    const isClosed = first.severity === "CLOSED";
    const iconSvg = isClosed ? SVG_ICONS.closed : SVG_ICONS.work;
    const countText = items.length > 1 ? ` ${items.length}` : "";

    const icon = L.divIcon({
      className: "",
      html: `<div class="kgm-map-pin ${isClosed ? "kgm-map-pin-closed" : "kgm-map-pin-work"}">${iconSvg}${countText}</div>`,
      iconSize: [items.length > 1 ? 44 : 28, 24],
      iconAnchor: [items.length > 1 ? 22 : 14, 12],
    });

    const popupItems = items
      .slice(0, 6)
      .map(
        (it) => `
          <div style="margin-top:8px;padding-top:8px;border-top:1px solid #2a303b">
            <div style="font-weight:700;color:${isClosed ? "#fca5a5" : "#fde047"}">
              ${escapeHtml(it.road_code || it.kk_no || "KGM")} ${it.km_range ? `(${escapeHtml(it.km_range)})` : ""} ${escapeHtml(it.reason)}
            </div>
            <div style="margin-top:2px;color:#d1d5db">${escapeHtml(it.description)}</div>
          </div>
        `
      )
      .join("");

    const extra =
      items.length > 6 ? `<div style="margin-top:8px;color:#9aa3b2">+ ${items.length - 6} kayıt daha</div>` : "";
    const popupHtml = `
      <div class="popup-content">
        <div class="popup-title">KGM ${isClosed ? "trafiğe kapalı yol" : "yol çalışması"} (${items.length})</div>
        <div style="font-size:11px;color:#9aa3b2">${Math.round(first.km || 0)}. km koridoru, ${escapeHtml(first.branch)}</div>
        ${popupItems}${extra}
      </div>
    `;

    const marker = L.marker([first.lat, first.lon], {
      icon,
      zIndexOffset: isClosed ? 600 : 350,
    })
      .bindPopup(popupHtml)
      .addTo(state.kgmLayer);

    for (const it of items) {
      state.kgmMarkersByAlertId.set(it.id, marker);
    }
  }
}

function renderHeatmap() {
  const { data } = state;
  const show24h = document.getElementById("night-toggle").checked;
  const startH = show24h ? 0 : 6;
  const endH = show24h ? 23 : 20;

  const hours = [];
  for (let h = startH; h <= endH; h++) hours.push(h);

  const lookup = new Map();
  for (const ev of data.evaluations) {
    lookup.set(`${ev.date_str}|${ev.hour}`, ev);
  }

  state.visibleIsos = [];

  let html = '<table class="heatmap-table"><thead><tr><th scope="col" class="day-col">Gün</th>';
  for (const h of hours) {
    html += `<th scope="col">${String(h).padStart(2, "0")}</th>`;
  }
  html += "</tr></thead><tbody>";

  for (const ds of data.daily_summaries) {
    html += `<tr><th scope="row" class="day-col">${escapeHtml(ds.day_name_tr.slice(0, 3))} ${ds.date_str.slice(8)}</th>`;
    for (const h of hours) {
      const ev = lookup.get(`${ds.date_str}|${h}`);
      if (!ev) {
        html += '<td class="hm-td"><span class="hm-empty" aria-hidden="true">-</span></td>';
      } else {
        state.visibleIsos.push(ev.departure_iso);
        const meta = RISK_META[ev.risk_level];
        const isBest = ev.departure_iso === data.best_overall_iso ? " best-star" : "";
        html += `<td class="hm-td"><button
          type="button"
          class="hm-btn${isBest}"
          data-iso="${ev.departure_iso}"
          style="background:${meta.bg};color:${meta.text}"
          aria-label="${escapeHtml(ds.day_name_tr)} saat ${ev.departure_hm}, hava skoru ${ev.overall_score}, ${meta.label}"
          title="${escapeHtml(ds.day_name_tr)} ${ev.departure_hm}: ${ev.overall_score}/100 (${meta.label})"
        >${ev.overall_score}</button></td>`;
      }
    }
    html += "</tr>";
  }
  html += "</tbody></table>";

  const container = document.getElementById("heatmap-container");
  container.innerHTML = html;

  const buttons = Array.from(container.querySelectorAll(".hm-btn[data-iso]"));
  buttons.forEach((btn, idx) => {
    btn.addEventListener("click", () => {
      stopPlayback();
      selectDeparture(btn.dataset.iso, false, true);
    });
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" && idx + 1 < buttons.length) {
        e.preventDefault();
        buttons[idx + 1].focus();
        selectDeparture(buttons[idx + 1].dataset.iso, false, true);
      } else if (e.key === "ArrowLeft" && idx - 1 >= 0) {
        e.preventDefault();
        buttons[idx - 1].focus();
        selectDeparture(buttons[idx - 1].dataset.iso, false, true);
      }
    });
  });
}

function selectDeparture(iso, fitBounds, updateUrl) {
  const ev = state.evalByIso.get(iso);
  if (!ev) return;
  state.selectedIso = iso;

  const dayObj = state.data.daily_summaries.find((d) => d.date_str === ev.date_str);
  const dayLabel = dayObj ? `${dayObj.day_name_tr}, ${ev.date_str.slice(8)}.${ev.date_str.slice(5, 7)}` : ev.date_str;

  document.getElementById("active-time-label").textContent = `${dayLabel}, ${ev.departure_hm}`;
  document.getElementById("active-arrival-label").textContent =
    `Tahmini varış ${ev.arrival_hm}, stabilite ${ev.rank_score}`;

  const conf = getForecastConfidence(ev.date_str, state.data.daily_summaries);
  document.getElementById("active-confidence-badge").textContent = conf.short;
  document.getElementById("active-cap-badge").classList.toggle("hidden", !ev.hard_capped);
  applyScoreBadge(document.getElementById("active-score-badge"), ev.overall_score);

  // Darboğaz noktası (kilometre taşı formatı)
  const wpEval = ev.points[ev.worst_point_index];
  const wpMeta = state.data.sampled_points[ev.worst_point_index];

  document.getElementById("bottleneck-loc").innerHTML =
    `<span class="km-post">${Math.round(wpMeta.km)}. km</span>` +
    `${wpMeta.elevation_m} m rakım, geçiş ${wpEval.eta_hm} (${wpEval.temp_c}°C)`;

  const ul = document.getElementById("bottleneck-reasons");
  ul.innerHTML = "";
  const reasons = wpEval.reasons.length
    ? wpEval.reasons
    : ["Belirgin bir hava tehlikesi beklenmiyor."];
  for (const r of reasons) {
    const li = document.createElement("li");
    li.textContent = r;
    ul.appendChild(li);
  }
  if (wpEval.breakdown.night_multiplier > 1.0) {
    const li = document.createElement("li");
    li.textContent = `Gece sürüş çarpanı aktif (×${wpEval.breakdown.night_multiplier})`;
    ul.appendChild(li);
  }

  // Risk kırılımı (scaleX ile layout-free animasyon)
  const bars = [
    { label: "Buzlanma", val: wpEval.breakdown.ice },
    { label: "Kar / Tipi", val: wpEval.breakdown.snow },
    { label: "Sis / Görüş", val: wpEval.breakdown.visibility },
    { label: "Yağmur", val: wpEval.breakdown.rain },
    { label: "Yan rüzgar", val: wpEval.breakdown.wind },
  ];
  const barsEl = document.getElementById("breakdown-bars");
  barsEl.innerHTML = bars
    .map((b) => {
      const col = b.val >= 65 ? "#ef4444" : b.val >= 40 ? "#f97316" : b.val >= 20 ? "#eab308" : "#22c55e";
      const ratio = Math.max(0, Math.min(1, b.val / 100));
      return `
        <div class="bar-row">
          <span>${b.label}</span>
          <div class="bar-track"><div class="bar-fill" style="transform:scaleX(${ratio});background:${col}"></div></div>
          <span class="bar-val">${Math.round(b.val)}%</span>
        </div>
      `;
    })
    .join("");

  document.querySelectorAll(".day-item").forEach((el) => {
    const isSel = el.dataset.date === ev.date_str;
    el.classList.toggle("selected", isSel);
    el.setAttribute("aria-pressed", String(isSel));
  });
  document.querySelectorAll(".hm-btn[data-iso]").forEach((el) => {
    const isSel = el.dataset.iso === iso;
    el.classList.toggle("active", isSel);
    el.setAttribute("aria-pressed", String(isSel));
  });

  if (updateUrl) {
    syncUrl(
      {
        origin: document.getElementById("origin-input").value.trim(),
        destination: document.getElementById("dest-input").value.trim(),
        night: document.getElementById("night-toggle").checked,
        dep: iso,
      },
      false
    );
  }

  renderMapForEvaluation(ev, fitBounds);
  renderElevationChart(ev);
}

function renderMapForEvaluation(ev, fitBounds) {
  state.routeLayer.clearLayers();
  state.markerLayer.clearLayers();
  state.markersByIdx.clear();

  const { sampled_points: spList, route } = state.data;
  const geom = route.geometry;

  if (geom && geom.length >= 2) {
    const boundaries = [];
    for (let i = 0; i < spList.length - 1; i++) {
      boundaries.push((spList[i].km + spList[i + 1].km) / 2);
    }

    let currentIdx = 0;
    let chunkCoords = [[geom[0][0], geom[0][1]]];
    let chunkScore = ev.points[0].score;

    for (let g = 1; g < geom.length; g++) {
      const [lat, lon, km] = geom[g];
      while (currentIdx < boundaries.length && km > boundaries[currentIdx]) {
        currentIdx++;
      }
      const nextScore = ev.points[currentIdx].score;
      chunkCoords.push([lat, lon]);

      if (scoreToColor(nextScore) !== scoreToColor(chunkScore)) {
        L.polyline(chunkCoords, {
          color: scoreToColor(chunkScore),
          weight: 5.5,
          opacity: 0.94,
        }).addTo(state.routeLayer);
        chunkCoords = [[lat, lon]];
        chunkScore = nextScore;
      }
    }
    if (chunkCoords.length >= 2) {
      L.polyline(chunkCoords, {
        color: scoreToColor(chunkScore),
        weight: 5.5,
        opacity: 0.94,
      }).addTo(state.routeLayer);
    }

    if (fitBounds) {
      const latLngs = geom.map(([lat, lon]) => [lat, lon]);
      state.map.fitBounds(L.latLngBounds(latLngs), { padding: [32, 32] });
    }
  }

  for (let i = 0; i < spList.length; i++) {
    const sp = spList[i];
    const pe = ev.points[i];
    const isWorst = i === ev.worst_point_index;
    const isPeak = sp.reason === "ELEVATION_PEAK";
    const color = scoreToColor(pe.score);
    const visText =
      pe.visibility_m >= 1000 ? `${(pe.visibility_m / 1000).toFixed(1)} km` : `${pe.visibility_m} m`;

    const popupHtml = `
      <div class="popup-content">
        <div class="popup-title">
          ${Math.round(sp.km)}. km, ${sp.elevation_m} m${isPeak ? " (Geçit)" : ""}
        </div>
        <div style="color:${color};font-weight:700;margin-bottom:4px">
          Hava skoru ${pe.score}/100 (${RISK_META[scoreToLevel(pe.score)].label}), ETA ${pe.eta_hm}
        </div>
        <div class="popup-grid">
          <span>Sıcaklık: <b>${pe.temp_c}°C</b></span>
          <span>Çiğ noktası: <b>${pe.dew_point_c}°C</b></span>
          <span>Yağış: <b>${pe.precip_mm} mm</b></span>
          <span>Son 6s: <b>${pe.recent_precip_6h_mm} mm</b></span>
          <span>Kar: <b>${pe.snowfall_cm} cm/s</b></span>
          <span>Hamle: <b>${pe.wind_gust_kmh} km/s</b></span>
          <span>Görüş: <b>${visText}</b></span>
          <span>Gündüz: <b>${pe.is_day ? "Evet" : "Gece"}</b></span>
        </div>
        ${
          pe.reasons.length
            ? `<div style="margin-top:4px;color:#e5e7eb">${pe.reasons.map(escapeHtml).join("<br/>")}</div>`
            : '<div style="margin-top:4px;color:#86efac">Belirgin hava tehlikesi yok.</div>'
        }
      </div>
    `;

    let marker;
    if (isWorst) {
      const icon = L.divIcon({
        className: "",
        html: `<div class="bottleneck-marker" style="background:${color}"><svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M8 3.5v5.5"/><path d="M8 12.2v0.2"/></svg></div>`,
        iconSize: [24, 24],
        iconAnchor: [12, 12],
      });
      marker = L.marker([sp.lat, sp.lon], { icon, zIndexOffset: 500 }).addTo(state.markerLayer);
    } else if (isPeak) {
      const icon = L.divIcon({
        className: "",
        html: `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 2L14 13H2L8 2Z" fill="${color}" stroke="#0e1013" stroke-width="1.5"/></svg>`,
        iconSize: [16, 16],
        iconAnchor: [8, 8],
      });
      marker = L.marker([sp.lat, sp.lon], { icon, zIndexOffset: 200 }).addTo(state.markerLayer);
    } else {
      marker = L.circleMarker([sp.lat, sp.lon], {
        radius: sp.reason === "START" || sp.reason === "END" ? 7 : 4.5,
        fillColor: color,
        color: "#0e1013",
        weight: 1.5,
        fillOpacity: 0.95,
      }).addTo(state.markerLayer);
    }

    marker.bindPopup(popupHtml);
    state.markersByIdx.set(i, marker);
  }
}

function renderElevationChart(ev) {
  const container = document.getElementById("elevation-chart");
  const profile = state.data.route.elevation_profile;
  const spList = state.data.sampled_points;
  if (!profile || profile.length < 2) {
    container.innerHTML = "";
    return;
  }

  const W = 780;
  const H = 152;
  const pad = { top: 20, right: 16, bottom: 24, left: 46 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxKm = Math.max(1, state.data.route.total_distance_km);
  const maxElev = Math.max(300, ...profile.map((p) => p[1])) * 1.12;

  const xOf = (km) => pad.left + (km / maxKm) * plotW;
  const yOf = (elev) => pad.top + plotH - (elev / maxElev) * plotH;

  const boundaries = [];
  for (let i = 0; i < spList.length - 1; i++) {
    boundaries.push((spList[i].km + spList[i + 1].km) / 2);
  }
  const colorForKm = (km) => {
    let idx = 0;
    while (idx < boundaries.length && km > boundaries[idx]) idx++;
    return scoreToColor(ev.points[idx].score);
  };

  let slicesSvg = "";
  for (let i = 0; i < profile.length - 1; i++) {
    const [k1, e1] = profile[i];
    const [k2, e2] = profile[i + 1];
    const col = colorForKm((k1 + k2) / 2);
    const x1 = xOf(k1).toFixed(1);
    const y1 = yOf(e1).toFixed(1);
    const x2 = xOf(k2).toFixed(1);
    const y2 = yOf(e2).toFixed(1);
    const yBase = (pad.top + plotH).toFixed(1);
    slicesSvg += `<polygon points="${x1},${yBase} ${x1},${y1} ${x2},${y2} ${x2},${yBase}" fill="${col}" fill-opacity="0.22" />`;
    slicesSvg += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${col}" stroke-width="2.2" />`;
  }

  const ySteps = [0, Math.round(maxElev / 2 / 100) * 100, Math.round((maxElev * 0.88) / 100) * 100];
  let gridSvg = "";
  for (const val of ySteps) {
    const y = yOf(val).toFixed(1);
    gridSvg += `<line x1="${pad.left}" y1="${y}" x2="${W - pad.right}" y2="${y}" stroke="#2a303b" stroke-dasharray="3 3" />`;
    gridSvg += `<text x="${pad.left - 8}" y="${Number(y) + 3}" fill="#9aa3b2" font-size="11" text-anchor="end">${val} m</text>`;
  }

  for (let step = 0; step <= 4; step++) {
    const km = Math.round((maxKm * step) / 4);
    const x = xOf(km).toFixed(1);
    gridSvg += `<text x="${x}" y="${H - 6}" fill="#9aa3b2" font-size="11" text-anchor="middle">${km} km</text>`;
  }

  let dotsSvg = "";
  for (let i = 0; i < spList.length; i++) {
    const sp = spList[i];
    const pe = ev.points[i];
    const isWorst = i === ev.worst_point_index;
    const isPeak = sp.reason === "ELEVATION_PEAK";
    if (!isWorst && !isPeak && i !== 0 && i !== spList.length - 1) continue;

    const cx = xOf(sp.km).toFixed(1);
    const cy = yOf(sp.elevation_m).toFixed(1);
    const col = scoreToColor(pe.score);
    const r = isWorst ? 6 : 4.5;
    const aria = `${Math.round(sp.km)}. kilometre, ${sp.elevation_m} metre, skor ${pe.score}`;
    dotsSvg += `<circle class="elev-dot" tabindex="0" role="button" aria-label="${aria}" data-idx="${i}" cx="${cx}" cy="${cy}" r="${r}" fill="${col}" stroke="#ffffff" stroke-width="${isWorst ? 2 : 1.2}" />`;
    if (isWorst) {
      dotsSvg += `<text x="${cx}" y="${Math.max(12, Number(cy) - 10)}" fill="#f0f2f5" font-size="11" font-weight="700" text-anchor="middle">${sp.elevation_m} m (${pe.score})</text>`;
    }
  }

  document.getElementById("elev-active-summary").textContent =
    `Çıkış ${ev.departure_hm}, zirve ${state.data.route.max_elevation_m} m`;

  container.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Güzergah rakım ve risk grafiği">${gridSvg}${slicesSvg}${dotsSvg}</svg>`;

  const focusPointOnMap = (dot) => {
    const idx = Number(dot.dataset.idx);
    const sp = spList[idx];
    const marker = state.markersByIdx.get(idx);
    if (sp && marker) {
      state.map.setView([sp.lat, sp.lon], Math.max(state.map.getZoom(), 9), { animate: true });
      marker.openPopup();
    }
  };

  container.querySelectorAll(".elev-dot").forEach((dot) => {
    dot.addEventListener("click", () => focusPointOnMap(dot));
    dot.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        focusPointOnMap(dot);
      }
    });
  });
}

document.addEventListener("DOMContentLoaded", () => {
  populatePlacesDatalist();
  initMap();

  const originInput = document.getElementById("origin-input");
  const destInput = document.getElementById("dest-input");
  const nightToggle = document.getElementById("night-toggle");

  // İlk açılışta URL parametrelerini oku
  const initial = readUrlParams();
  originInput.value = initial.origin;
  destInput.value = initial.destination;
  nightToggle.checked = initial.night;

  document.getElementById("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const o = originInput.value.trim();
    const d = destInput.value.trim();
    if (!o || !d) {
      showError("Lütfen başlangıç ve varış şehirlerini girin.");
      return;
    }
    fetchAnalysis(o, d, { pushHistory: true });
  });

  document.getElementById("swap-btn").addEventListener("click", () => {
    const tmp = originInput.value;
    originInput.value = destInput.value;
    destInput.value = tmp;
  });

  nightToggle.addEventListener("change", () => {
    if (state.data) {
      fetchAnalysis(originInput.value.trim(), destInput.value.trim(), {
        targetDep: state.selectedIso?.slice(0, 16),
        pushHistory: false,
      });
    }
  });

  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      originInput.value = chip.dataset.from;
      destInput.value = chip.dataset.to;
      fetchAnalysis(chip.dataset.from, chip.dataset.to, { pushHistory: true });
    });
  });

  document.getElementById("jump-best-btn").addEventListener("click", () => {
    if (state.data) {
      stopPlayback();
      selectDeparture(state.data.best_overall_iso, true, true);
    }
  });

  document.getElementById("share-btn").addEventListener("click", async () => {
    const label = document.getElementById("share-btn-label");
    try {
      await navigator.clipboard.writeText(window.location.href);
      label.textContent = "Kopyalandı";
      setTimeout(() => {
        label.textContent = "Paylaş";
      }, 2000);
    } catch {
      label.textContent = "URL hazır";
      setTimeout(() => {
        label.textContent = "Paylaş";
      }, 2000);
    }
  });

  document.getElementById("play-btn").addEventListener("click", () => {
    if (!state.visibleIsos.length) return;
    if (state.playTimer) {
      stopPlayback();
      return;
    }
    const btn = document.getElementById("play-btn");
    document.getElementById("play-btn-label").textContent = "Durdur";
    document.getElementById("play-icon").innerHTML = '<rect x="3" y="3" width="4" height="10"/><rect x="9" y="3" width="4" height="10"/>';
    btn.classList.add("playing");

    let pos = Math.max(0, state.visibleIsos.indexOf(state.selectedIso));
    state.playTimer = setInterval(() => {
      pos = (pos + 1) % state.visibleIsos.length;
      selectDeparture(state.visibleIsos[pos], false, false);
    }, 650);
  });

  document.querySelectorAll(".kgm-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.activeKgmTab = tab.dataset.scope;
      document.querySelectorAll(".kgm-tab").forEach((t) => {
        const isActive = t === tab;
        t.classList.toggle("active", isActive);
        t.setAttribute("aria-selected", String(isActive));
      });
      renderKgmPanel();
    });
  });

  document.getElementById("kgm-layer-toggle").addEventListener("change", () => {
    renderKgmMapLayer();
  });

  // Tarayıcı geri/ileri tuşu desteği
  window.addEventListener("popstate", () => {
    const p = readUrlParams();
    originInput.value = p.origin;
    destInput.value = p.destination;
    nightToggle.checked = p.night;
    fetchAnalysis(p.origin, p.destination, { targetDep: p.dep, pushHistory: false });
  });

  fetchAnalysis(initial.origin, initial.destination, {
    targetDep: initial.dep,
    pushHistory: false,
  });
});
