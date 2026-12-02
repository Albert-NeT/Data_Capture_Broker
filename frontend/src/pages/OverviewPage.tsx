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
    running_trade_watchlist: number;
    total_broksum_rows: number;
    distinct_trading_days: number;
    orderbook_tables_count: number;
    total_orderbook_snapshots: number;
    running_trade_partitions_count: number;
    total_running_trades: number;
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
  running_trade_engine: {
    is_running: boolean;
    scope: string;
    min_lot: number;
    rows_inserted: number;
    cycles: number;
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
      // ignore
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
  const jobPct =
    job && job.total_tasks > 0 ? Math.min(100, Math.round((jobDone / job.total_tasks) * 100)) : 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Dashboard</h1>
        <div className="flex flex-wrap gap-2.5">
          <button
            type="button"
            onClick={handleSyncTickers}
            disabled={syncing}
            className="inline-flex items-center gap-2 rounded-xl border border-gray-200 bg-white px-4 py-2 text-sm font-medium text-gray-700 shadow-theme-xs transition hover:bg-gray-50 disabled:opacity-50 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-gray-800"
          >
            <RefreshCw className={`h-4 w-4 ${syncing ? "animate-spin" : ""}`} />
            <span>{syncing ? "Syncing..." : "Sync Emiten"}</span>
          </button>
          <Link
            to="/broksum"
            className="inline-flex items-center gap-1.5 rounded-xl bg-brand-500 px-4 py-2 text-sm font-medium text-white shadow-theme-xs transition hover:bg-brand-600"
          >
            <span>Broker Summary</span>
            <ArrowUpRight className="h-4 w-4" />
          </Link>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-500 dark:bg-brand-500/15 dark:text-brand-400">
            <BarChart3 className="h-5 w-5" />
          </div>
          <div className="mt-4 text-xs font-medium text-gray-500 dark:text-gray-400">
            Emiten Aktif
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatInt(data?.kpis.active_tickers)}
            </div>
            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400">
              Watchlist: {formatInt(data?.kpis.orderbook_watchlist)}
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-400">
            <Database className="h-5 w-5" />
          </div>
          <div className="mt-4 text-xs font-medium text-gray-500 dark:text-gray-400">
            Data Broksum
          </div>
          <div className="mt-1 flex items-baseline justify-between">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatCompactId(data?.kpis.total_broksum_rows)}
            </div>
            <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-600 dark:bg-brand-500/15 dark:text-brand-400">
              {formatInt(data?.kpis.distinct_trading_days)} Hari
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-purple-50 text-purple-600 dark:bg-purple-500/15 dark:text-purple-400">
            <BookOpen className="h-5 w-5" />
          </div>
          <div className="mt-4 text-xs font-medium text-gray-500 dark:text-gray-400">
            Orderbook &amp; Running Trade
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {formatCompactId(data?.kpis.total_running_trades)}
            </div>
            <span className="rounded-full bg-purple-50 px-2.5 py-0.5 text-xs font-medium text-purple-700 dark:bg-purple-500/15 dark:text-purple-300">
              OB: {formatInt(data?.kpis.orderbook_tables_count)} • Partisi:{" "}
              {formatInt(data?.kpis.running_trade_partitions_count)}
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-400">
            <Server className="h-5 w-5" />
          </div>
          <div className="mt-4 text-xs font-medium text-gray-500 dark:text-gray-400">
            Worker Pool
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <div className="text-2xl font-bold text-gray-900 dark:text-white">
              {data?.kpis.worker_concurrency ?? 10}
            </div>
            <div className="flex flex-wrap gap-1.5">
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                  data?.orderbook_engine.is_running
                    ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                    : "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"
                }`}
              >
                OB: {data?.orderbook_engine.is_running ? "LIVE" : "IDLE"}
              </span>
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                  data?.running_trade_engine?.is_running
                    ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                    : "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"
                }`}
              >
                RT: {data?.running_trade_engine?.is_running ? "LIVE" : "IDLE"}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Chart + Latest Job */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-2 dark:border-gray-800 dark:bg-gray-900">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">
            Tren Tangkapan Harian
          </h2>

          {trend.length === 0 ? (
            <div className="mt-6 flex h-48 items-center justify-center rounded-xl border border-dashed border-gray-200 text-sm text-gray-400 dark:border-gray-800">
              Belum ada data tersimpan
            </div>
          ) : (
            <div className="mt-6 flex h-52 items-end gap-2.5 pt-4">
              {trend.map((bar) => {
                const heightPct = Math.max(
                  8,
                  Math.round((bar.tickers_captured / maxTrendVal) * 100)
                );
                return (
                  <div key={bar.trade_date} className="group flex flex-1 flex-col items-center gap-2">
                    <div className="text-[11px] font-semibold text-brand-600 opacity-0 transition group-hover:opacity-100 dark:text-brand-400">
                      {bar.tickers_captured}
                    </div>
                    <div className="flex h-36 w-full items-end justify-center rounded-lg bg-gray-100 p-1 dark:bg-gray-800/70">
                      <div
                        style={{ height: `${heightPct}%` }}
                        className="w-full max-w-8 rounded-md bg-brand-500 transition-all duration-300 group-hover:bg-brand-600"
                        title={`${bar.trade_date}: ${bar.tickers_captured} emiten`}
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

        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">Job Terakhir</h2>
          {job ? (
            <div className="mt-4 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-brand-600 dark:text-brand-400">
                  {job.job_type}
                </span>
                <span className="rounded-full bg-gray-100 px-2.5 py-0.5 text-xs font-semibold text-gray-700 dark:bg-gray-800 dark:text-gray-300">
                  {job.status}
                </span>
              </div>

              <div>
                <div className="flex justify-between text-xs font-medium">
                  <span className="text-gray-500">Progres</span>
                  <span className="text-gray-900 dark:text-white">{jobPct}%</span>
                </div>
                <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                  <div
                    style={{ width: `${jobPct}%` }}
                    className="h-full rounded-full bg-brand-500 transition-all duration-300"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2 pt-1 text-center">
                <div className="rounded-xl bg-emerald-50 p-2.5 dark:bg-emerald-500/10">
                  <div className="text-[11px] text-emerald-700 dark:text-emerald-400">Sukses</div>
                  <div className="mt-0.5 text-sm font-bold text-emerald-700 dark:text-emerald-300">
                    {formatInt(job.success_tasks)}
                  </div>
                </div>
                <div className="rounded-xl bg-gray-100 p-2.5 dark:bg-gray-800">
                  <div className="text-[11px] text-gray-500">Kosong</div>
                  <div className="mt-0.5 text-sm font-bold text-gray-800 dark:text-gray-200">
                    {formatInt(job.empty_tasks)}
                  </div>
                </div>
                <div className="rounded-xl bg-red-50 p-2.5 dark:bg-red-500/10">
                  <div className="text-[11px] text-red-700 dark:text-red-400">Gagal</div>
                  <div className="mt-0.5 text-sm font-bold text-red-700 dark:text-red-300">
                    {formatInt(job.failed_tasks)}
                  </div>
                </div>
              </div>

              <div className="text-xs text-gray-400">{formatWitaTime(job.started_at)} WITA</div>
            </div>
          ) : (
            <div className="mt-8 text-center text-sm text-gray-400">Belum ada job</div>
          )}
        </div>
      </div>

      {/* Activity Feed */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-brand-500" />
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">Log Aktivitas</h2>
        </div>

        <div className="mt-4 max-h-56 space-y-2 overflow-y-auto pr-1">
          {events.length === 0 ? (
            <div className="py-6 text-center text-sm text-gray-400">Belum ada aktivitas</div>
          ) : (
            events.map((ev, i) => (
              <div
                key={`${ev.timestamp}-${i}`}
                className="flex items-center justify-between gap-4 rounded-xl border border-gray-100 bg-gray-50/70 px-3.5 py-2 text-xs dark:border-gray-800 dark:bg-gray-800/40"
              >
                <div className="flex items-center gap-2 truncate">
                  <CheckCircle2
                    className={`h-3.5 w-3.5 shrink-0 ${
                      ev.level === "error"
                        ? "text-red-500"
                        : ev.level === "warning"
                          ? "text-amber-500"
                          : "text-emerald-500"
                    }`}
                  />
                  <span className="truncate text-gray-700 dark:text-gray-200">{ev.message}</span>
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
