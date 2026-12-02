# LAPORAN SISTEM CAPTURE DATA ORDERBOOK, RUNNING TRADE, DAN BROKER SUMMARY REALTIME

- **Dosen Pengampu:** Prof. Dr. I Made Sukarsa, S.T., M.T.
- **Disusun Oleh:** [Nama Lengkap Mahasiswa] ([NIM])
- **Mata Kuliah:** Pangkalan Data A
- **Program Studi:** PROGRAM STUDI SARJANA TEKNOLOGI INFORMASI — FAKULTAS TEKNIK, UNIVERSITAS UDAYANA (2026)

---

# 1 Gambaran Umum dan Ruang Lingkup

Laporan ini memaparkan perancangan, arsitektur pangkalan data, implementasi, serta evaluasi kinerja sistem perekaman data pasar modal Bursa Efek Indonesia (**IDX Data Capture**) yang mencakup tiga jenis data perdagangan utama, yaitu **Orderbook** (*bid* dan *offer* multi-level), **Running Trade** (*Time & Sales* transaksi *matched*), serta **Broker Summary** (*Broksum*) untuk seluruh emiten BEI. Sistem dibangun dengan pendekatan *Polyglot Persistence* dan terorkestrasi penuh di dalam enam kontainer Docker agar berjalan konsisten lintas perangkat.

Pemilihan arsitektur terdistribusi berbasis **PostgreSQL 16**, **Redis 7**, dan **Python Asyncio** dilatarbelakangi oleh keterbatasan basis data lokal berkas tunggal (seperti SQLite) yang rentan mengalami galat `database is locked` ketika operasi penulisan (*insert*) paralel berfrekuensi tinggi berlangsung bersamaan dengan perintah pengosongan tabel (`TRUNCATE`). Dengan memisahkan penyimpanan analitik persisten di PostgreSQL dan koordinasi *in-memory* (penguncian selektif, *rate limiter*, serta *Pub/Sub*) di Redis, sistem mampu merekam data perdagangan secara serentak tanpa mengorbankan integritas maupun kelancaran transaksi.

Ruang lingkup fungsionalitas dan data yang ditangani oleh sistem bersumber dari platform Stockbit (`stockbit.com` dan `exodus.stockbit.com`) serta API publik BEI, yang meliputi lima pilar utama berikut:

1. **Dynamic Orderbook Capture (`1 Ticker = 1 Tabel`):** Perekaman antrean penawaran beli (*bid*) dan jual (*offer*) dengan kedalaman baris konfigurabel (`1` hingga `12` level, bawaan konfigurasi `10` level) ke dalam tabel terisolasi pada skema `orderbook.ob_<ticker>`, dilengkapi deduplikasi *snapshot* berbasis hash MD5 dan mekanisme *Safe Truncate* melalui *Per-Ticker Pause Lock* di Redis (`<80 ms`).
2. **Running Trade (`Time & Sales`) Berpartisi Harian & Analitik HAKA/HAKI:** Penarikan transaksi *done/matched* berkecepatan tinggi menggunakan kursor inkremental `trade_number`, konversi zona waktu `Asia/Jakarta` (WIB) ke `Asia/Makassar` (WITA), *micro-batching* asinkron setiap `400 ms`, penyimpanan pada tabel berpartisi rentang tanggal (`public.running_trades_YYYYMMDD`), serta penyiaran langsung ke antarmuka melalui WebSocket `/ws/running-trade`.
3. **Multi-Worker Broker Summary (~900+ Emiten BEI):** Mencakup **Job 1 (Historical Backfill)** untuk menarik riwayat `x` hari bursa dalam granularitas harian (*daily grain*), **Job 2 (Daily Closing / EOD)** yang berjalan otomatis setiap Senin–Jumat pukul `18:30 WITA` beserta *Readiness Probe* (pengecekan kesiapan rilis data penutupan Stockbit), serta fitur **Resume Failed Tickers** berbasis catatan log `public.job_task_logs`.
4. **Manajemen Sesi Hybrid JWT Stockbit & Mode Simulasi Offline:** Mendukung pembaruan Bearer Token JWT secara otomatis sebelum masa berlaku (`exp`) habis melalui kontainer `auth-service` berbasis **Playwright** (*persistent browser profile* di `./data/auth_state`), input manual token melalui antarmuka web, serta opsi simulasi realistis untuk keperluan pengujian di luar jam bursa.
5. **Penjadwalan Otomatis Jam Bursa WITA & Dashboard Monitoring:** Orkestrasi *cron* otomatis lintas kontainer melalui *Redis Command Bus* untuk sinkronisasi emiten (`08:30 WITA`), pemangkasan partisi kadaluarsa (`08:35 WITA`), sesi *intraday* Senin–Kamis dan khusus Jumat, serta pemantauan visual 6 halaman pada antarmuka web React bergaya TailAdmin.

# 2 Tools dan Teknologi

## 2.1 Sumber Data dan Manajemen Sesi Autentikasi

1. **Stockbit Web dan Exodus API (`exodus.stockbit.com`):** Sumber utama data pasar modal BEI melalui *endpoint* `/marketdetectors/{ticker}` untuk Broker Summary, `/company-price-feed/v2/orderbook/companies/{ticker}` untuk Orderbook, `/order-trade/running-trade` untuk Running Trade, dan `/emitten/company-list` (dengan *fallback* publik `idx.co.id` serta *seed* bawaan) untuk daftar emiten aktif.
2. **Playwright Chromium v1.49.1 (`auth-service` & `scripts/login_stockbit.py`):** Digunakan untuk mengelola sesi login persisten Stockbit (`data/auth_state/browser_profile` dan `storage_state.json`). Kontainer `auth-service` berbasis *image* `mcr.microsoft.com/playwright/python:v1.49.1-noble` membuka peramban *headless* untuk menyadap Bearer Token JWT dari *header* HTTP, *cookie* `sb_social_access_token`, maupun `localStorage` secara otomatis.
3. **Hybrid JWT Manager (`backend/app/auth/jwt_manager.py`):** Pustaka dekoder *payload* JWT berbasis `base64` dan `json` untuk membaca klaim `exp`, `iat`, `email`, `username`, dan `sub` secara aman tanpa memerlukan *secret key*, sekaligus menyimpan pratinjau token dan riwayat validasinya ke Redis serta tabel audit `public.auth_sessions`.

## 2.2 Backend Asinkron dan Penjadwalan (`backend/requirements.txt`)

1. **Python 3.12 (`python:3.12-slim`):** Lingkungan eksekusi utama seluruh layanan *backend* dan *scheduler* dengan dukungan `asyncio` serta pustaka standar `zoneinfo`, `hashlib`, `csv`, dan `re`.
2. **FastAPI (`>=0.115.0`) dan Uvicorn (`>=0.32.0`):** Kerangka kerja REST API asinkron beserta dokumentasi OpenAPI interaktif (`/docs`), dua kanal WebSocket waktu nyata (`/ws/live` dan `/ws/running-trade`), serta manajemen siklus hidup aplikasi (`lifespan`).
3. **HTTPX (`httpx[http2]>=0.28.0`):** Klien HTTP/2 asinkron dengan *connection pooling* (`max_connections=60`, `max_keepalive_connections=30`) yang dipakai secara bersama oleh seluruh *worker* paralel.
4. **Tenacity (`>=9.0.0`):** Pustaka ketahanan jaringan untuk melakukan *exponential backoff retry* otomatis (maksimal `3` kali percobaan) saat API eksternal mengembalikan kode status HTTP `429` (*Too Many Requests*) atau galat server `5xx`.
5. **APScheduler (`>=3.10.4`):** Penjadwal tugas asinkron independen pada kontainer `scheduler` yang dikunci ke zona waktu IANA `Asia/Makassar` (WITA).
6. **Pydantic v2 (`>=2.10.0`), PyYAML (`>=6.0.2`), dan Pytest (`>=8.3.0` + `pytest-asyncio>=0.24.0`):** Digunakan untuk validasi skema permintaan/respons API, pembacaan serta penyimpanan berkas `config/config.yaml`, dan eksekusi *unit test* otomatis.

## 2.3 Pangkalan Data Multi-Schema dan In-Memory Store

1. **PostgreSQL 16 (`postgres:16-alpine`):** Basis data relasional utama (`stockbit_capture`) yang menerapkan pemisahan dua skema (`public` dan `orderbook`), kolom komputasi tersimpan (`GENERATED ALWAYS AS ... STORED`), tipe semi-terstruktur `JSONB`, *declarative range partitioning* (`PARTITION BY RANGE (trade_date)`), dan operasi `INSERT ... ON CONFLICT` (*atomic UPSERT*).
2. **SQLAlchemy 2.0 Async (`sqlalchemy[asyncio]>=2.0.36`) dan `asyncpg` (`>=0.30.0`):** Lapisan ORM asinkron dan penggerak (*driver*) biner PostgreSQL berkecepatan tinggi dengan konfigurasi *connection pool* `pool_size=20`, `max_overflow=30`, dan `pool_pre_ping=True`.
3. **Redis 7 (`redis:7-alpine`, `--appendonly yes` & `redis>=5.2.0`):** Penyimpanan *in-memory* dengan persistensi AOF untuk empat peran vital: pembatas laju terdistribusi (*sliding-second rate limiter*), pengunci jeda per emiten sebelum `TRUNCATE`, *cache* token JWT + status *scheduler*, serta bus pesan *Pub/Sub* lintas kontainer.
4. **Streaming CSV Export Engine:** Pembangkit berkas `.csv` langsung dari *stream* memori pada *endpoint* `/api/broksum/export.csv`, `/api/orderbook/export/{ticker}.csv`, dan `/api/running-trade/export.csv`.

## 2.4 Frontend Web Monitoring dan Reverse Proxy (`frontend/package.json`)

1. **Node.js 22 (`node:22-alpine`) dan Vite (`^6.1.0`):** Lingkungan pembangunan statis (*production bundler*) untuk mengompilasi aplikasi React TypeScript menjadi berkas statis optimal.
2. **React 19 (`^19.0.0`), React Router DOM (`^7.1.5`), dan TypeScript (`~5.7.3`):** Kerangka antarmuka *Single Page Application* (SPA) bertipe statis dengan 6 rute utama dan pemeriksaan tipe ketat (`tsc -b` / `npx tsc --noEmit`).
3. **Tailwind CSS v4 (`^4.0.6` + `@tailwindcss/vite`) dan Lucide React (`^0.475.0`):** Sistem tata letak responsif bergaya TailAdmin yang mendukung tiga mode tema (`System`, `Light`, `Dark`) melalui pengendalian `<meta name="color-scheme">` dan `localStorage` (`color-scheme`).
4. **Nginx 1.27 (`nginx:1.27-alpine`):** *Web server* sekaligus *reverse proxy* pada port `8080:80` yang dikonfigurasi dengan *dynamic Docker DNS resolver* `127.0.0.11 valid=10s` agar pemuatan ulang kontainer `backend-api` tidak pernah memicu galat *502 Bad Gateway*.

## 2.5 Orkestrasi Kontainer, Konfigurasi Dinamis, dan Pengujian Otomatis

1. **Docker Compose (6 Layanan Terisolasi):** Menghubungkan `postgres`, `redis`, `backend-api`, `scheduler`, `auth-service`, dan `frontend-ui` pada jaringan jembatan `stockbit_net` dilengkapi *healthcheck* berurutan.
2. **Konfigurasi Tiga Arah (`config/config.yaml`, `public.system_settings`, dan Redis):** Seluruh parameter operasional dapat disunting dari berkas YAML ataupun Web UI, lalu disimpan persisten di tabel `system_settings` agar tidak hilang saat kontainer dibangun ulang serta langsung disinkronkan ke kontainer `scheduler` lewat sinyal `reload_settings`.
3. **Pipeline Continuous Integration (`.github/workflows/ci.yml`):** Memvalidasi eksekusi `pytest -v` untuk *backend*, `npm run build` untuk *frontend*, serta `docker compose config -q` untuk topologi kontainer.

# 3 Alur Kerja Sistem

Secara arsitektural, sistem memisahkan tanggung jawab menjadi enam kontainer independen agar kegagalan atau beban puncak pada satu subsistem tidak melumpuhkan subsistem lainnya. Kontainer `auth-service` menjaga validitas kredensial JWT di Redis, kontainer `scheduler` mengirimkan instruksi jadwal berbasis zona waktu WITA melalui *Redis Command Bus* dan memicu penarikan *End-of-Day* (EOD), kontainer `backend-api` mengeksekusi seluruh *worker* penarikan data dan melayani REST/WebSocket, sedangkan `postgres` dan `redis` berfungsi sebagai tulang punggung penyimpanan data persisten serta koordinasi asinkron. Arsitektur besar interaksi antarkontainer ditunjukkan pada **Gambar 3.1**.

![Gambar 3.1 Gambaran Besar Arsitektur 6 Container Sistem Data Capture IDX](./assets/fig_3_1_arsitektur_sistem.png)

**Gambar 3.1 Gambaran Besar Arsitektur 6 Container Sistem Data Capture IDX**

## 3.1 Alur Capture Realtime Dynamic Orderbook dan Running Trade

Perekaman data pasar *intraday* secara waktu nyata dijalankan oleh dua *engine* asinkron paralel di dalam `backend-api`, yakni `OrderbookEngine` dan `RunningTradeEngine`. Keduanya dapat dipicu secara manual oleh pengguna melalui antarmuka web ataupun dinyalakan secara otomatis oleh `scheduler` saat sesi perdagangan BEI dimulai, sebagaimana digambarkan pada **Gambar 3.2**.

### 3.1.1 Dynamic Orderbook Engine (`orderbook_collector.py`)

`OrderbookEngine` memindai seluruh daftar emiten target (baik mode `watchlist` maupun `all_active`) secara paralel menggunakan `asyncio.Semaphore` berkapasitas `15` *worker* (`orderbook_concurrency: 15`) dengan interval bawaan `2,0` detik. Setiap *snapshot* dari Stockbit dipotong baris *Bid/Ask*-nya sesuai parameter dinamis `max_levels` (`1–12` baris), kemudian dihitung nilai *hash* MD5 dari struktur *levels* yang sudah diurutkan. Apabila `deduplicate_unchanged` aktif dan *hash* identik dengan siklus sebelumnya, penyisipan ke PostgreSQL dilewati (`DEDUP_SKIPPED`) guna menghemat ruang simpan.

Sebelum menyisipkan baris ke tabel khusus emiten `orderbook.ob_<ticker>`, *worker* terlebih dahulu memeriksa kunci pengaman Redis (`stockbit:ob:pause:{TICKER}`). Ketika pengguna menjalankan operasi `TRUNCATE` pada satu saham, fungsi `acquire_ticker_truncate_lock()` menetapkan kunci jeda di Redis dan menunggu `<80 ms` agar transaksi tulis yang sedang berjalan tuntas dengan bersih, baru mengeksekusi `TRUNCATE TABLE orderbook.ob_<ticker> RESTART IDENTITY`. Dengan desain ini, pengosongan tabel satu saham tidak pernah mengganggu *worker* yang tengah menginjeksi puluhan saham lainnya.

### 3.1.2 High-Throughput Running Trade Engine (`running_trade_collector.py`)

`RunningTradeEngine` menarik aliran transaksi *matched* dari *endpoint* `/order-trade/running-trade` setiap `1,0` detik dengan pembagian gugus maksimal `35` simbol per permintaan (`MAX_SYMBOLS_PER_POLL = 35`) serta filter batas lot minimum (`min_lot`, bawaan `100` lot). Sistem memelihara penanda batas tinggi (*high-water mark*) berbasis `trade_number` per hari agar penarikan bersifat inkremental dan hanya memproses transaksi yang benar-benar baru (*cursor pagination* hingga `max_pages_per_cycle`).

Waktu eksekusi dari API Stockbit yang berformat WIB (`Asia/Jakarta`) dikonversi terlebih dahulu menjadi WITA (`Asia/Makassar`) pada kolom `trade_date` dan `executed_at`. Transaksi baru segera disiarkan lewat kanal Redis `RT_STREAM_CHANNEL` menuju klien WebSocket `/ws/running-trade`, sekaligus dimasukkan ke *buffer* memori `_buffer`. Tugas latar belakang `_flush_loop()` mengosongkan *buffer* setiap `400 ms` secara *micro-batching* (potongan `200` baris), membuat partisi harian `public.running_trades_YYYYMMDD` bila belum tersedia, lalu menyisipkan data secara idempoten dengan `ON CONFLICT (trade_date, ticker, trade_number) DO NOTHING`.

![Gambar 3.2 Flowchart Capture Realtime Dynamic Orderbook dan Running Trade](./assets/fig_3_2_flowchart_orderbook_rt.png)

**Gambar 3.2 Flowchart Capture Realtime Dynamic Orderbook dan Running Trade**

## 3.2 Alur Capture Multi-Worker Broker Summary (Broksum)

### 3.2.1 Pemicu Job 1 (Historical Backfill) dan Job 2 (Daily EOD)

Penarikan data Broker Summary dibagi menjadi dua jenis pekerjaan (*job*) yang dicatat ke dalam tabel induk `public.job_runs`. **Job 1 (`BROKSUM_HISTORICAL`)** menarik data historis hingga `x` hari bursa ke belakang (bawaan `30` hari, mengecualikan akhir pekan dan hari libur nasional BEI melalui `get_previous_trading_days()`), sedangkan **Job 2 (`BROKSUM_EOD`)** menarik data penutupan hari perdagangan berjalan bagi seluruh emiten aktif untuk tiga segmen investor sekaligus (`ALL`, `FOREIGN`, `DOMESTIC`) pada papan Reguler (`RG`).

### 3.2.2 Verifikasi Ketersediaan Data Penutupan (`Readiness Probe`)

Karena sesi perdagangan BEI berakhir pukul `17:15 WITA` sementara rekapitulasi Broker Summary pada server Stockbit umumnya baru tersedia pukul `18:00–19:00 WITA`, Job 2 EOD dilengkapi mekanisme `check_eod_data_readiness()`. Sebelum membanjiri antrean ratusan emiten, sistem menguji maksimal empat emiten likuid utama (`BBCA`, `BBRI`, `BMRI`, `TLKM`). Apabila minimal dua emiten sudah memiliki data penutupan hari tersebut, penarikan penuh segera dimulai; jika belum siap (`DATA_NOT_READY`), `scheduler` otomatis menunda dan menguji ulang setiap `10` menit hingga batas pukul `21:00 WITA`.

### 3.2.3 Eksekusi Paralel HTTP/2 dan Distributed Rate Limiter Redis

Seluruh pasangan tugas `(ticker, trade_date)` dieksekusi oleh `10` *async worker* paralel (`broksum_concurrency: 10`) yang dikendalikan oleh `acquire_rate_limit_slot()` di Redis. Pengatur laju terdistribusi berbasis jendela geser per detik (*sliding-second counter* dengan `EXPIRE 2` detik) memastikan permintaan global ke API Stockbit tidak melebihi batas aman (`8` permintaan/detik). Jika respons mengembalikan status `401/403`, klien segera memicu `request_playwright_refresh()`; sementara status `429` atau `5xx` ditangani dengan *exponential backoff* via `tenacity`.

### 3.2.4 Normalisasi, Atomic Bulk UPSERT, dan Resume Failed Tickers

Fungsi `normalize_broksum_payload()` menggabungkan daftar `brokers_buy` dan `brokers_sell` berdasarkan `broker_code` sehingga nilai *gross* maupun *net* tiap sekuritas terhitung akurat, sekaligus menghitung `top1_net_val`, `top3_net_val`, `top5_net_val`, `bandar_score`, dan label `bandar_action` (`Big Acc`, `Acc`, `Neutral`, `Dist`, `Big Dist`). Data disimpan melalui PostgreSQL *Atomic UPSERT* (`ON CONFLICT DO UPDATE`) ke `broker_summary_meta` dan `broker_summary_daily`. Status eksekusi serta lama eksekusi tiap emiten (`duration_ms`) direkam ke `public.job_task_logs`, sehingga apabila ada sebagian tugas yang gagal (*status* `PARTIAL`), fitur `resume_failed_broksum_tasks()` hanya mengulang emiten berstatus `FAILED` tanpa mengulang tugas yang telah sukses (**Gambar 3.3**).

![Gambar 3.3 Flowchart Multi-Worker Broker Summary, Readiness Probe, dan Resume Failed](./assets/fig_3_3_flowchart_broksum.png)

**Gambar 3.3 Flowchart Multi-Worker Broker Summary, Readiness Probe, dan Resume Failed**

## 3.3 Alur Penjadwalan Otomatis Bursa WITA dan Auto-Refresh Sesi JWT

Kontainer `scheduler` (`scheduler_runner.py`) memisahkan seluruh tugas berbasis waktu ke dalam jadwal `Asia/Makassar` (WITA), meliputi sinkronisasi master emiten (`08:30 WITA`), pembersihan partisi *Running Trade* yang melebihi umur `retention_days` (`08:35 WITA`), penyalaan dan penghentian otomatis perekaman *intraday* yang membedakan jadwal Senin–Kamis (`09:55–13:02` dan `14:28–17:16 WITA`) dengan jadwal khusus Jumat (`09:55–12:32` dan `14:58–17:16 WITA`), serta eksekusi EOD pukul `18:30 WITA`. Koordinasi lintas kontainer dilakukan melalui kanal Redis `ENGINE_CMD_CHANNEL` dan pengiriman *heartbeat* setiap `15` detik.

Di sisi lain, kontainer `auth-service` (`playwright_refresher.py`) menjalankan *daemon* yang memeriksa sisa masa berlaku JWT setiap `120` detik maupun saat menerima sinyal darurat dari kanal `REFRESH_TRIGGER_CHANNEL`. Jika token belum tersedia atau sisa masa aktifnya kurang dari `10` menit (`needs_refresh`), Playwright membuka sesi persisten Chromium di `/app/data/auth_state/storage_state.json`, mengunjungi halaman emiten `BBCA`, mengekstrak Bearer JWT terbaru, memperbarui *cache* Redis, dan mencatat riwayat audit ke `public.auth_sessions` (**Gambar 3.4**).

![Gambar 3.4 Flowchart Penjadwalan Otomatis Bursa WITA dan Auto-Refresh Sesi JWT](./assets/fig_3_4_flowchart_scheduler_auth.png)

**Gambar 3.4 Flowchart Penjadwalan Otomatis Bursa WITA dan Auto-Refresh Sesi JWT**

## 3.4 Alur Antarmuka Monitoring, Agregasi Multi-Hari, dan Analitik HAKA/HAKI

Antarmuka web yang diakses pada `http://localhost:8080` langsung membuka sambungan WebSocket `/ws/live` di komponen `AppLayout` untuk menerima siaran progres pekerjaan, pembaruan token, dan peringatan sistem secara seketika. Pengguna dapat menavigasi enam halaman fungsional untuk memicu penarikan data, melakukan analisis agregasi *Broker Summary* rentang `x` hari langsung via SQL, memantau *Orderbook* maupun *Running Trade* *real-time*, mengaudit log latensi *worker*, hingga mengatur parameter sistem (**Gambar 3.5**).

![Gambar 3.5 Flowchart Antarmuka Monitoring Web, Agregasi SQL, dan Ekspor CSV](./assets/fig_3_5_flowchart_dashboard.png)

**Gambar 3.5 Flowchart Antarmuka Monitoring Web, Agregasi SQL, dan Ekspor CSV**

# 4 Hasil Implementasi

## 4.1 Modul Backend, Collector, dan Endpoint REST/WebSocket

### 4.1.1 `backend/app/main.py` dan `backend/app/config.py`

Menjadi titik masuk utama server **FastAPI** (`Stockbit IDX Data Capture API`). Fungsi `lifespan` pada `main.py` mengeksekusi migrasi skema *runtime* secara idempoten (`ensure_runtime_schema()`), memulihkan konfigurasi terbaru dari tabel `public.system_settings`, mendaftarkan delapan *router* API, dan menjalankan tugas latar `_engine_command_listener()` yang mendengarkan perintah `start`, `stop`, `reload_settings`, serta `prune_rt_partitions` dari kontainer `scheduler`. Sementara itu, `config.py` menyinkronkan skema konfigurasi Pydantic dari berkas `config/config.yaml`.

### 4.1.2 `backend/app/database.py` dan `backend/app/models.py`

`database.py` menginisialisasi `AsyncEngine` SQLAlchemy dengan `pool_size=20` dan `max_overflow=30`, serta menyediakan pengelola DDL dinamis untuk tabel *Orderbook* (`ensure_orderbook_table()`, `list_orderbook_tables()`) maupun partisi harian *Running Trade* (`ensure_running_trade_partition()`, `list_running_trade_partitions()`, `prune_old_running_trade_partitions()`). Demi mencegah serangan *SQL Injection* pada pembentukan nama tabel dinamis, seluruh kode saham wajib lolos validasi regex ketat `^[A-Z0-9]{2,12}$` melalui `sanitize_ticker()`, sedangkan nama partisi divalidasi dengan regex `^running_trades_(\d{8})$`. `models.py` mendefinisikan sembilan kelas ORM SQLAlchemy 2.0 untuk tabel pada skema `public`.

### 4.1.3 `backend/app/redis_client.py`

Mengelola kolam koneksi `redis.asyncio` beserta fungsi primitif koordinasi terdistribusi: `acquire_rate_limit_slot()` untuk pembatasan permintaan API per *bucket* (`default` dan `running_trade`), `acquire_ticker_truncate_lock()` / `release_ticker_truncate_lock()` dengan jeda `<80 ms` sebelum `TRUNCATE` *Orderbook*, `publish_event()` (dengan daftar *rolling* `LTRIM 0 99` di Redis), `publish_running_trades()` (dengan *rolling cache* `LTRIM 0 149`), serta `publish_engine_command()`.

### 4.1.4 `backend/app/auth/jwt_manager.py` dan `playwright_refresher.py`

`jwt_manager.py` mengimplementasikan `inspect_token_metadata()`, `store_jwt_token()`, `get_active_jwt()`, dan `get_jwt_status()` yang mendukung token JWT 3-segmen standar (`eyJ...`) maupun token sesi terenkripsi Stockbit. `playwright_refresher.py` bertugas memperbarui token secara otonom di kontainer `auth-service` menggunakan profil browser yang sebelumnya dibuat lewat skrip host `scripts/login_stockbit.py`.

### 4.1.5 `backend/app/collectors/stockbit_client.py` dan `ticker_sync.py`

`stockbit_client.py` merangkum klien HTTP/2 `StockbitClient`, fungsi normalisasi muatan JSON (`normalize_broksum_payload()`, `normalize_orderbook_payload()`, `normalize_running_trade_payload()`), kalender bursa `get_previous_trading_days()`, serta pembangkit data simulasi offline (`generate_simulated_broksum()`, `generate_simulated_orderbook()`, `generate_simulated_running_trade()`). `ticker_sync.py` menyinkronkan daftar emiten aktif BEI ke `public.tickers` dengan tiga tingkat sumber (*Stockbit API* → *IDX Public Screener* → *Built-in Seed*).

### 4.1.6 `backend/app/collectors/broksum_collector.py`

Berisi `run_historical_broksum_job()`, `run_eod_broksum_job()`, `check_eod_data_readiness()`, `resume_failed_broksum_tasks()`, serta `_execute_broksum_tasks_parallel()` yang mengorkestrasi penarikan *multi-worker* dan penyimpanan *Atomic Bulk UPSERT* ke `broker_summary_meta` serta `broker_summary_daily`.

### 4.1.7 `backend/app/collectors/orderbook_collector.py`

Berisi kelas `OrderbookEngine` beserta fungsi `truncate_orderbook_ticker()`, `truncate_all_orderbook_tables()`, `get_latest_orderbook_snapshot()`, dan `export_orderbook_flattened_rows()` yang meratakan array `JSONB levels` menjadi baris tabular siap pakai untuk ekspor CSV.

### 4.1.8 `backend/app/collectors/running_trade_collector.py`

Berisi kelas `RunningTradeEngine` dengan pemisahan *task* `_poll_loop()` dan `_flush_loop()`, pelacakan kursor *high-water*, fungsi analitik SQL `get_running_trade_analytics()` (agregasi HAKA vs HAKI, *VWAP*, *Screener Top 20*, deteksi transaksi *Whale >= 500 lot*, dan *Trade Book* per level harga), serta `truncate_running_trades()` untuk pemangkasan per tanggal partisi atau per emiten.

### 4.1.9 `backend/app/scheduler_runner.py` dan Modul Router API (`app/api/*.py`)

`scheduler_runner.py` mengoperasikan **APScheduler** secara mandiri. Seluruh layanan *backend* diekspos melalui delapan modul *router*: `overview.py` (`/api/overview`), `broksum.py` (`/api/broksum/*`), `orderbook.py` (`/api/orderbook/*`), `running_trade.py` (`/api/running-trade/*`), `jobs.py` (`/api/jobs/*`), `auth_routes.py` (`/api/auth/*`), `settings_routes.py` (`/api/settings`), dan `ws.py` (`/ws/live` serta `/ws/running-trade`).

## 4.2 Arsitektur Pangkalan Data Multi-Schema PostgreSQL 16 (`stockbit_capture`)

Pangkalan data `stockbit_capture` dirancang dengan memisahkan dua *namespace* skema pada berkas `docker/postgres/init.sql` dan `database.py` guna memisahkan beban kerja relasional/analitik dengan beban tulis berfrekuensi tinggi *Orderbook*. Berdasarkan inspeksi langsung pada instans PostgreSQL 16 aktif, skema `public` menampung `11` objek tabel fisik dengan total ukuran `16 MB`, sedangkan skema `orderbook` menampung `95` tabel fisik (`1` tabel cetakan induk `_template_ob` ditambah `94` tabel dinamis emiten `ob_<ticker>`) dengan total ukuran `12 MB`.

Empat keputusan rekayasa pangkalan data utama yang diterapkan pada skema ini adalah sebagai berikut:

1. **Penyimpanan Granularitas Harian (`Daily Grain`) & Kolom Komputasi Tersimpan:** Tabel `public.broker_summary_daily` menyimpan transaksi per `(ticker, trade_date, market_type, investor_type, broker_code)` disertai kolom komputasi fisik `net_lot` (`buy_lot - sell_lot`) dan `net_val` (`buy_val - sell_val`) menggunakan sintaks `GENERATED ALWAYS AS (...) STORED`. Pendekatan ini membuat agregasi rentang tanggal fleksibel (`1` hari, `5` hari, `20` hari, hingga `x` hari) dapat dihitung instan oleh SQL `SUM()` tanpa perlu memelihara tabel rekap duplikat yang berisiko tidak sinkron.
2. **Model Hibrida Relasional + `JSONB`:** Data terstruktur seperti harga pembukaan/penutupan dan total lot disimpan sebagai kolom relasional bertipe `INTEGER`/`BIGINT`/`NUMERIC(20,2)` agar mudah diindeks, sedangkan kedalaman antrean *Bid/Ask* yang jumlah barisnya dapat berubah dinamis (`1–12` baris) disimpan dalam satu kolom `levels JSONB` pada skema `orderbook`, sehingga perubahan pengaturan `max_levels` tidak pernah membutuhkan migrasi DDL `ALTER TABLE`.
3. **Pola `1 Ticker = 1 Tabel` Dinamis pada Skema `orderbook`:** Setiap saham memiliki tabel mandiri `orderbook.ob_<ticker>` yang dikloning otomatis memakai perintah `CREATE TABLE ... (LIKE orderbook._template_ob INCLUDING ALL)`. Isolasi fisik ini memastikan operasi `TRUNCATE TABLE` dan pemeliharaan indeks pada satu saham tidak pernah mengunci penulisan (*lock contention*) pada saham lain.
4. **Partisi Rentang Tanggal (`Declarative Range Partitioning`) pada `public.running_trades`:** Mengingat transaksi *Running Trade* bervolume puluhan ribu hingga ratusan ribu baris per hari, tabel `public.running_trades` dipartisi menggunakan `PARTITION BY RANGE (trade_date)` dengan kunci primer komposit `(trade_date, ticker, trade_number)`. Penghapusan data historis yang melampaui `retention_days` cukup dilakukan dengan mengeksekusi `DROP TABLE public.running_trades_YYYYMMDD` dalam kompleksitas konstan `O(1)` tanpa membebani proses `VACUUM` atau menimbulkan fragmentasi tabel.

![Gambar 4.1 Entity Relationship Diagram (ERD) Multi-Schema PostgreSQL 16 stockbit_capture](./assets/fig_4_1_erd_postgresql.png)

**Gambar 4.1 Entity Relationship Diagram (ERD) Multi-Schema PostgreSQL 16 stockbit_capture**

**Tabel 4.1 Struktur Skema dan Fungsi Tabel pada Database stockbit_capture**

| Skema & Nama Tabel | Kategori / Pola | Struktur Kunci & Fungsi Utama |
| :--- | :--- | :--- |
| public.tickers | Master Emiten | PK: ticker (VARCHAR(12)). Menyimpan profil emiten BEI (company_name, sector, board), status aktif, penanda LQ45, serta flag watchlist track_orderbook dan track_running_trade. |
| public.broker_codes | Master Broker | PK: broker_code (VARCHAR(6)). Menyimpan nama perusahaan sekuritas BEI dan kategorinya (Foreign, Gov, Local) untuk pewarnaan dan klasifikasi arus dana pada tampilan Broksum. |
| public.broker_summary_meta | Ringkasan Harian | PK: id; FK: ticker (CASCADE); UK: uq_broksum_meta. Menyimpan ringkasan agregat harian per emiten/papan/investor, termasuk bandar_action, bandar_score, top1/3/5_net_val, serta total buy/sell. |
| public.broker_summary_daily | Fakta Harian (Daily Grain) | PK: id; FK: ticker (CASCADE); UK: uq_broksum_daily. Menyimpan detail beli/jual per broker per tanggal dengan kolom komputasi net_lot dan net_val (GENERATED STORED) untuk agregasi x hari via SQL. |
| public.running_trades | Partisi Range Harian | PK Komposit: (trade_date, ticker, trade_number). Tabel induk PARTITION BY RANGE (trade_date) dengan partisi harian running_trades_YYYYMMDD dan partisi cadangan running_trades_default. |
| public.job_runs | Audit Pekerjaan | PK: id (UUID). Mencatat setiap eksekusi job (BROKSUM_HISTORICAL, BROKSUM_EOD, TICKER_SYNC), pemicu, parameter JSONB, progres tugas (sukses/kosong/gagal), dan waktu mulai–selesai. |
| public.job_task_logs | Log Granular Task | PK: id; FK: job_run_id (CASCADE); UK: uq_job_task_ticker_date. Menyimpan status per ticker dan tanggal, attempt_count, rows_saved, serta latensi duration_ms guna mendukung fitur Resume Failed. |
| public.system_settings | Konfigurasi Persisten | PK: key (runtime_config). Menyimpan objek JSONB sinkronisasi pengaturan UI dan config.yaml agar parameter operasional bertahan di antara siklus hidup kontainer. |
| public.auth_sessions | Audit Kredensial | PK: id. Mencatat riwayat pembaruan JWT Stockbit beserta sumbernya (PLAYWRIGHT_AUTO, MANUAL_UI, ENV_INIT), pratinjau token, label akun, dan waktu kedaluwarsa. |
| orderbook._template_ob & ob_<ticker> | Cetakan & Tabel Dinamis | PK: id. Cetakan struktur harga OHLC/ARA/ARB, total bid/offer, snapshot_hash MD5, depth_captured, dan levels JSONB yang dikloning otomatis menjadi tabel mandiri orderbook.ob_<ticker>. |

**Tabel 4.2 Daftar Constraint Integritas, Indeks Optimasi Query, dan Struktur Kunci Redis**

| Komponen / Target | Nama Objek / Kunci | Fungsi Optimasi & Pengendalian Konkurensi |
| :--- | :--- | :--- |
| public.tickers | idx_tickers_orderbook & idx_tickers_running_trade | Partial B-Tree Index (WHERE track_* = TRUE) untuk mempercepat pencarian daftar watchlist tanpa memindai ratusan emiten non-target. |
| public.broker_summary_meta | uq_broksum_meta & idx_broksum_meta_ticker_date | Composite Unique Constraint pada (ticker, trade_date, market_type, investor_type) sebagai jaminan idempotensi Bulk UPSERT serta mempercepat screener LATERAL JOIN. |
| public.broker_summary_daily | uq_broksum_daily & 3 Composite B-Tree Indexes | Menjamin tidak ada baris broker ganda pada tanggal yang sama sekaligus mempercepat query rentang tanggal (ticker, trade_date DESC) dan analisis per broker. |
| public.job_task_logs | uq_job_task_ticker_date & idx_job_task_logs_run_status | Mencegah duplikasi log per tugas dan mempercepat filter status = 'FAILED' saat menjalankan Resume Failed Tickers. |
| public.running_trades | PRIMARY KEY + 3 Composite Indexes | Komposit (trade_date, ticker, trade_number) mencegah duplikat lewat ON CONFLICT DO NOTHING; indeks (trade_date, lot DESC) mempercepat pencarian transaksi Whale. |
| orderbook.ob_<ticker> | idx_template_ob_captured (captured_at DESC) | Diwariskan otomatis ke setiap tabel ob_<ticker> melalui klausul INCLUDING ALL agar query snapshot terbaru ORDER BY captured_at DESC LIMIT 1 berjalan dalam indeks. |
| Redis 7 (Koordinasi) | stockbit:ratelimit:window:{bucket}:{sec} & stockbit:ob:pause:{TK} | Pembatas laju global per detik lintas async worker (TTL 2 dtk) dan pengunci jeda per saham (<80 ms) sebelum eksekusi TRUNCATE TABLE. |
| Redis 7 (Pub/Sub & Cache) | stockbit:live:events, stockbit:rt:stream, stockbit:engine:commands | Menyalurkan siaran WebSocket real-time (/ws/live dan /ws/running-trade), menyimpan cache JWT aktif, serta mendistribusikan perintah start/stop scheduler. |

## 4.3 Halaman Antarmuka Web Monitoring

Antarmuka web berada di direktori `frontend/src/pages/` dan terdiri atas enam halaman utama yang saling terhubung melalui bilah sisi navigasi `AppLayout.tsx` (dilengkapi penunjuk jam WITA *real-time*, indikator sisa masa aktif token JWT, status koneksi WebSocket, dan tombol pengubah tema Terang/Gelap).

**1. Halaman Dashboard (`OverviewPage.tsx`):** Menampilkan empat kartu KPI ringkas (total `94` emiten aktif, `44,6K` baris data Broker Summary pada `10` hari bursa, `3,1K` baris Running Trade pada `2` partisi + `94` tabel Orderbook, serta status *worker pool* `10` *worker*), grafik batang tren tangkapan emiten harian 14 hari terakhir, kartu progres *job* terakhir, tombol pintasan `Sync Emiten`, serta umpan aktivitas waktu nyata dari WebSocket `/ws/live` (**Gambar 4.2**).

![Gambar 4.2 Tampilan Halaman Dashboard (OverviewPage.tsx)](./assets/ui_4_2_dashboard.png)

**Gambar 4.2 Tampilan Halaman Dashboard (OverviewPage.tsx)**

**2. Halaman Broker Summary (`BroksumPage.tsx`):** Menyediakan panel pemicu **Job 1 (Historis `x` Hari)** dan **Job 2 (EOD `18:30 WITA`)** lengkap dengan kotak centang *Mode Demo*, direktori emiten yang dapat dicari serta disaring berdasarkan sinyal *Bandar* (`Big Acc`, `Acc`, `Neutral`, `Dist`, `Big Dist`) dengan tombol `Tarik` satu klik per emiten, bilah indikator akumulasi/distribusi, filter rentang tanggal fleksibel (`Latest`, `5H`, `20H`, atau rentang kustom), pilihan papan (`RG`/`TN`/`NG`) dan segmen investor (`ALL`/`FOREIGN`/`DOMESTIC`), sakelar mode `Net`/`Gross`, serta tombol ekspor `.csv` dan *Reset* tabel *staging* (**Gambar 4.3**).

![Gambar 4.3 Tampilan Halaman Broker Summary (BroksumPage.tsx)](./assets/ui_4_3_broksum.png)

**Gambar 4.3 Tampilan Halaman Broker Summary (BroksumPage.tsx)**

**3. Halaman Orderbook (`OrderbookPage.tsx`):** Menampilkan kontrol kedalaman baris dinamis (`3`, `4`, `5`, `6`, `10`, atau input `1–12` baris), tombol `Ambil 1x` serta `Mulai Live`, penampil *Orderbook Ladder* berisi ringkasan harga (`Open`, `High`, `Low`, `Prev`, `ARA`, `ARB`, `Avg`, `Lot`, `Val`), bilah rasio kekuatan *Bid* vs *Ask*, dan tabel `Tabel Emiten` yang menampilkan jumlah baris serta ukuran fisik (`pg_size_pretty`) dari `94` tabel mandiri `orderbook.ob_<ticker>` beserta tombol unduh `.csv` dan *Safe Truncate* per saham maupun seluruh tabel (**Gambar 4.4**).

![Gambar 4.4 Tampilan Halaman Orderbook (OrderbookPage.tsx)](./assets/ui_4_4_orderbook.png)

**Gambar 4.4 Tampilan Halaman Orderbook (OrderbookPage.tsx)**

**4. Halaman Running Trade (`RunningTradePage.tsx`):** Menyajikan empat kartu ringkasan aliran transaksi harian (**HAKA / Aggressive Buy**, **HAKI / Aggressive Sell**, **Net Flow & Rasio HAKA %**, serta **VWAP & Jumlah Transaksi Whale >= 500 Lot**), aliran *Live Time & Sales Tape* yang diperbarui seketika via `/ws/running-trade` dengan tombol `Bekukan Tape`, filter cakupan (`Watchlist LQ45` atau `Global BEI`), batas lot minimum (`1+`, `10+`, `100+`, `500+`), serta tiga tab analitik di sisi kanan: **Screener HAKA/HAKI**, **Trade Book** per level harga, dan **Partisi DB** untuk memantau serta memotong partisi `running_trades_YYYYMMDD` (**Gambar 4.5**).

![Gambar 4.5 Tampilan Halaman Running Trade (RunningTradePage.tsx)](./assets/ui_4_5_running_trade.png)

**Gambar 4.5 Tampilan Halaman Running Trade (RunningTradePage.tsx)**

**5. Halaman Jobs & Workers (`WorkersPage.tsx`):** Menyediakan daftar riwayat seluruh eksekusi pada tabel `public.job_runs` lengkap dengan tipe pekerjaan, status (`COMPLETED`, `PARTIAL`, `FAILED`, `RUNNING`), sumber pemicu, dan rincian tugas sukses/kosong/gagal. Ketika suatu pekerjaan berstatus `PARTIAL`, tombol biru `Resume` muncul otomatis untuk mengulang hanya emiten yang gagal. Di bagian bawah tersedia tabel audit `Detail Task Emiten` (`public.job_task_logs`) yang menampilkan jumlah percobaan, baris tersimpan, serta latensi eksekusi (`duration_ms`) per ticker (**Gambar 4.6**).

![Gambar 4.6 Tampilan Halaman Jobs & Workers (WorkersPage.tsx)](./assets/ui_4_6_workers.png)

**Gambar 4.6 Tampilan Halaman Jobs & Workers (WorkersPage.tsx)**

**6. Halaman Auth JWT & Settings (`SettingsPage.tsx`):** Memuat kartu status sesi Stockbit aktif (menampilkan sumber `PLAYWRIGHT_AUTO`, label akun, pratinjau token, sisa durasi berlaku, dan tanggal kedaluwarsa), tombol `Auto Refresh` ke kontainer Playwright, formulir input manual Bearer Token JWT, pemilih tema `System` / `Light` / `Dark`, serta formulir pengaturan dinamis seluruh parameter sistem (kedalaman dan interval Orderbook, jumlah hari historis dan jadwal *cron* EOD WITA, jumlah *worker* Broksum dan Orderbook, batas RPS global, serta parameter polling, *min lot*, dan retensi Running Trade) (**Gambar 4.7**).

![Gambar 4.7 Tampilan Halaman Auth JWT & Settings (SettingsPage.tsx)](./assets/ui_4_7_settings.png)

**Gambar 4.7 Tampilan Halaman Auth JWT & Settings (SettingsPage.tsx)**

# 5 Analisis Waktu Proses dan Evaluasi Kinerja Pangkalan Data

## 5.1 Analisis Waktu Proses Multi-Worker Broker Summary

Evaluasi waktu eksekusi Broker Summary diukur secara empiris langsung dari catatan audit `public.job_runs` dan `public.job_task_logs` pada basis data PostgreSQL 16 aktif (mencakup `1.846` eksekusi tugas per pasangan emiten–tanggal) serta dianalisis terhadap logika pembatasan laju pada `broksum_collector.py` dan `redis_client.py`.

Pada tingkat tugas tunggal (*1 ticker × 1 tanggal*), catatan `public.job_task_logs` menunjukkan bahwa `1.531` tugas berstatus `SUCCESS` (menyimpan total `74.823` baris detail broker) memiliki waktu eksekusi minimum `188 ms`, median (`p50`) `972 ms` (`0,97` detik), rata-rata `1.286,1 ms` (`1,29` detik), persentil ke-95 (`p95`) `3.096 ms`, dan maksimum `6.625 ms`. Tugas tanpa transaksi (`EMPTY_NO_TRADE`, `n = 167`) mencatat median `861 ms` (`rata-rata 887,0 ms`), sedangkan tugas gagal akibat jaringan/validasi (`FAILED`, `n = 148`) mencatat rata-rata `983,4 ms`.

Keunggulan utama arsitektur asinkron ini terlihat jelas ketika sistem memproses banyak emiten secara serentak. Pada arsitektur sekuensial (*single-thread* / per tab peramban), penarikan `470` tugas (`94` emiten × `5` hari bursa) dengan rata-rata waktu `1,20–1,29` detik per tugas akan memakan waktu sekitar `564–606` detik (`9,4–10,1` menit). Sebaliknya, dengan `10` *async worker* HTTP/2 yang dikawal *sliding-window rate limiter* Redis (`8` permintaan/detik), catatan aktual pada Job `6e1fe8ce-a52c-4394-b61e-d4da1c2fb6f6` menunjukkan seluruh `470` tugas (`362` sukses, `98` kosong, `10` gagal) tuntas dalam waktu dinding (*wall-clock time*) tepat **`58,15 detik`**, menghasilkan *throughput* nyata **`8,08` tugas/detik** atau percepatan **`~9,7×`** lebih cepat dibanding eksekusi sekuensial.

**Tabel 5.1 Perbandingan Empiris Waktu Eksekusi Sekuensial vs Multi-Worker Async Broker Summary**

| Skenario Beban Kerja | Estimasi Sekuensial (1 Worker) | Hasil Sistem Aktual / Proyeksi (10 Worker, 8 rps) | Sumber Pengukuran |
| :--- | :--- | :--- | :--- |
| 1 Emiten × 1 Hari (1 Tugas) | ~0,97 – 1,29 detik | 0,19 – 1,29 detik (p50: 972 ms; avg: 1.286 ms) | Aktual job_task_logs (n = 1.531) |
| 1 Emiten × 5 Hari Bursa (5 Tugas) | ~4,9 – 6,5 detik | 0,57 – 0,95 detik | Aktual 6 job_runs (5 task) |
| 94 Emiten × 5 Hari Bursa (470 Tugas) | ~564 – 606 detik (~9,5 menit) | 58,15 detik (Throughput 8,08 tugas/detik) | Aktual Job 6e1fe8ce-... (PARTIAL 100%) |
| Seluruh BEI (~900 Emiten × 1 Hari, ALL) | ~875 – 1.160 detik (~15–19 menit) | ~112,5 detik (~1,9 menit) | Proyeksi linier rate limit 8 req/dtk |
| Job 2 EOD Penuh (~900 Emiten × 3 Investor = 2.700 Tugas) | ~2.620 – 3.470 detik (~44–58 menit) | ~337,5 detik (~5,6 menit) + Readiness Probe | Proyeksi linier rate limit 8 req/dtk |

## 5.2 Evaluasi Throughput Orderbook, Micro-Batching Running Trade, dan Operasi Truncate

Selain akselerasi pada *Broker Summary*, evaluasi terhadap subsistem *Orderbook*, *Running Trade*, integritas skema, dan pengujian unit menunjukkan bahwa seluruh komponen pangkalan data beroperasi tanpa kebuntuan (*deadlock*) maupun duplikasi data:

**Tabel 5.2 Ringkasan Metrik Operasional Database, Engine Realtime, dan Verifikasi Sistem**

| Subsistem / Aspek Evaluasi | Metrik Terukur pada Lingkungan Uji Aktif | Mekanisme Pangkalan Data & Pengujian |
| :--- | :--- | :--- |
| Sinkronisasi Master Emiten | 64 emiten disinkronkan dalam 0,48 detik; total 94 emiten aktif di public.tickers. | PostgreSQL UPSERT ON CONFLICT DO UPDATE (Job 59c5449c-..., BOOT_INIT). |
| Penyimpanan Broker Summary | 44.584 baris pada public.broker_summary_daily selama 10 hari bursa (ukuran skema public 16 MB). | Atomic UPSERT menjamin 0 baris duplikat; kolom net_lot & net_val terkomputasi otomatis. |
| Dynamic Orderbook (15 Worker) | 94 tabel orderbook.ob_<ticker>, total 2.668 snapshot (12 MB); uji 3 siklus: 319 baris masuk, 51 dilewati (dedup), 0 error. | Deduplikasi MD5 snapshot_hash hemat ~13,8% I/O tulis; Safe Truncate memakai Pause Lock Redis <80 ms. |
| Running Trade Micro-Batching | 219 siklus polling, 3.137 transaksi masuk pada 2 partisi harian, 156 batch flush (400 ms), 0 duplikat & 0 error. | Cursor high_water + PRIMARY KEY (trade_date, ticker, trade_number) dengan ON CONFLICT DO NOTHING. |
| Verifikasi Otomatis & Build | 10/10 unit test pytest lulus (1,66 detik); kompilasi TypeScript npx tsc --noEmit keluar dengan kode 0; 6 kontainer sehat. | Menguji dekoder JWT, kalender BEI, normalisasi Broksum/OB/RT, konversi WIB→WITA, anti-SQLi, dan rute FastAPI. |

# 6 Kesimpulan

Berdasarkan perancangan, implementasi, serta evaluasi empiris pada sistem **IDX Data Capture**, dapat disimpulkan bahwa arsitektur *Polyglot Persistence* berbasis **PostgreSQL 16 Multi-Schema**, **Redis 7**, **Playwright**, dan **Python Asyncio** berhasil memenuhi seluruh tantangan akuisisi data pasar modal BEI berkonkurensi tinggi. Pemisahan skema `public` untuk tabel master/analitik relasional, partisi rentang tanggal pada `public.running_trades` dengan *micro-batching* `400 ms`, serta pola isolasi dinamis `1 Ticker = 1 Tabel` pada skema `orderbook` terbukti mampu menjaga integritas transaksi bebas duplikasi sekaligus memungkinkan pengosongan tabel (`TRUNCATE`) secara instan tanpa memblokir aliran penulisan emiten lain.

Dari sisi kinerja pemrosesan, orkestrasi `10` *async worker* HTTP/2 yang dikendalikan *distributed rate limiter* Redis (`8` permintaan/detik) mampu memproses `470` tugas *Broker Summary* dalam waktu aktual **`58,15 detik`** (percepatan **`~9,7×`** dibanding metode sekuensial) serta memangkas waktu eksekusi EOD skala seluruh bursa menjadi hitungan menit, sementara fitur *Readiness Probe* dan *Resume Failed* memastikan kelengkapan data penutupan harian tetap terjaga secara andal.
