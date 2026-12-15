# unslop-anything Chart — YolRisk TR

- **Product:** Türkiye uzun yol sürücüleri için 7 günlük zaman-kaymalı hava, buzlanma ve KGM canlı yol durumu karar aracı.
- **Stack:** FastAPI (Python) + vanilla HTML/CSS/JS + Leaflet (CARTO Dark tiles).
- **Platforms:** Web (desktop + mobile browser).
- **Top tasks:**
  1. Başlangıç ve varış şehri seçip önümüzdeki 7 gün içinde en güvenli çıkış gününü ve saat penceresini bulmak.
  2. Harita, rakım profili ve saatlik matris üzerinden belirli bir çıkış saatindeki darboğaz geçidini ve KGM kapalı/çalışmalı yolları incelemek.
- **Brand & visual direction:**
  - Palette: Koyu asfalt/kokpit (`#0e1013` / `#15181d`), ana aksiyon kehribarı (`#f59e0b`), semantik 4 seviyeli risk skalası.
  - Type: Platform sistem fontu + tabular rakamlar + karayolu kodları için monospace.
  - Signature: Türkiye otoyol (yeşil) ve devlet yolu (mavi) kalkan rozetleri + kilometre taşı geçit gösterimi.
- **Accepted exceptions:**
  - `Leaflet` harita altlığı (`dark_all` CARTO tiles) ve Leaflet içi popup sınıfları.
- **Visits:** on
