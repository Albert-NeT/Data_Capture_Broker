import { useEffect, useState } from "react";
import { Camera, Download, Pause, Play, Trash2 } from "lucide-react";
import { apiFetch, formatCompactId, formatInt, formatWitaTime } from "../services/api";
import { DataTable } from "../components/DataTable";
import { ConfirmDialog } from "../components/ConfirmDialog";

interface OrderbookLevel {
  level: number;
  bid_price: number;
  bid_lot: number;
  bid_freq: number;
  ask_price: number;
  ask_lot: number;
  ask_freq: number;
}

interface OrderbookSnapshot {
  ticker: string;
  table: string;
  captured_at: string;
  open_price: number;
  high_price: number;
  low_price: number;
  prev_price: number;
  last_price: number;
  ara_price: number;
  arb_price: number;
  total_lot: number;
  total_val: number;
  avg_price: number;
  total_bid_lot: number;
  total_bid_freq: number;
  total_ask_lot: number;
  total_ask_freq: number;
  depth_captured: number;
  levels: OrderbookLevel[];
}

interface TableStat {
  ticker: string;
  table_name: string;
  row_count: number;
  size_pretty: string;
  last_captured: string | null;
  last_depth: number | null;
}

interface OrderbookStatusResp {
  engine: {
    is_running: boolean;
    max_levels: number;
    poll_interval_sec: number;
    rows_inserted: number;
    dedup_skipped: number;
    cycles: number;
  };
  tables: TableStat[];
}

export function OrderbookPage() {
  const [status, setStatus] = useState<OrderbookStatusResp | null>(null);
  const [maxLevels, setMaxLevels] = useState<number>(5);
  const [selectedTicker, setSelectedTicker] = useState("BBCA");
  const [snapshot, setSnapshot] = useState<OrderbookSnapshot | null>(null);
  const [allowSim, setAllowSim] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [truncateTarget, setTruncateTarget] = useState<string | null>(null);

  const loadStatus = async () => {
    try {
      const res = await apiFetch<OrderbookStatusResp>("/api/orderbook/status");
      setStatus(res);
      setMaxLevels(res.engine.max_levels);
    } catch {
      // ignore
    }
  };

  const loadSnapshot = async (tk: string, fetchIfEmpty = false) => {
    try {
      const res = await apiFetch<{ ticker: string; snapshot: OrderbookSnapshot | null }>(
        `/api/orderbook/snapshot/${tk}?fetch_if_empty=${fetchIfEmpty}&allow_simulation=${allowSim}`
      );
      setSnapshot(res.snapshot);
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Gagal memuat Orderbook");
    }
  };

  useEffect(() => {
    loadStatus();
    loadSnapshot(selectedTicker, false);
    const id = window.setInterval(() => {
      loadStatus();
      loadSnapshot(selectedTicker, false);
    }, 3000);
    return () => window.clearInterval(id);
  }, [selectedTicker, allowSim]);

  const handleControl = async (action: "start" | "stop" | "capture_once") => {
    try {
      await apiFetch("/api/orderbook/control", {
        method: "POST",
        body: JSON.stringify({
          action,
          max_levels: maxLevels,
          use_simulation_if_no_jwt: allowSim,
        }),
      });
      await loadStatus();
      await loadSnapshot(selectedTicker, true);
      setToast(
        action === "start"
          ? `Live Orderbook dimulai (${maxLevels} baris).`
          : action === "stop"
            ? "Live Orderbook dihentikan."
            : `Snapshot 1x selesai diambil (${maxLevels} baris).`
      );
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Gagal mengeksekusi kontrol Orderbook");
    }
  };

  const handleDepthPreset = async (lv: number) => {
    setMaxLevels(lv);
    await apiFetch("/api/settings", {
      method: "PUT",
      body: JSON.stringify({ orderbook_max_levels: lv }),
    });
    setToast(`Kedalaman baris Orderbook disimpan ke config.yaml: ${lv} baris.`);
  };

  const handleApplyScope = async (preset: "lq45" | "all") => {
    await apiFetch(`/api/orderbook/watchlist/preset?preset=${preset}`, { method: "POST" });
    setToast(
      preset === "lq45"
        ? "Watchlist Orderbook diset ke saham unggulan LQ45."
        : "Watchlist Orderbook diset ke seluruh emiten aktif."
    );
    await loadStatus();
  };

  const executeTruncate = async () => {
    if (!truncateTarget) return;
    if (truncateTarget === "__ALL__") {
      await apiFetch("/api/orderbook/truncate-all", { method: "POST" });
      setToast("Seluruh tabel orderbook.ob_<ticker> berhasil di-truncate secara aman.");
    } else {
      await apiFetch(`/api/orderbook/truncate/${truncateTarget}`, { method: "POST" });
      setToast(`Tabel orderbook.ob_${truncateTarget.toLowerCase()} berhasil di-truncate.`);
    }
    setTruncateTarget(null);
    await loadStatus();
    await loadSnapshot(selectedTicker, false);
  };

  const maxLotInBook = Math.max(
    1,
    ...(snapshot?.levels.flatMap((l) => [l.bid_lot, l.ask_lot]) ?? [1])
  );
  const totBid = snapshot?.total_bid_lot ?? 0;
  const totAsk = snapshot?.total_ask_lot ?? 0;
  const bidRatioPct = totBid + totAsk > 0 ? Math.round((totBid / (totBid + totAsk)) * 100) : 50;

  const priceColor = (price: number, prev: number) => {
    if (!prev || price === prev) return "text-gray-800 dark:text-gray-200";
    return price > prev
      ? "text-emerald-600 dark:text-emerald-400"
      : "text-red-500 dark:text-red-400";
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
          Orderbook Capture & Per-Ticker Table Manager
        </h1>
        <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
          Sesuai arahan profesor: kedalaman baris dinamis (ideal 4–6 baris di file setting) dan skema{" "}
          <code>orderbook.ob_&lt;ticker&gt;</code> agar <code>TRUNCATE</code> bebas tabrakan dengan proses inject.
        </p>
      </div>

      {toast && (
        <div className="flex items-center justify-between rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
          <span>{toast}</span>
          <button type="button" onClick={() => setToast(null)} className="text-xs font-semibold underline">
            Tutup
          </button>
        </div>
      )}

      {/* Dynamic Row Depth & Session Control Card */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="text-xs font-semibold tracking-wide text-gray-500 uppercase">
              Pengaturan Jumlah Baris Orderbook (File Config & Runtime)
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {[3, 4, 5, 6, 10].map((lv) => (
                <button
                  key={lv}
                  type="button"
                  onClick={() => handleDepthPreset(lv)}
                  className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition ${
                    maxLevels === lv
                      ? "bg-brand-500 text-white shadow-theme-xs"
                      : "border border-gray-200 bg-gray-50 text-gray-700 hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                  }`}
                >
                  {lv} Baris {lv >= 4 && lv <= 6 ? "★" : ""}
                </button>
              ))}
              <input
                type="number"
                min={1}
                max={12}
                value={maxLevels}
                onChange={(e) => handleDepthPreset(Number(e.target.value))}
                aria-label="Custom jumlah baris Orderbook"
                className="w-18 rounded-xl border border-gray-300 bg-white px-2.5 py-1.5 text-center text-sm font-semibold dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <label className="mr-2 flex items-center gap-2 text-xs text-gray-600 dark:text-gray-400">
              <input
                type="checkbox"
                checked={allowSim}
                onChange={(e) => setAllowSim(e.target.checked)}
                className="rounded"
              />
              <span>Simulasi Demo bila tanpa JWT</span>
            </label>

            <button
              type="button"
              onClick={() => handleControl("capture_once")}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-300 bg-white px-4 py-2.5 text-sm font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200"
            >
              <Camera className="h-4 w-4" />
              <span>Capture 1x</span>
            </button>

            {status?.engine.is_running ? (
              <button
                type="button"
                onClick={() => handleControl("stop")}
                className="inline-flex items-center gap-2 rounded-xl bg-red-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-red-700"
              >
                <Pause className="h-4 w-4" />
                <span>Stop Live</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => handleControl("start")}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-emerald-700"
              >
                <Play className="h-4 w-4" />
                <span>Start Live Stream</span>
              </button>
            )}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-3 text-xs text-gray-500 dark:border-gray-800 dark:text-gray-400">
          <div>
            Siklus Poller: <strong>{formatInt(status?.engine.cycles)}</strong> | Snapshot Tersimpan:{" "}
            <strong>{formatInt(status?.engine.rows_inserted)}</strong> | Deduplikasi Di-skip:{" "}
            <strong>{formatInt(status?.engine.dedup_skipped)}</strong>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => handleApplyScope("lq45")}
              className="underline hover:text-brand-500"
            >
              Set Watchlist = LQ45
            </button>
            <span>•</span>
            <button
              type="button"
              onClick={() => handleApplyScope("all")}
              className="underline hover:text-brand-500"
            >
              Set Watchlist = Seluruh Emiten
            </button>
          </div>
        </div>
      </div>

      {/* Main Grid: Stockbit Orderbook Card (Left) + Per-Ticker Table Manager (Right) */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Live Orderbook Viewer (Matching Screenshot 2) */}
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-6 dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-bold text-gray-900 dark:text-white">
                ORDERBOOK — {selectedTicker}
              </h2>
              <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400">
                {snapshot?.depth_captured ?? maxLevels} Baris
              </span>
            </div>
            <input
              type="text"
              value={selectedTicker}
              onChange={(e) => setSelectedTicker(e.target.value.toUpperCase())}
              className="w-24 rounded-xl border border-gray-300 bg-white px-3 py-1.5 text-center text-sm font-bold uppercase dark:border-gray-700 dark:bg-gray-800"
            />
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5">
            {["BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "GOTO", "BREN", "AMMN", "ADRO"].map(
              (tk) => (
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
              )
            )}
          </div>

          {/* OHLC + ARA/ARB + Lot/Val/Avg Header Grid */}
          <div className="mt-4 grid grid-cols-3 gap-x-4 gap-y-2 rounded-xl bg-gray-50 p-3.5 text-xs dark:bg-gray-800/60">
            <div className="flex justify-between">
              <span className="text-gray-500">Open</span>
              <strong className={priceColor(snapshot?.open_price ?? 0, snapshot?.prev_price ?? 0)}>
                {formatInt(snapshot?.open_price)}
              </strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Prev</span>
              <strong>{formatInt(snapshot?.prev_price)}</strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Lot</span>
              <strong className="text-emerald-600 dark:text-emerald-400">
                {formatCompactId(snapshot?.total_lot, 2)}
              </strong>
            </div>

            <div className="flex justify-between">
              <span className="text-gray-500">High</span>
              <strong className="text-emerald-600 dark:text-emerald-400">
                {formatInt(snapshot?.high_price)}
              </strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">ARA</span>
              <strong>{formatInt(snapshot?.ara_price)}</strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Val</span>
              <strong className="text-emerald-600 dark:text-emerald-400">
                {formatCompactId(snapshot?.total_val, 2)}
              </strong>
            </div>

            <div className="flex justify-between">
              <span className="text-gray-500">Low</span>
              <strong className="text-red-500 dark:text-red-400">
                {formatInt(snapshot?.low_price)}
              </strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">ARB</span>
              <strong>{formatInt(snapshot?.arb_price)}</strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Avg</span>
              <strong className="text-emerald-600 dark:text-emerald-400">
                {formatInt(snapshot?.avg_price)}
              </strong>
            </div>
          </div>

          <div className="mt-4">
            <DataTable caption={`Tabel Orderbook ${selectedTicker}`}>
              <thead className="bg-gray-100 text-xs font-semibold text-gray-600 dark:bg-gray-800 dark:text-gray-300">
                <tr>
                  <th className="px-2.5 py-2.5 text-center">Freq</th>
                  <th className="px-2.5 py-2.5 text-right">Lot</th>
                  <th className="border-r border-gray-200 px-2.5 py-2.5 text-center dark:border-gray-700">
                    Bid
                  </th>
                  <th className="px-2.5 py-2.5 text-center">Ask</th>
                  <th className="px-2.5 py-2.5 text-left">Lot</th>
                  <th className="px-2.5 py-2.5 text-center">Freq</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
                {!snapshot ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center text-xs text-gray-400">
                      Belum ada rekaman Orderbook untuk {selectedTicker}. Klik <strong>Capture 1x</strong> atau{" "}
                      <strong>Start Live Stream</strong>.
                    </td>
                  </tr>
                ) : (
                  snapshot.levels.map((lv) => {
                    const bidW = Math.min(100, Math.round((lv.bid_lot / maxLotInBook) * 100));
                    const askW = Math.min(100, Math.round((lv.ask_lot / maxLotInBook) * 100));
                    return (
                      <tr key={lv.level}>
                        <td className="px-2.5 py-2 text-center text-xs text-indigo-600 dark:text-indigo-400">
                          {formatInt(lv.bid_freq)}
                        </td>
                        <td className="px-2.5 py-2 text-right font-medium">
                          <div>{formatInt(lv.bid_lot)}</div>
                          <div className="mt-1 ml-auto h-1 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                            <div
                              style={{ width: `${bidW}%` }}
                              className="ml-auto h-full bg-red-400"
                            />
                          </div>
                        </td>
                        <td
                          className={`border-r border-gray-200 px-2.5 py-2 text-center font-bold dark:border-gray-800 ${priceColor(
                            lv.bid_price,
                            snapshot.prev_price
                          )}`}
                        >
                          {formatInt(lv.bid_price)}
                        </td>
                        <td
                          className={`px-2.5 py-2 text-center font-bold ${priceColor(
                            lv.ask_price,
                            snapshot.prev_price
                          )}`}
                        >
                          {formatInt(lv.ask_price)}
                        </td>
                        <td className="px-2.5 py-2 text-left font-medium">
                          <div>{formatInt(lv.ask_lot)}</div>
                          <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
                            <div style={{ width: `${askW}%` }} className="h-full bg-emerald-400" />
                          </div>
                        </td>
                        <td className="px-2.5 py-2 text-center text-xs text-indigo-600 dark:text-indigo-400">
                          {formatInt(lv.ask_freq)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
              {snapshot && (
                <tfoot className="border-t-2 border-gray-200 bg-gray-50 text-xs font-bold dark:border-gray-700 dark:bg-gray-800/80">
                  <tr>
                    <td className="px-2.5 py-2.5 text-center">{formatInt(totBid ? snapshot.total_bid_freq : 0)}</td>
                    <td className="px-2.5 py-2.5 text-right">{formatInt(totBid)}</td>
                    <td colSpan={2} className="px-3 py-2.5">
                      <div className="flex h-2 w-full overflow-hidden rounded-full bg-purple-500">
                        <div style={{ width: `${bidRatioPct}%` }} className="bg-sky-600" />
                      </div>
                    </td>
                    <td className="px-2.5 py-2.5 text-left">{formatInt(totAsk)}</td>
                    <td className="px-2.5 py-2.5 text-center">{formatInt(totAsk ? snapshot.total_ask_freq : 0)}</td>
                  </tr>
                </tfoot>
              )}
            </DataTable>
          </div>
        </div>

        {/* Per-Ticker Table Manager (`orderbook.ob_<ticker>`) */}
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs lg:col-span-6 dark:border-gray-800 dark:bg-gray-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-gray-900 dark:text-white">
                Manajer Tabel Per-Ticker (<code>orderbook.ob_*</code>)
              </h2>
              <p className="text-xs text-gray-500 dark:text-gray-400">
                Isolasi per saham memastikan proses <code>TRUNCATE</code> tidak pernah memblokir saham lain.
              </p>
            </div>
            {(status?.tables.length ?? 0) > 0 && (
              <button
                type="button"
                onClick={() => setTruncateTarget("__ALL__")}
                className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Truncate Semua</span>
              </button>
            )}
          </div>

          <div className="mt-4">
            <DataTable caption="Daftar tabel dinamis Orderbook per ticker">
              <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
                <tr>
                  <th className="px-3 py-2.5">Tabel PostgreSQL</th>
                  <th className="px-3 py-2.5 text-right">Baris</th>
                  <th className="px-3 py-2.5 text-right">Ukuran</th>
                  <th className="px-3 py-2.5">Update Terakhir</th>
                  <th className="px-3 py-2.5 text-right">Aksi</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
                {(status?.tables.length ?? 0) === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-xs text-gray-400">
                      Tabel dinamis akan otomatis dibuat saat Orderbook mulai merekam.
                    </td>
                  </tr>
                ) : (
                  status?.tables.map((tb) => (
                    <tr key={tb.table_name} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                      <td className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => setSelectedTicker(tb.ticker)}
                          className="font-mono text-xs font-semibold text-brand-600 hover:underline dark:text-brand-400"
                        >
                          {tb.table_name}
                        </button>
                      </td>
                      <td className="px-3 py-2.5 text-right font-semibold">
                        {formatInt(tb.row_count)}
                      </td>
                      <td className="px-3 py-2.5 text-right text-xs text-gray-500">
                        {tb.size_pretty}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-gray-500">
                        {formatWitaTime(tb.last_captured)}
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <a
                            href={`/api/orderbook/export/${tb.ticker}.csv`}
                            title="Export CSV"
                            className="rounded-lg border border-gray-200 p-1.5 text-gray-600 hover:bg-gray-100 dark:border-gray-700 dark:text-gray-300"
                          >
                            <Download className="h-3.5 w-3.5" />
                          </a>
                          <button
                            type="button"
                            onClick={() => setTruncateTarget(tb.ticker)}
                            title={`Truncate ${tb.table_name}`}
                            className="rounded-lg border border-red-200 p-1.5 text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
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

      <ConfirmDialog
        open={truncateTarget !== null}
        title={
          truncateTarget === "__ALL__"
            ? "Truncate Seluruh Tabel Orderbook?"
            : `Truncate Tabel orderbook.ob_${truncateTarget?.toLowerCase()}?`
        }
        description="Data snapshot pada tabel target akan dikosongkan menggunakan Redis Pause Lock (<80ms) sehingga tidak mengganggu worker saham lainnya."
        confirmLabel="Ya, Truncate Tabel"
        onConfirm={executeTruncate}
        onClose={() => setTruncateTarget(null)}
      />
    </div>
  );
}
