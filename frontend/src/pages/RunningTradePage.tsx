import { KeyboardEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import {
  Camera,
  Download,
  Flame,
  Pause,
  Play,
  Snowflake,
  Trash2,
  Zap,
} from "lucide-react";
import { apiFetch, formatCompactId, formatInt, formatWitaTime } from "../services/api";
import { DataTable } from "../components/DataTable";
import { ConfirmDialog } from "../components/ConfirmDialog";

interface RunningTradeItem {
  trade_date: string;
  executed_at: string;
  trade_number: number;
  ticker: string;
  price: number;
  change_pct: number;
  lot: number;
  trade_val: number;
  side: "BUY" | "SELL" | "NEUTRAL" | string;
  market_type: string;
  buyer_broker: string | null;
  seller_broker: string | null;
}

interface PartitionStat {
  partition_name: string;
  trade_date: string;
  row_count: number;
  distinct_tickers: number;
  size_bytes: number;
  size_pretty: string;
  last_executed_at: string | null;
}

interface RtStatusResp {
  engine: {
    is_running: boolean;
    scope: "watchlist" | "all_active" | string;
    min_lot: number;
    poll_interval_sec: number;
    flush_interval_ms: number;
    retention_days: number;
    cycles: number;
    trades_fetched: number;
    rows_inserted: number;
    duplicates_skipped: number;
    buffered_count: number;
    is_open_market: boolean;
  };
  partitions: PartitionStat[];
  watchlist: string[];
}

interface RtAnalyticsResp {
  summary: {
    trade_date: string;
    ticker: string | null;
    total_trades: number;
    buy_lot: number;
    sell_lot: number;
    net_lot: number;
    buy_val: number;
    sell_val: number;
    net_val: number;
    haka_ratio_pct: number;
    vwap: number;
    whale_trades_count: number;
  };
  screener: {
    ticker: string;
    last_price: number;
    buy_lot: number;
    sell_lot: number;
    net_lot: number;
    buy_val: number;
    sell_val: number;
    net_val: number;
    haka_pct: number;
    freq: number;
  }[];
  trade_book_ticker: string | null;
  trade_book: {
    price: number;
    buy_lot: number;
    sell_lot: number;
    total_lot: number;
    freq: number;
  }[];
}

type RightTab = "screener" | "tradebook" | "partitions";

const QUICK_TICKERS = ["BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "GOTO", "BREN", "AMMN", "ADRO"];
const MIN_LOT_PRESETS = [1, 10, 100, 500];
const WHALE_LOT_THRESHOLD = 500;

function formatClockWita(iso: string): string {
  try {
    return new Intl.DateTimeFormat("id-ID", {
      timeZone: "Asia/Makassar",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function RunningTradePage() {
  const [status, setStatus] = useState<RtStatusResp | null>(null);
  const [analytics, setAnalytics] = useState<RtAnalyticsResp | null>(null);
  const [trades, setTrades] = useState<RunningTradeItem[]>([]);

  const [scope, setScope] = useState<"watchlist" | "all_active">("watchlist");
  const [minLot, setMinLot] = useState<number>(1);
  const [selectedTicker, setSelectedTicker] = useState<string>("");
  const [sideFilter, setSideFilter] = useState<"ALL" | "BUY" | "SELL">("ALL");
  const [allowSim, setAllowSim] = useState<boolean>(false);
  const [tapePaused, setTapePaused] = useState<boolean>(false);
  const [wsLive, setWsLive] = useState<boolean>(false);

  const [activeTab, setActiveTab] = useState<RightTab>("screener");
  const [toast, setToast] = useState<string | null>(null);
  const [truncateTarget, setTruncateTarget] = useState<string | null>(null);

  const baseId = useId();
  const tabRefs = useRef<Record<RightTab, HTMLButtonElement | null>>({
    screener: null,
    tradebook: null,
    partitions: null,
  });
  const panelRefs = useRef<Record<RightTab, HTMLDivElement | null>>({
    screener: null,
    tradebook: null,
    partitions: null,
  });
  const tapePausedRef = useRef(tapePaused);
  tapePausedRef.current = tapePaused;

  const loadStatus = useCallback(async () => {
    try {
      const res = await apiFetch<RtStatusResp>("/api/running-trade/status");
      setStatus(res);
      if (res.engine.scope === "watchlist" || res.engine.scope === "all_active") {
        setScope(res.engine.scope);
      }
      setMinLot(res.engine.min_lot);
    } catch {
      // ignore transient network error
    }
  }, []);

  const loadAnalytics = useCallback(async () => {
    try {
      const params = new URLSearchParams({ min_whale_lot: String(WHALE_LOT_THRESHOLD) });
      if (selectedTicker.trim()) {
        params.set("ticker", selectedTicker.trim().toUpperCase());
      }
      const res = await apiFetch<RtAnalyticsResp>(`/api/running-trade/analytics?${params.toString()}`);
      setAnalytics(res);
    } catch {
      // ignore
    }
  }, [selectedTicker]);

  const loadRecentTrades = useCallback(async () => {
    try {
      const params = new URLSearchParams({
        min_lot: String(Math.max(1, minLot)),
        side: sideFilter,
        limit: "150",
      });
      if (selectedTicker.trim()) {
        params.set("ticker", selectedTicker.trim().toUpperCase());
      }
      const res = await apiFetch<{ count: number; trades: RunningTradeItem[] }>(
        `/api/running-trade/recent?${params.toString()}`
      );
      setTrades(res.trades);
    } catch {
      // ignore
    }
  }, [selectedTicker, sideFilter, minLot]);

  useEffect(() => {
    loadStatus();
    loadAnalytics();
    loadRecentTrades();
    const id = window.setInterval(() => {
      loadStatus();
      loadAnalytics();
    }, 3500);
    return () => window.clearInterval(id);
  }, [loadStatus, loadAnalytics, loadRecentTrades]);

  useEffect(() => {
    if (!tapePaused) {
      loadRecentTrades();
    }
  }, [tapePaused, loadRecentTrades]);

  // Dedicated Running Trade WebSocket stream (/ws/running-trade)
  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let unmounted = false;

    const connect = () => {
      if (unmounted) return;
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const params = new URLSearchParams({ min_lot: String(Math.max(1, minLot)) });
      if (selectedTicker.trim()) {
        params.set("ticker", selectedTicker.trim().toUpperCase());
      }
      if (sideFilter !== "ALL") {
        params.set("side", sideFilter);
      }
      ws = new WebSocket(`${proto}//${window.location.host}/ws/running-trade?${params.toString()}`);
      ws.onopen = () => setWsLive(true);
      ws.onmessage = (evt) => {
        if (tapePausedRef.current) return;
        try {
          const parsed = JSON.parse(evt.data);
          const incoming: RunningTradeItem[] = Array.isArray(parsed.trades) ? parsed.trades : [];
          if (incoming.length === 0) return;

          if (parsed.type === "RT_BACKLOG") {
            setTrades((prev) => {
              const map = new Map<string, RunningTradeItem>();
              for (const t of [...incoming, ...prev]) {
                map.set(`${t.trade_date}:${t.ticker}:${t.trade_number}`, t);
              }
              return Array.from(map.values())
                .sort((a, b) => b.trade_number - a.trade_number)
                .slice(0, 180);
            });
          } else if (parsed.type === "RT_BATCH") {
            setTrades((prev) => {
              const map = new Map<string, RunningTradeItem>();
              for (const t of [...incoming, ...prev]) {
                map.set(`${t.trade_date}:${t.ticker}:${t.trade_number}`, t);
              }
              return Array.from(map.values())
                .sort((a, b) => b.trade_number - a.trade_number)
                .slice(0, 180);
            });
          }
        } catch {
          // ignore malformed WS frame
        }
      };
      ws.onclose = () => {
        setWsLive(false);
        if (!unmounted) {
          reconnectTimer = window.setTimeout(connect, 3500);
        }
      };
      ws.onerror = () => ws?.close();
    };

    connect();
    return () => {
      unmounted = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, [selectedTicker, sideFilter, minLot]);

  // Sync find-in-page `beforematch` for `hidden="until-found"` panels
  useEffect(() => {
    const cleanups: (() => void)[] = [];
    (["screener", "tradebook", "partitions"] as RightTab[]).forEach((tabId) => {
      const node = panelRefs.current[tabId];
      if (!node) return;
      const handler = () => setActiveTab(tabId);
      node.addEventListener("beforematch", handler);
      cleanups.push(() => node.removeEventListener("beforematch", handler));
    });
    return () => cleanups.forEach((fn) => fn());
  }, []);

  const handleControl = async (action: "start" | "stop" | "capture_once") => {
    try {
      const res = await apiFetch<{ summary?: { fetched?: number; inserted?: number } }>(
        "/api/running-trade/control",
        {
          method: "POST",
          body: JSON.stringify({
            action,
            scope,
            min_lot: minLot,
            use_simulation_if_no_jwt: allowSim,
          }),
        }
      );
      await Promise.all([loadStatus(), loadAnalytics(), loadRecentTrades()]);
      if (action === "start") {
        setToast(`Running Trade Live aktif (${scope === "all_active" ? "Global" : "Watchlist"}, min ${minLot} lot).`);
      } else if (action === "stop") {
        setToast("Running Trade dihentikan dan buffer disimpan.");
      } else {
        setToast(
          `Ambil 1x selesai: ${formatInt(res.summary?.fetched)} trade ditarik, ${formatInt(res.summary?.inserted)} baris baru.`
        );
      }
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Gagal mengendalikan Running Trade");
    }
  };

  const handleScopeChange = async (preset: "lq45" | "all") => {
    try {
      await apiFetch(`/api/running-trade/watchlist/preset?preset=${preset}`, { method: "POST" });
      setScope(preset === "all" ? "all_active" : "watchlist");
      setToast(preset === "lq45" ? "Scope: Watchlist LQ45" : "Scope: Global Semua Emiten");
      await loadStatus();
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Gagal mengubah scope");
    }
  };

  const handleMinLotPreset = async (lot: number) => {
    const clean = Math.max(1, lot);
    setMinLot(clean);
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ running_trade_min_lot: clean }),
      });
    } catch {
      // ignore
    }
  };

  const executeTruncate = async () => {
    if (!truncateTarget) return;
    try {
      if (truncateTarget === "__ALL__") {
        await apiFetch("/api/running-trade/truncate", {
          method: "POST",
          body: JSON.stringify({ all_partitions: true }),
        });
        setToast("Seluruh partisi Running Trade dibersihkan.");
      } else {
        await apiFetch("/api/running-trade/truncate", {
          method: "POST",
          body: JSON.stringify({ trade_date: truncateTarget }),
        });
        setToast(`Partisi tanggal ${truncateTarget} berhasil dihapus.`);
      }
      setTruncateTarget(null);
      setTrades([]);
      await Promise.all([loadStatus(), loadAnalytics(), loadRecentTrades()]);
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Gagal menghapus partisi");
    }
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, current: RightTab) => {
    const order: RightTab[] = ["screener", "tradebook", "partitions"];
    const idx = order.indexOf(current);
    let nextIdx = -1;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % order.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + order.length) % order.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = order.length - 1;

    if (nextIdx >= 0) {
      e.preventDefault();
      const targetTab = order[nextIdx];
      setActiveTab(targetTab);
      tabRefs.current[targetTab]?.focus();
    }
  };

  const summary = analytics?.summary;
  const hakaPct = summary?.haka_ratio_pct ?? 50;
  const maxBookLot = Math.max(
    1,
    ...(analytics?.trade_book.map((lv) => Math.max(lv.buy_lot, lv.sell_lot)) ?? [1])
  );

  const csvQuery = new URLSearchParams({ min_lot: String(Math.max(1, minLot)) });
  if (selectedTicker.trim()) csvQuery.set("ticker", selectedTicker.trim().toUpperCase());

  const tabMeta: { id: RightTab; label: string }[] = [
    { id: "screener", label: "Screener HAKA/HAKI" },
    {
      id: "tradebook",
      label: `Trade Book${analytics?.trade_book_ticker ? ` (${analytics.trade_book_ticker})` : ""}`,
    },
    { id: "partitions", label: "Partisi DB" },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Running Trade</h1>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold ${
              wsLive
                ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                : "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
            }`}
          >
            <Zap className="h-3.5 w-3.5" />
            <span>{wsLive ? "Stream Terhubung" : "Menghubungkan"}</span>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
          <span>
            Siklus: <strong className="text-gray-800 dark:text-gray-200">{formatInt(status?.engine.cycles)}</strong>
          </span>
          <span>•</span>
          <span>
            Tersimpan: <strong className="text-gray-800 dark:text-gray-200">{formatInt(status?.engine.rows_inserted)}</strong>
          </span>
          <span>•</span>
          <span>
            Duplikat Dilewati: <strong className="text-gray-800 dark:text-gray-200">{formatInt(status?.engine.duplicates_skipped)}</strong>
          </span>
        </div>
      </div>

      {toast && (
        <div className="flex items-center justify-between rounded-xl border border-brand-200 bg-brand-50 px-4 py-2.5 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
          <span>{toast}</span>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="text-xs font-semibold underline"
          >
            Tutup
          </button>
        </div>
      )}

      {/* Control Bar */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1.5">
              <span className="text-xs font-medium text-gray-500">Scope:</span>
              <button
                type="button"
                onClick={() => handleScopeChange("lq45")}
                className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${
                  scope === "watchlist"
                    ? "bg-brand-500 text-white shadow-theme-xs"
                    : "border border-gray-200 bg-gray-50 text-gray-700 hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                }`}
              >
                Watchlist LQ45
              </button>
              <button
                type="button"
                onClick={() => handleScopeChange("all")}
                className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${
                  scope === "all_active"
                    ? "bg-brand-500 text-white shadow-theme-xs"
                    : "border border-gray-200 bg-gray-50 text-gray-700 hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                }`}
              >
                Global BEI
              </button>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-xs font-medium text-gray-500">Min Lot:</span>
              {MIN_LOT_PRESETS.map((lv) => (
                <button
                  key={lv}
                  type="button"
                  onClick={() => handleMinLotPreset(lv)}
                  className={`rounded-xl px-2.5 py-1.5 text-xs font-semibold transition ${
                    minLot === lv
                      ? "bg-brand-500 text-white shadow-theme-xs"
                      : "border border-gray-200 bg-gray-50 text-gray-700 hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                  }`}
                >
                  {lv}+
                </button>
              ))}
              <input
                type="number"
                min={1}
                max={100000}
                value={minLot}
                onChange={(e) => handleMinLotPreset(Number(e.target.value))}
                aria-label="Filter Minimum Lot"
                className="w-20 rounded-xl border border-gray-300 bg-white px-2.5 py-1.5 text-center text-xs font-semibold dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <label className="mr-1 flex items-center gap-1.5 text-xs text-gray-500">
              <input
                type="checkbox"
                checked={allowSim}
                onChange={(e) => setAllowSim(e.target.checked)}
                className="rounded"
              />
              <span>Mode Demo</span>
            </label>

            <button
              type="button"
              onClick={() => setTapePaused((p) => !p)}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition ${
                tapePaused
                  ? "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300"
                  : "border-gray-300 bg-white text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              }`}
            >
              <Snowflake className="h-3.5 w-3.5" />
              <span>{tapePaused ? "Lanjut Tape" : "Bekukan Tape"}</span>
            </button>

            <button
              type="button"
              onClick={() => handleControl("capture_once")}
              className="inline-flex items-center gap-1.5 rounded-xl border border-gray-300 bg-white px-3.5 py-2 text-xs font-semibold text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            >
              <Camera className="h-4 w-4" />
              <span>Ambil 1x</span>
            </button>

            {status?.engine.is_running ? (
              <button
                type="button"
                onClick={() => handleControl("stop")}
                className="inline-flex items-center gap-1.5 rounded-xl bg-red-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-red-700"
              >
                <Pause className="h-4 w-4" />
                <span>Stop</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => handleControl("start")}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                <Play className="h-4 w-4" />
                <span>Mulai Live</span>
              </button>
            )}
          </div>
        </div>
      </div>

      {/* HAKA vs HAKI Summary Strip */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="text-xs font-medium text-gray-500 dark:text-gray-400">HAKA (Aggressive Buy)</div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <strong className="text-xl font-bold text-emerald-600 tabular-nums dark:text-emerald-400">
              {formatCompactId(summary?.buy_val, 2)}
            </strong>
            <span className="text-xs font-semibold text-gray-600 tabular-nums dark:text-gray-300">
              {formatCompactId(summary?.buy_lot, 1)} Lot
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="text-xs font-medium text-gray-500 dark:text-gray-400">HAKI (Aggressive Sell)</div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <strong className="text-xl font-bold text-red-500 tabular-nums dark:text-red-400">
              {formatCompactId(summary?.sell_val, 2)}
            </strong>
            <span className="text-xs font-semibold text-gray-600 tabular-nums dark:text-gray-300">
              {formatCompactId(summary?.sell_lot, 1)} Lot
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 dark:text-gray-400">
            <span>Net Flow ({summary?.trade_date ?? "-"})</span>
            <span className="font-semibold text-gray-700 dark:text-gray-200">{hakaPct}% HAKA</span>
          </div>
          <div
            className={`mt-1.5 text-xl font-bold tabular-nums ${
              (summary?.net_val ?? 0) >= 0
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-red-500 dark:text-red-400"
            }`}
          >
            {(summary?.net_val ?? 0) >= 0 ? "+" : ""}
            {formatCompactId(summary?.net_val, 2)}
          </div>
          <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full bg-red-500/80">
            <div style={{ width: `${hakaPct}%` }} className="bg-emerald-500 transition-all duration-300" />
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 dark:text-gray-400">
            <span>VWAP &amp; Whale ({WHALE_LOT_THRESHOLD}+ Lot)</span>
            <Flame className="h-4 w-4 text-amber-500" />
          </div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <strong className="text-xl font-bold text-gray-900 tabular-nums dark:text-white">
              Rp {formatInt(summary?.vwap)}
            </strong>
            <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700 tabular-nums dark:bg-amber-500/15 dark:text-amber-300">
              {formatInt(summary?.whale_trades_count)} Whale
            </span>
          </div>
        </div>
      </div>

      {/* Main Content Grid */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Live Running Trade Tape */}
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-7 dark:border-gray-800 dark:bg-gray-900">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold text-gray-900 dark:text-white">
                Live Time &amp; Sales Tape
              </h2>
              <span className="rounded-md bg-gray-100 px-2 py-0.5 text-xs font-semibold text-gray-600 dark:bg-gray-800 dark:text-gray-300">
                {selectedTicker ? selectedTicker : "Semua Saham"}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                placeholder="Filter ticker..."
                value={selectedTicker}
                onChange={(e) => setSelectedTicker(e.target.value.toUpperCase())}
                aria-label="Filter ticker running trade"
                className="w-28 rounded-xl border border-gray-300 bg-white px-3 py-1.5 text-xs font-bold uppercase dark:border-gray-700 dark:bg-gray-800"
              />
              <select
                value={sideFilter}
                onChange={(e) => setSideFilter(e.target.value as "ALL" | "BUY" | "SELL")}
                aria-label="Filter sisi transaksi"
                className="rounded-xl border border-gray-300 bg-white px-2.5 py-1.5 text-xs font-semibold dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="ALL">Semua Sisi</option>
                <option value="BUY">HAKA (Buy)</option>
                <option value="SELL">HAKI (Sell)</option>
              </select>
              <a
                href={`/api/running-trade/export.csv?${csvQuery.toString()}`}
                title="Export CSV"
                className="inline-flex items-center gap-1 rounded-xl border border-gray-300 bg-white px-3 py-1.5 text-xs font-semibold text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
              >
                <Download className="h-3.5 w-3.5" />
                <span>CSV</span>
              </a>
            </div>
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => setSelectedTicker("")}
              className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                selectedTicker === ""
                  ? "bg-brand-500 text-white"
                  : "bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300"
              }`}
            >
              Semua
            </button>
            {QUICK_TICKERS.map((tk) => (
              <button
                key={tk}
                type="button"
                onClick={() => setSelectedTicker(tk)}
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                  selectedTicker === tk
                    ? "bg-brand-500 text-white"
                    : "bg-gray-100 text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300"
                }`}
              >
                {tk}
              </button>
            ))}
          </div>

          <div className="mt-4">
            <DataTable caption="Stream transaksi Running Trade real-time">
              <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
                <tr>
                  <th scope="col" className="px-2.5 py-2.5 whitespace-nowrap">Waktu</th>
                  <th scope="col" className="px-2.5 py-2.5 whitespace-nowrap">Emiten</th>
                  <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Harga</th>
                  <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">%</th>
                  <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Lot</th>
                  <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Nilai</th>
                  <th scope="col" className="px-2.5 py-2.5 text-center whitespace-nowrap">Aksi</th>
                  <th scope="col" className="px-2.5 py-2.5 text-center whitespace-nowrap">Broker</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 bg-white text-xs tabular-nums dark:divide-gray-800 dark:bg-gray-900">
                {trades.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="py-12 text-center text-gray-400">
                      Belum ada transaksi Running Trade terekam. Klik <strong>Ambil 1x</strong> atau{" "}
                      <strong>Mulai Live</strong>.
                    </td>
                  </tr>
                ) : (
                  trades.map((tr) => {
                    const isBuy = tr.side === "BUY";
                    const isSell = tr.side === "SELL";
                    const isWhale = tr.lot >= WHALE_LOT_THRESHOLD;
                    return (
                      <tr
                        key={`${tr.trade_date}-${tr.ticker}-${tr.trade_number}`}
                        className={`transition ${
                          isWhale
                            ? "bg-amber-50/70 dark:bg-amber-500/10"
                            : "hover:bg-gray-50 dark:hover:bg-gray-800/50"
                        }`}
                      >
                        <td className="px-2.5 py-2 font-mono text-gray-500 whitespace-nowrap dark:text-gray-400">
                          {formatClockWita(tr.executed_at)}
                        </td>
                        <th scope="row" className="px-2.5 py-2 text-left font-bold whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => setSelectedTicker(tr.ticker)}
                            className="text-brand-600 hover:underline dark:text-brand-400"
                          >
                            {tr.ticker}
                          </button>
                        </th>
                        <td
                          className={`px-2.5 py-2 text-right font-bold whitespace-nowrap ${
                            tr.change_pct > 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : tr.change_pct < 0
                                ? "text-red-500 dark:text-red-400"
                                : "text-gray-800 dark:text-gray-200"
                          }`}
                        >
                          {formatInt(tr.price)}
                        </td>
                        <td
                          className={`px-2.5 py-2 text-right whitespace-nowrap ${
                            tr.change_pct > 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : tr.change_pct < 0
                                ? "text-red-500 dark:text-red-400"
                                : "text-gray-500"
                          }`}
                        >
                          {tr.change_pct > 0 ? "+" : ""}
                          {tr.change_pct.toFixed(2)}%
                        </td>
                        <td className="px-2.5 py-2 text-right font-semibold whitespace-nowrap">
                          <span className="inline-flex items-center gap-1">
                            {isWhale && <Flame className="h-3.5 w-3.5 text-amber-500" />}
                            <span>{formatInt(tr.lot)}</span>
                          </span>
                        </td>
                        <td className="px-2.5 py-2 text-right text-gray-700 whitespace-nowrap dark:text-gray-300">
                          {formatCompactId(tr.trade_val, 1)}
                        </td>
                        <td className="px-2.5 py-2 text-center whitespace-nowrap">
                          <span
                            className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${
                              isBuy
                                ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                                : isSell
                                  ? "bg-red-50 text-red-600 dark:bg-red-500/15 dark:text-red-400"
                                  : "bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"
                            }`}
                          >
                            {isBuy ? "HAKA" : isSell ? "HAKI" : tr.side}
                          </span>
                        </td>
                        <td className="px-2.5 py-2 text-center font-mono text-[11px] text-gray-500 whitespace-nowrap">
                          {tr.buyer_broker || tr.seller_broker
                            ? `${tr.buyer_broker ?? "--"} / ${tr.seller_broker ?? "--"}`
                            : "-"}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </DataTable>
          </div>
        </div>

        {/* Right: Tabbed Screener, Trade Book & Partitions */}
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-5 dark:border-gray-800 dark:bg-gray-900">
          <div
            role="tablist"
            aria-label="Analisis dan Penyimpanan Running Trade"
            className="border-b border-gray-200 dark:border-gray-800"
          >
            {tabMeta.map((tab) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[tab.id] = el;
                  }}
                  id={`${baseId}-tab-${tab.id}`}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  tabIndex={selected ? 0 : -1}
                  onClick={() => setActiveTab(tab.id)}
                  onKeyDown={(e) => handleTabKeyDown(e, tab.id)}
                  className={`px-3.5 py-2.5 text-xs font-semibold whitespace-nowrap transition ${
                    selected
                      ? "text-brand-600 dark:text-brand-400"
                      : "text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-200"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <div className="mt-4 grid">
            {/* Panel 1: Screener HAKA/HAKI */}
            <div
              ref={(el) => {
                panelRefs.current.screener = el;
              }}
              role="tabpanel"
              aria-labelledby={`${baseId}-tab-screener`}
              tabIndex={activeTab === "screener" ? 0 : undefined}
              hidden={activeTab !== "screener" ? ("until-found" as unknown as boolean) : undefined}
              className="col-start-1 row-start-1 min-w-0"
            >
              <div>
                <DataTable caption="Peringkat Net HAKA dan HAKI lintas saham">
                  <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
                    <tr>
                      <th scope="col" className="px-2.5 py-2.5 whitespace-nowrap">Emiten</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Last</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Net Lot</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Net Val</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">HAKA %</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 bg-white text-xs tabular-nums dark:divide-gray-800 dark:bg-gray-900">
                    {(analytics?.screener.length ?? 0) === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-10 text-center text-gray-400">
                          Belum ada ringkasan HAKA/HAKI hari ini
                        </td>
                      </tr>
                    ) : (
                      analytics?.screener.map((row) => (
                        <tr
                          key={row.ticker}
                          onClick={() => setSelectedTicker(row.ticker)}
                          className="cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800/50"
                        >
                          <th scope="row" className="px-2.5 py-2 text-left font-bold whitespace-nowrap">
                            <span className="text-brand-600 dark:text-brand-400">{row.ticker}</span>
                            <span className="ml-1.5 text-[10px] font-normal text-gray-400">
                              {formatInt(row.freq)}x
                            </span>
                          </th>
                          <td className="px-2.5 py-2 text-right font-semibold whitespace-nowrap">
                            {formatInt(row.last_price)}
                          </td>
                          <td
                            className={`px-2.5 py-2 text-right font-medium whitespace-nowrap ${
                              row.net_lot >= 0
                                ? "text-emerald-600 dark:text-emerald-400"
                                : "text-red-500 dark:text-red-400"
                            }`}
                          >
                            {row.net_lot >= 0 ? "+" : ""}
                            {formatCompactId(row.net_lot, 1)}
                          </td>
                          <td
                            className={`px-2.5 py-2 text-right font-bold whitespace-nowrap ${
                              row.net_val >= 0
                                ? "text-emerald-600 dark:text-emerald-400"
                                : "text-red-500 dark:text-red-400"
                            }`}
                          >
                            {row.net_val >= 0 ? "+" : ""}
                            {formatCompactId(row.net_val, 1)}
                          </td>
                          <td className="px-2.5 py-2 text-right whitespace-nowrap">
                            <span className="font-semibold">{row.haka_pct.toFixed(1)}%</span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </DataTable>
              </div>
            </div>

            {/* Panel 2: Trade Book (Volume by Price Level) */}
            <div
              ref={(el) => {
                panelRefs.current.tradebook = el;
              }}
              role="tabpanel"
              aria-labelledby={`${baseId}-tab-tradebook`}
              tabIndex={activeTab === "tradebook" ? 0 : undefined}
              hidden={activeTab !== "tradebook" ? ("until-found" as unknown as boolean) : undefined}
              className="col-start-1 row-start-1 min-w-0"
            >
              <div>
                <DataTable caption="Distribusi volume transaksi per level harga">
                  <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
                    <tr>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">HAKA Lot</th>
                      <th scope="col" className="px-2.5 py-2.5 text-center whitespace-nowrap">Harga</th>
                      <th scope="col" className="px-2.5 py-2.5 text-left whitespace-nowrap">HAKI Lot</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Freq</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 bg-white text-xs tabular-nums dark:divide-gray-800 dark:bg-gray-900">
                    {(analytics?.trade_book.length ?? 0) === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-10 text-center text-gray-400">
                          Belum ada Trade Book untuk emiten ini
                        </td>
                      </tr>
                    ) : (
                      analytics?.trade_book.map((lv) => {
                        const buyW = Math.min(100, Math.round((lv.buy_lot / maxBookLot) * 100));
                        const sellW = Math.min(100, Math.round((lv.sell_lot / maxBookLot) * 100));
                        return (
                          <tr key={lv.price}>
                            <td className="px-2.5 py-2 text-right font-medium text-emerald-600 dark:text-emerald-400">
                              <div>{formatInt(lv.buy_lot)}</div>
                              <div className="mt-1 ml-auto h-1.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                                <div
                                  style={{ width: `${buyW}%` }}
                                  className="ml-auto h-full bg-emerald-500"
                                />
                              </div>
                            </td>
                            <th scope="row" className="px-2.5 py-2 text-center font-bold whitespace-nowrap">
                              {formatInt(lv.price)}
                            </th>
                            <td className="px-2.5 py-2 text-left font-medium text-red-500 dark:text-red-400">
                              <div>{formatInt(lv.sell_lot)}</div>
                              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                                <div style={{ width: `${sellW}%` }} className="h-full bg-red-500" />
                              </div>
                            </td>
                            <td className="px-2.5 py-2 text-right text-gray-500 whitespace-nowrap">
                              {formatInt(lv.freq)}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </DataTable>
              </div>
            </div>

            {/* Panel 3: Partisi DB */}
            <div
              ref={(el) => {
                panelRefs.current.partitions = el;
              }}
              role="tabpanel"
              aria-labelledby={`${baseId}-tab-partitions`}
              tabIndex={activeTab === "partitions" ? 0 : undefined}
              hidden={activeTab !== "partitions" ? ("until-found" as unknown as boolean) : undefined}
              className="col-start-1 row-start-1 min-w-0"
            >
              <div>
                {(status?.partitions.length ?? 0) > 0 && (
                  <div className="mb-3 flex justify-end">
                    <button
                      type="button"
                      onClick={() => setTruncateTarget("__ALL__")}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      <span>Kosongkan Semua Partisi</span>
                    </button>
                  </div>
                )}

                <DataTable caption="Daftar partisi harian tabel running_trades">
                  <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
                    <tr>
                      <th scope="col" className="px-2.5 py-2.5 whitespace-nowrap">Tanggal</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Baris</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Emiten</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Ukuran</th>
                      <th scope="col" className="px-2.5 py-2.5 text-right whitespace-nowrap">Aksi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100 bg-white text-xs tabular-nums dark:divide-gray-800 dark:bg-gray-900">
                    {(status?.partitions.length ?? 0) === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-10 text-center text-gray-400">
                          Belum ada partisi terekam
                        </td>
                      </tr>
                    ) : (
                      status?.partitions.map((pt) => (
                        <tr key={pt.partition_name} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                          <th scope="row" className="px-2.5 py-2.5 text-left font-bold whitespace-nowrap">
                            <div>{pt.trade_date}</div>
                            <div className="text-[10px] font-normal text-gray-400">
                              {formatWitaTime(pt.last_executed_at)}
                            </div>
                          </th>
                          <td className="px-2.5 py-2.5 text-right font-semibold whitespace-nowrap">
                            {formatInt(pt.row_count)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right whitespace-nowrap">
                            {formatInt(pt.distinct_tickers)}
                          </td>
                          <td className="px-2.5 py-2.5 text-right text-gray-500 whitespace-nowrap">
                            {pt.size_pretty}
                          </td>
                          <td className="px-2.5 py-2.5 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              {pt.trade_date !== "DEFAULT" && (
                                <>
                                  <a
                                    href={`/api/running-trade/export.csv?trade_date=${pt.trade_date}`}
                                    title={`Export CSV ${pt.trade_date}`}
                                    className="rounded-lg border border-gray-200 p-1.5 text-gray-600 hover:bg-gray-100 dark:border-gray-700 dark:text-gray-300"
                                  >
                                    <Download className="h-3.5 w-3.5" />
                                  </a>
                                  <button
                                    type="button"
                                    onClick={() => setTruncateTarget(pt.trade_date)}
                                    title={`Hapus partisi ${pt.trade_date}`}
                                    className="rounded-lg border border-red-200 p-1.5 text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </DataTable>
              </div>
            </div>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={truncateTarget !== null}
        title={
          truncateTarget === "__ALL__"
            ? "Kosongkan Seluruh Partisi Running Trade?"
            : `Hapus Partisi Running Trade ${truncateTarget}?`
        }
        description="Seluruh rekaman transaksi Running Trade pada partisi yang dipilih akan dihapus permanen."
        confirmLabel="Hapus Partisi"
        onConfirm={executeTruncate}
        onClose={() => setTruncateTarget(null)}
      />
    </div>
  );
}
