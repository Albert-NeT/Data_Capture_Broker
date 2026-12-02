-- ============================================================================
-- Stockbit IDX Data Capture - PostgreSQL 16 Initialization Schema
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE SCHEMA IF NOT EXISTS orderbook;

-- 1. Master Emiten / Ticker Saham BEI
CREATE TABLE IF NOT EXISTS public.tickers (
    ticker              VARCHAR(12) PRIMARY KEY,
    company_name        VARCHAR(200) NOT NULL DEFAULT '',
    sector              VARCHAR(100) NOT NULL DEFAULT 'General',
    board               VARCHAR(40) NOT NULL DEFAULT 'Utama',
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    is_lq45             BOOLEAN NOT NULL DEFAULT FALSE,
    track_orderbook     BOOLEAN NOT NULL DEFAULT FALSE,
    track_running_trade BOOLEAN NOT NULL DEFAULT FALSE,
    last_synced_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tickers_active ON public.tickers (is_active);
CREATE INDEX IF NOT EXISTS idx_tickers_orderbook ON public.tickers (track_orderbook) WHERE track_orderbook = TRUE;
CREATE INDEX IF NOT EXISTS idx_tickers_running_trade ON public.tickers (track_running_trade) WHERE track_running_trade = TRUE;

-- 2. Master Kode Broker / Sekuritas BEI
CREATE TABLE IF NOT EXISTS public.broker_codes (
    broker_code     VARCHAR(6) PRIMARY KEY,
    broker_name     VARCHAR(150) NOT NULL,
    category        VARCHAR(20) NOT NULL DEFAULT 'Local' -- Foreign, Local, Gov
);

-- 3. Ringkasan Harian Broker Summary & Bandar Action per Ticker
CREATE TABLE IF NOT EXISTS public.broker_summary_meta (
    id              BIGSERIAL PRIMARY KEY,
    ticker          VARCHAR(12) NOT NULL REFERENCES public.tickers(ticker) ON DELETE CASCADE,
    trade_date      DATE NOT NULL,
    market_type     VARCHAR(8) NOT NULL DEFAULT 'RG',
    investor_type   VARCHAR(12) NOT NULL DEFAULT 'ALL',
    bandar_action   VARCHAR(30) NOT NULL DEFAULT 'Neutral', -- Big Acc, Acc, Neutral, Dist, Big Dist
    bandar_score    NUMERIC(8, 2) NOT NULL DEFAULT 0,       -- -100 (Big Dist) s/d +100 (Big Acc)
    top1_net_val    NUMERIC(20, 2) NOT NULL DEFAULT 0,
    top3_net_val    NUMERIC(20, 2) NOT NULL DEFAULT 0,
    top5_net_val    NUMERIC(20, 2) NOT NULL DEFAULT 0,
    total_buy_lot   BIGINT NOT NULL DEFAULT 0,
    total_buy_val   NUMERIC(20, 2) NOT NULL DEFAULT 0,
    total_sell_lot  BIGINT NOT NULL DEFAULT 0,
    total_sell_val  NUMERIC(20, 2) NOT NULL DEFAULT 0,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_broksum_meta UNIQUE (ticker, trade_date, market_type, investor_type)
);

CREATE INDEX IF NOT EXISTS idx_broksum_meta_ticker_date ON public.broker_summary_meta (ticker, trade_date DESC);

-- 4. Detail Harian Transaksi per Broker (Granularitas Per Tanggal Harian)
CREATE TABLE IF NOT EXISTS public.broker_summary_daily (
    id              BIGSERIAL PRIMARY KEY,
    ticker          VARCHAR(12) NOT NULL REFERENCES public.tickers(ticker) ON DELETE CASCADE,
    trade_date      DATE NOT NULL,
    market_type     VARCHAR(8) NOT NULL DEFAULT 'RG',
    investor_type   VARCHAR(12) NOT NULL DEFAULT 'ALL',
    broker_code     VARCHAR(6) NOT NULL,
    buy_lot         BIGINT NOT NULL DEFAULT 0,
    buy_val         NUMERIC(20, 2) NOT NULL DEFAULT 0,
    buy_freq        INTEGER NOT NULL DEFAULT 0,
    buy_avg         NUMERIC(14, 2) NOT NULL DEFAULT 0,
    sell_lot        BIGINT NOT NULL DEFAULT 0,
    sell_val        NUMERIC(20, 2) NOT NULL DEFAULT 0,
    sell_freq       INTEGER NOT NULL DEFAULT 0,
    sell_avg        NUMERIC(14, 2) NOT NULL DEFAULT 0,
    net_lot         BIGINT GENERATED ALWAYS AS (buy_lot - sell_lot) STORED,
    net_val         NUMERIC(20, 2) GENERATED ALWAYS AS (buy_val - sell_val) STORED,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_broksum_daily UNIQUE (ticker, trade_date, market_type, investor_type, broker_code)
);

CREATE INDEX IF NOT EXISTS idx_broksum_daily_ticker_date ON public.broker_summary_daily (ticker, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_broksum_daily_date_mkt_inv ON public.broker_summary_daily (trade_date, market_type, investor_type);
CREATE INDEX IF NOT EXISTS idx_broksum_daily_broker ON public.broker_summary_daily (broker_code, trade_date DESC);

-- 5. Riwayat Eksekusi Job (Historical Broksum, EOD Broksum, Orderbook Session, Sync)
CREATE TABLE IF NOT EXISTS public.job_runs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_type        VARCHAR(40) NOT NULL, -- BROKSUM_HISTORICAL, BROKSUM_EOD, ORDERBOOK_LIVE, TICKER_SYNC
    status          VARCHAR(24) NOT NULL DEFAULT 'RUNNING', -- QUEUED, RUNNING, COMPLETED, PARTIAL, FAILED, CANCELLED
    triggered_by    VARCHAR(30) NOT NULL DEFAULT 'MANUAL',
    parameters      JSONB NOT NULL DEFAULT '{}'::jsonb,
    total_tasks     INTEGER NOT NULL DEFAULT 0,
    success_tasks   INTEGER NOT NULL DEFAULT 0,
    empty_tasks     INTEGER NOT NULL DEFAULT 0,
    failed_tasks    INTEGER NOT NULL DEFAULT 0,
    notes           TEXT,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_job_runs_started ON public.job_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_job_runs_type_status ON public.job_runs (job_type, status);

-- 6. Log Eksekusi Detail per Ticker & Tanggal (Mendukung Resume Failed Tickers)
CREATE TABLE IF NOT EXISTS public.job_task_logs (
    id              BIGSERIAL PRIMARY KEY,
    job_run_id      UUID NOT NULL REFERENCES public.job_runs(id) ON DELETE CASCADE,
    ticker          VARCHAR(12) NOT NULL,
    target_date     DATE,
    status          VARCHAR(24) NOT NULL DEFAULT 'PENDING', -- PENDING, SUCCESS, EMPTY_NO_TRADE, FAILED
    attempt_count   SMALLINT NOT NULL DEFAULT 1,
    rows_saved      INTEGER NOT NULL DEFAULT 0,
    duration_ms     INTEGER NOT NULL DEFAULT 0,
    error_message   TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_job_task_ticker_date UNIQUE (job_run_id, ticker, target_date)
);

CREATE INDEX IF NOT EXISTS idx_job_task_logs_run_status ON public.job_task_logs (job_run_id, status);

-- 7. Pengaturan Sistem Dinamis (Sinkron dengan config.yaml & UI)
CREATE TABLE IF NOT EXISTS public.system_settings (
    key             VARCHAR(80) PRIMARY KEY,
    value           JSONB NOT NULL,
    description     TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 8. Riwayat & Audit Sesi Token JWT Stockbit
CREATE TABLE IF NOT EXISTS public.auth_sessions (
    id              BIGSERIAL PRIMARY KEY,
    source          VARCHAR(30) NOT NULL, -- PLAYWRIGHT_AUTO, MANUAL_UI, ENV_INIT
    account_label   VARCHAR(120),
    token_preview   VARCHAR(40) NOT NULL,
    issued_at       TIMESTAMPTZ,
    expires_at      TIMESTAMPTZ,
    is_valid        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9. Template Tabel Orderbook (Cetakan untuk 1 Ticker = 1 Tabel: orderbook.ob_<ticker>)
CREATE TABLE IF NOT EXISTS orderbook._template_ob (
    id              BIGSERIAL PRIMARY KEY,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    snapshot_hash   VARCHAR(32),
    open_price      INTEGER,
    high_price      INTEGER,
    low_price       INTEGER,
    prev_price      INTEGER,
    last_price      INTEGER,
    ara_price       INTEGER,
    arb_price       INTEGER,
    total_lot       BIGINT,
    total_val       NUMERIC(20, 2),
    avg_price       NUMERIC(14, 2),
    total_bid_lot   BIGINT,
    total_bid_freq  INTEGER,
    total_ask_lot   BIGINT,
    total_ask_freq  INTEGER,
    depth_captured  SMALLINT NOT NULL,
    levels          JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_template_ob_captured ON orderbook._template_ob (captured_at DESC);

-- 10. Running Trade / Time & Sales (Partisi Harian Berdasarkan trade_date)
CREATE TABLE IF NOT EXISTS public.running_trades (
    trade_date      DATE NOT NULL,
    executed_at     TIMESTAMPTZ NOT NULL,
    ticker          VARCHAR(12) NOT NULL,
    trade_number    BIGINT NOT NULL,
    stockbit_id     BIGINT,
    price           INTEGER NOT NULL,
    lot             BIGINT NOT NULL,
    trade_val       NUMERIC(20, 2) NOT NULL,
    side            VARCHAR(10) NOT NULL,
    change_pct      NUMERIC(8, 2) NOT NULL DEFAULT 0,
    market_type     VARCHAR(8) NOT NULL DEFAULT 'RG',
    buyer_broker    VARCHAR(6),
    seller_broker   VARCHAR(6),
    buyer_type      VARCHAR(12),
    seller_type     VARCHAR(12),
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (trade_date, ticker, trade_number)
) PARTITION BY RANGE (trade_date);

CREATE INDEX IF NOT EXISTS idx_rt_date_exec_desc ON public.running_trades (trade_date, executed_at DESC);
CREATE INDEX IF NOT EXISTS idx_rt_ticker_date_exec_desc ON public.running_trades (ticker, trade_date, executed_at DESC);
CREATE INDEX IF NOT EXISTS idx_rt_date_lot_desc ON public.running_trades (trade_date, lot DESC);

CREATE TABLE IF NOT EXISTS public.running_trades_default PARTITION OF public.running_trades DEFAULT;

-- ============================================================================
-- Seed Data: Kode Broker Utama BEI (Termasuk Asing, Lokal & BUMN)
-- ============================================================================
INSERT INTO public.broker_codes (broker_code, broker_name, category) VALUES
    ('AK', 'UBS Sekuritas Indonesia', 'Foreign'),
    ('BK', 'J.P. Morgan Sekuritas Indonesia', 'Foreign'),
    ('ZP', 'Maybank Sekuritas Indonesia', 'Foreign'),
    ('KZ', 'CLSA Sekuritas Indonesia', 'Foreign'),
    ('RX', 'Macquarie Sekuritas Indonesia', 'Foreign'),
    ('YU', 'CGS International Sekuritas Indonesia', 'Foreign'),
    ('BQ', 'Korea Investment and Sekuritas Indonesia', 'Foreign'),
    ('XA', 'NH Korindo Sekuritas Indonesia', 'Foreign'),
    ('YP', 'Mirae Asset Sekuritas Indonesia', 'Foreign'),
    ('AG', 'Kiwoom Sekuritas Indonesia', 'Foreign'),
    ('CC', 'Mandiri Sekuritas', 'Gov'),
    ('NI', 'BNI Sekuritas', 'Gov'),
    ('OD', 'BRI Danareksa Sekuritas', 'Gov'),
    ('DX', 'Bahana Sekuritas', 'Gov'),
    ('XL', 'Stockbit Sekuritas Digital', 'Local'),
    ('PD', 'Indo Premier Sekuritas', 'Local'),
    ('XC', 'Ajaib Sekuritas Asia', 'Local'),
    ('MG', 'Semesta Indovest Sekuritas', 'Local'),
    ('AZ', 'Sucor Sekuritas', 'Local'),
    ('YB', 'Yulie Sekuritas / Jasa Utama Capital', 'Local'),
    ('RO', 'Nilai Inti Sekuritas', 'Local'),
    ('SQ', 'BCA Sekuritas', 'Local'),
    ('LG', 'Trimegah Sekuritas Indonesia', 'Local'),
    ('CP', 'KB Valbury Sekuritas', 'Local'),
    ('EP', 'MNC Sekuritas', 'Local'),
    ('HP', 'Henan Putihrai Sekuritas', 'Local'),
    ('GR', 'Panin Sekuritas', 'Local'),
    ('DH', 'Sinarmas Sekuritas', 'Local')
ON CONFLICT (broker_code) DO NOTHING;

-- ============================================================================
-- Seed Data Awal: Saham Utama BEI / LQ45 (Sebelum Full Sync ~900+ Emiten)
-- ============================================================================
INSERT INTO public.tickers (ticker, company_name, sector, board, is_active, is_lq45, track_orderbook, track_running_trade) VALUES
    ('BBCA', 'Bank Central Asia Tbk.', 'Financials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('BBRI', 'Bank Rakyat Indonesia (Persero) Tbk.', 'Financials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('BMRI', 'Bank Mandiri (Persero) Tbk.', 'Financials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('BBNI', 'Bank Negara Indonesia (Persero) Tbk.', 'Financials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('TLKM', 'Telkom Indonesia (Persero) Tbk.', 'Infrastructures', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('ASII', 'Astra International Tbk.', 'Industrials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('GOTO', 'GoTo Gojek Tokopedia Tbk.', 'Technology', 'Ekonomi Baru', TRUE, TRUE, TRUE, TRUE),
    ('BREN', 'Barito Renewables Energy Tbk.', 'Infrastructures', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('AMMN', 'Amman Mineral Internasional Tbk.', 'Basic Materials', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('ADRO', 'Alamtri Resources Indonesia Tbk.', 'Energy', 'Utama', TRUE, TRUE, TRUE, TRUE),
    ('ANTM', 'Aneka Tambang Tbk.', 'Basic Materials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('BRIS', 'Bank Syariah Indonesia Tbk.', 'Financials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('ICBP', 'Indofood CBP Sukses Makmur Tbk.', 'Consumer Non-Cyclicals', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('INDF', 'Indofood Sukses Makmur Tbk.', 'Consumer Non-Cyclicals', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('KLBF', 'Kalbe Farma Tbk.', 'Healthcare', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('MDKA', 'Merdeka Copper Gold Tbk.', 'Basic Materials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('PGAS', 'Perusahaan Gas Negara Tbk.', 'Energy', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('PTBA', 'Bukit Asam Tbk.', 'Energy', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('UNTR', 'United Tractors Tbk.', 'Industrials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('UNVR', 'Unilever Indonesia Tbk.', 'Consumer Non-Cyclicals', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('PGEO', 'Pertamina Geothermal Energy Tbk.', 'Infrastructures', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('BRPT', 'Barito Pacific Tbk.', 'Basic Materials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('CPIN', 'Charoen Pokphand Indonesia Tbk.', 'Consumer Non-Cyclicals', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('ISAT', 'Indosat Tbk.', 'Infrastructures', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('ITMG', 'Indo Tambangraya Megah Tbk.', 'Energy', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('MEDC', 'Medco Energi Internasional Tbk.', 'Energy', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('AMRT', 'Sumber Alfaria Trijaya Tbk.', 'Consumer Non-Cyclicals', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('INCO', 'Vale Indonesia Tbk.', 'Basic Materials', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('EXCL', 'XLSmart Telecom Sejahtera Tbk.', 'Infrastructures', 'Utama', TRUE, TRUE, FALSE, TRUE),
    ('BUKA', 'Bukalapak.com Tbk.', 'Technology', 'Ekonomi Baru', TRUE, FALSE, FALSE, FALSE)
ON CONFLICT (ticker) DO NOTHING;
