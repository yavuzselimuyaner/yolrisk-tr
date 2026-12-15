# YolRisk TR

Türkiye içi uzun yol güzergahları için **7 günlük zaman-kaymalı hava, buzlanma ve KGM canlı yol durumu** analiz aracı.

Standart navigasyon uygulamaları yalnızca mevcut anın trafiğini gösterir. **YolRisk TR**, başlangıç ve varış şehri arasındaki rotanın yüksek rakımlı geçitlerini tespit eder, önümüzdeki 7 gün boyunca her saat başı yola çıkılması durumunda hangi geçitten **hangi saatte** geçileceğini simüle eder ve en güvenli/stabil çıkış penceresini belirler.

## Özellikler

- **3 Aşamalı Kritik Rota Örneklemesi (`yol_durumu/sampler.py`):** OSRM'den gelen binlerce koordinatı yalnızca sabit km aralıklarıyla değil, kayan pencereli çıkıntı eşiği (*topographic prominence*) ile gerçek dağ geçitlerini (`ELEVATION_PEAK`), dinamik aralıkları (`INTERVAL`) ve yüksek tırmanış/iniş kesimlerini yakalayarak ~15–26 kritik noktaya indirger; `< 10 km` yakın çakışmaları rakım önceliğiyle temizler.
- **Zaman Kaydırma ve Mola/Gecikme Penceresi (`yol_durumu/planner.py`):** Her kontrol noktasının hava durumu çıkış saatine göre değil, tahmini geçiş anına (`ETA`) göre değerlendirilir. 3. saatten sonraki kesimlere `+1 saat` mola/yavaşlama payı eklenerek penceredeki en riskli saat baz alınır.
- **5 Bileşenli Noisy-OR Risk Motoru (`yol_durumu/risk_engine.py`):**
  - **Buzlanma:** Donan yağmur (`WMO 56/57/66/67`), son 6 saatlik yağış/taze kar sonrası donma, çiğ noktası farkına dayalı gizli buzlanma/kırağı ve erime-donma.
  - **Kar & Tipi:** Aktif kar yağışı, son 6 saatlik taze kar birikimi ve kar + kuvvetli rüzgar hamlesi etkileşimi.
  - **Görüş / Sis:** Görüş mesafesi + WMO sis/kırağılı sis kodları.
  - **Yağmur / Sağanak** ve **Yan Rüzgar Hamlesi (`wind_gusts_10m`)**.
  - Alt riskler olasılıksal **Noisy-OR** ($R = 1 - \prod(1 - r_i)$) ile birleştirilir; gece sürüşünde aktif risk varsa `×1.15` çarpanı uygulanır.
- **Darboğaz Ağırlıklı Skor + Stabilite Sıralaması:** Rota skoru `0.70 * min + 0.30 * ağırlıklı_ortalama` olarak hesaplanır; herhangi bir kesim `< 25` ise genel skor `35` ile sınırlanır (*hard-cap*). Öneri sıralamasında tahmin kayması koruması için komşu saatler (`0.70·S(t) + 0.15·S(t-1) + 0.15·S(t+1)`) hesaba katılır.
- **KGM Canlı Kapalı Yol & Yol Çalışması Entegrasyonu (`yol_durumu/kgm.py`):** KGM'nin resmi `TrafigeKapaliYollar`, `GunlukYolDurumuBulteni` ve bölge bazlı `CalismaYapilanYollar` sayfalarını 30 dk önbellekli parse eder; OSRM karayolu kodları (`O-4`, `D100`, `D200`, `D750`) + geçilen KGM Bölge No + ters-yön il filtresi ile çift doğrulamalı eşleştirir.
- **İnteraktif Web Arayüzü (`api.py`, `static/`):** Risk renkli Leaflet harita, Türkiye otoyol/devlet yolu kalkan rozetleri, tıklanabilir SVG rakım profili, klavye destekli 7 gün × saat karar matrisi, zaman akışı oynatıcısı, URL paylaşımı ve 81 il/ilçe otomatik tamamlama.

## Veri Kaynakları (API Key Gerektirmez)

| Veri | Kaynak |
|---|---|
| Geocoding (TR) | Open-Meteo Geocoding API |
| Rota, süre, yol kodları | OSRM (`router.project-osrm.org`, OpenStreetMap) |
| Rakım profili | Open-Meteo Elevation API (Copernicus DEM) |
| 7 günlük saatlik hava (rakım düzeltmeli) | Open-Meteo Forecast API (ECMWF / ICON) |
| Kapalı yollar ve yol çalışmaları | Karayolları Genel Müdürlüğü (`kgm.gov.tr`) |

## Kurulum ve Çalıştırma

```bash
pip install -r requirements.txt
```

### Web Arayüzü (FastAPI + Leaflet)

```bash
python -m uvicorn api:app --host 127.0.0.1 --port 8000 --reload
```

Tarayıcıda `http://127.0.0.1:8000` adresini açın.

### Komut Satırı (CLI)

```bash
python cli.py Ankara İstanbul
python cli.py Ankara Erzurum --points
python cli.py Ankara Samsun --days 7 --min-hour 6 --max-hour 20
```

### Testler

```bash
python -m unittest discover -s tests -v
```

## Proje Yapısı

```text
yol-durumu/
├── api.py                  # FastAPI sunucusu, GZip + 10 dk TTL cache
├── cli.py                  # Komut satırı analiz aracı
├── yol_durumu/
│   ├── models.py           # Veri modelleri ve enum'lar
│   ├── routing.py          # Geocoding, OSRM rota/yol kodları, rakım profili
│   ├── sampler.py          # 3 aşamalı kritik rota örnekleme algoritması
│   ├── weather.py          # Open-Meteo batch istemcisi (past_days=1, rakım düzeltmeli)
│   ├── risk_engine.py      # 5 alt risk + Noisy-OR + gece çarpanı
│   ├── kgm.py              # KGM HTML parser, 30 dk cache ve koridor eşleştirme
│   └── planner.py          # Zaman kaydırma, hibrit skor ve 7 günlük öneri motoru
├── static/                 # Vanilla HTML/CSS/JS + Leaflet web arayüzü
└── tests/
    └── test_core.py        # Offline deterministik unit testler
```
