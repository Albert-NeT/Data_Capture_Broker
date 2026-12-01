import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Database,
  RefreshCw,
  Server,
} from "lucide-react";
import { apiFetch, formatCompactId, formatInt, formatWitaTime } from "../services/api";
import { LiveEvent } from "../components/AppLayout";

interface OverviewData {
  jwt: {
    configured: boolean;
    is_valid: boolean;
    account_label: string | null;
    remaining_seconds: number | null;
  };
  kpis: {
    active_tickers: number;
    orderbook_watchlist: number;
    total_broksum_rows: number;
    distinct_trading_days: number;
    orderbook_tables_count: number;
    total_orderbook_snapshots: number;
    orderbook_max_levels: number;
    worker_concurrency: number;
  };
  latest_job: {
    id: string;
    job_type: string;
    status: string;
    total_tasks: number;
    success_tasks: number;
    empty_tasks: number;
    failed_tasks: number;
    started_at: string;
  } | null;
  orderbook_engine: {
    is_running: boolean;
    max_levels: number;
    rows_inserted: number;
    cycles: number;
  };
  scheduler: {
    alive: boolean;
    eod_cron_wita?: string;
    jobs: { id: string; next_run_time: string | null }[];
  };
  daily_trend: { trade_date: string; tickers_captured: number; broker_rows: number }[];
  recent_events: LiveEvent[];
}

export function OverviewPage({ liveEvents }: { liveEvents: LiveEvent[] }) {
  const [data, setData] = useState<OverviewData | null>(null);
  const [syncing, setSyncing] = useState(false);

  const loadOverview = async () => {
    try {
      const res = await apiFetch<OverviewData>("/api/overview");
      setData(res);
    } catch {
      // ignore transient network error
    }
  };

  useEffect(() => {
    loadOverview();
    const id = window.setInterval(loadOverview, 6000);
    return () => window.clearInterval(id);
  }, []);

  const handleSyncTickers = async () => {
    setSyncing(true);
    try {
      await apiFetch("/api/jobs/tickers/sync", { method: "POST" });
      await loadOverview();
    } finally {
      setSyncing(false);
    }
  };

  const events = liveEvents.length > 0 ? liveEvents : data?.recent_events ?? [];
  const trend = data?.daily_trend ?? [];
  const maxTrendVal = Math.max(1, ...trend.map((t) => t.tickers_captured));

  const job = data?.latest_job;
  const jobDone = job ? job.success_tasks + job.empty_tasks + job.failed_tasks : 0;
  const jobPct = job && job.total_tasks > 0 ? Math.min(100, Math.round((jobDone / job.total_tasks) * 100)) : 0;

  return (
    <div className="space-y-6">
      {/* Page Title & Quick Action */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
            IDX Data Capture Overview
          </h1>
          <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
            Monitoring terpadu Broker Summary seluruh ticker BEI & perekaman Orderbook dinamis.
          </p>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <button
            type="button"
            onClick={handleSyncTickers}
            disabled={syncing}
            className="inline-flex items-center gap-2 rounded-xl border border-gray-200 bg-white px-4 py-2.5 text-sm font-medium text-gray-700 shadow-theme-xs transition hover:bg-gray-50 disabled:opacity-50 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
          >
            <RefreshCw className={`h-4 w-4 ${syncing ? "animate-spin" : ""}`} />
            <span>{syncing ? "Menyinkronkan..." : "Sync Seluruh Ticker BEI"}</span>
          </button>
          <Link
            to="/broksum"
            className="inline-flex items-center gap-2 rounded-xl bg-brand-500 px-4 py-2.5 text-sm font-medium text-white shadow-theme-xs transition hover:bg-brand-600"
          >
            <span>Buka Panel Broksum</span>
            <ArrowUpRight className="h-4 w-4" />
          </Link>
        </div>
      </div>

      {/* 4 TailAdmin KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400">
            <BarChart3 className="h-5 w-5" />
          </div>
          <div className="mt-4 text-sm text-gray-500 dark:text-gray-400">Emiten Aktif BEI</div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatInt(data?.kpis.active_tickers)}
            </div>
            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400">
              Watchlist OB: {formatInt(data?.kpis.orderbook_watchlist)}
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-400">
            <Database className="h-5 w-5" />
          </div>
          <div className="mt-4 text-sm text-gray-500 dark:text-gray-400">Baris Broker Summary</div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatCompactId(data?.kpis.total_broksum_rows)}
            </div>
            <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-600 dark:bg-brand-500/15 dark:text-brand-400">
              {formatInt(data?.kpis.distinct_trading_days)} Hari Bursa
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-purple-50 text-purple-600 dark:bg-purple-500/15 dark:text-purple-400">
            <BookOpen className="h-5 w-5" />
          </div>
          <div className="mt-4 text-sm text-gray-500 dark:text-gray-400">
            Tabel Orderbook (1 Ticker = 1 Tabel)
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatInt(data?.kpis.orderbook_tables_count)} Tabel
            </div>
            <span className="rounded-full bg-purple-50 px-2.5 py-0.5 text-xs font-medium text-purple-700 dark:bg-purple-500/15 dark:text-purple-300">
              Depth: {data?.kpis.orderbook_max_levels ?? 5} Baris
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-400">
            <Server className="h-5 w-5" />
          </div>
          <div className="mt-4 text-sm text-gray-500 dark:text-gray-400">
            Async Worker Concurrency
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {data?.kpis.worker_concurrency ?? 10} Workers
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                data?.orderbook_engine.is_running
                  ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                  : "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"
              }`}
            >
              OB: {data?.orderbook_engine.is_running ? "LIVE" : "IDLE"}
            </span>
          </div>
        </div>
      </div>

      {/* Middle Section: 14-Day Capture Chart + Latest Job Card */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-2 dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-gray-900 dark:text-white">
                Tren Tangkapan Harian Broker Summary (14 Hari Terakhir)
              </h2>
              <p className="text-xs text-gray-500 dark:text-gray-400">
                Jumlah saham unik yang tersimpan per tanggal perdagangan bursa
              </p>
            </div>
          </div>

          {trend.length === 0 ? (
            <div className="mt-8 flex h-48 flex-col items-center justify-center rounded-xl border border-dashed border-gray-200 text-center dark:border-gray-800">
              <p className="text-sm font-medium text-gray-600 dark:text-gray-300">
                Belum ada data historis tersimpan
              </p>
              <p className="mt-1 text-xs text-gray-400">
                Jalankan Job 1 (Historis x Hari) atau Job 2 (EOD) pada menu Broker Summary.
              </p>
            </div>
          ) : (
            <div className="mt-6 flex h-52 items-end gap-2.5 pt-4">
              {trend.map((bar) => {
                const heightPct = Math.max(8, Math.round((bar.tickers_captured / maxTrendVal) * 100));
                return (
                  <div key={bar.trade_date} className="group flex flex-1 flex-col items-center gap-2">
                    <div className="text-[11px] font-semibold text-brand-600 opacity-0 transition group-hover:opacity-100 dark:text-brand-400">
                      {bar.tickers_captured}
                    </div>
                    <div className="flex h-36 w-full items-end justify-center rounded-lg bg-gray-100 p-1 dark:bg-gray-800/70">
                      <div
                        style={{ height: `${heightPct}%` }}
                        className="w-full max-w-8 rounded-md bg-brand-500 transition-all duration-300 group-hover:bg-brand-600"
                        title={`${bar.trade_date}: ${bar.tickers_captured} ticker (${bar.broker_rows} baris broker)`}
                      />
                    </div>
                    <span className="text-[11px] text-gray-500 dark:text-gray-400">
                      {bar.trade_date.slice(5)}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Latest Job Execution Progress */}
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">
            Status Job Terakhir
          </h2>
          {job ? (
            <div className="mt-4 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold tracking-wide text-brand-600 uppercase dark:text-brand-400">
                  {job.job_type}
                </span>
                <span className="rounded-full bg-gray-100 px-2.5 py-1 text-xs font-semibold text-gray-700 dark:bg-gray-800 dark:text-gray-300">
                  {job.status}
                </span>
              </div>

              <div>
                <div className="flex justify-between text-sm font-medium">
                  <span className="text-gray-600 dark:text-gray-400">Progres Eksekusi</span>
                  <span className="text-gray-900 dark:text-white">{jobPct}%</span>
                </div>
                <div className="mt-2 h-3 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                  <div
                    style={{ width: `${jobPct}%` }}
                    className="h-full rounded-full bg-brand-500 transition-all duration-300"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2 pt-2 text-center">
                <div className="rounded-xl bg-emerald-50 p-2.5 dark:bg-emerald-500/10">
                  <div className="text-xs text-emerald-700 dark:text-emerald-400">Sukses</div>
                  <div className="mt-0.5 text-base font-bold text-emerald-700 dark:text-emerald-300">
                    {formatInt(job.success_tasks)}
                  </div>
                </div>
                <div className="rounded-xl bg-gray-100 p-2.5 dark:bg-gray-800">
                  <div className="text-xs text-gray-600 dark:text-gray-400">0 Trade</div>
                  <div className="mt-0.5 text-base font-bold text-gray-800 dark:text-gray-200">
                    {formatInt(job.empty_tasks)}
                  </div>
                </div>
                <div className="rounded-xl bg-red-50 p-2.5 dark:bg-red-500/10">
                  <div className="text-xs text-red-700 dark:text-red-400">Gagal</div>
                  <div className="mt-0.5 text-base font-bold text-red-700 dark:text-red-300">
                    {formatInt(job.failed_tasks)}
                  </div>
                </div>
              </div>

              <div className="text-xs text-gray-500 dark:text-gray-400">
                Mulai: {formatWitaTime(job.started_at)} WITA
              </div>
            </div>
          ) : (
            <div className="mt-8 text-center text-sm text-gray-500 dark:text-gray-400">
              Belum ada job dijalankan.
            </div>
          )}
        </div>
      </div>

      {/* Live Event Stream */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Activity className="h-5 w-5 text-brand-500" />
            <h2 className="text-base font-semibold text-gray-900 dark:text-white">
              Live Worker & Scheduler Activity Feed
            </h2>
          </div>
          <span className="text-xs text-gray-400">Real-time Redis Pub/Sub</span>
        </div>

        <div className="mt-4 max-h-64 space-y-2 overflow-y-auto pr-1">
          {events.length === 0 ? (
            <div className="py-6 text-center text-sm text-gray-400">
              Menunggu aktivitas dari worker atau scheduler...
            </div>
          ) : (
            events.map((ev, i) => (
              <div
                key={`${ev.timestamp}-${i}`}
                className="flex items-start justify-between gap-4 rounded-xl border border-gray-100 bg-gray-50/70 px-4 py-2.5 text-xs dark:border-gray-800 dark:bg-gray-800/40"
              >
                <div className="flex items-center gap-2.5">
                  <CheckCircle2
                    className={`h-4 w-4 shrink-0 ${
                      ev.level === "error"
                        ? "text-red-500"
                        : ev.level === "warning"
                          ? "text-amber-500"
                          : "text-emerald-500"
                    }`}
                  />
                  <span className="font-semibold text-gray-700 dark:text-gray-200">
                    [{ev.type}]
                  </span>
                  <span className="text-gray-600 dark:text-gray-300">{ev.message}</span>
                </div>
                <span className="shrink-0 text-gray-400">{formatWitaTime(ev.timestamp)}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
