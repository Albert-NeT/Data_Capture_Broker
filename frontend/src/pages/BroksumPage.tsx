import { useEffect, useState } from "react";
import { Download, Play, Search, Trash2 } from "lucide-react";
import { apiFetch, formatCompactId, formatInt } from "../services/api";
import { DataTable } from "../components/DataTable";
import { ConfirmDialog } from "../components/ConfirmDialog";

interface BrokerRow {
  broker_code: string;
  broker_name: string;
  category: string;
  val: number;
  lot: number;
  freq: number;
  avg: number;
}

interface BroksumResponse {
  ticker: string;
  date_from: string;
  date_to: string;
  days_covered: number;
  market_type: string;
  investor_type: string;
  mode: "net" | "gross";
  bandar_action: string;
  bandar_score: number;
  top3_net_val: number;
  buyers: BrokerRow[];
  sellers: BrokerRow[];
}

function brokerCodeColor(category: string): string {
  if (category === "Foreign") return "text-red-500 dark:text-red-400";
  if (category === "Gov") return "text-emerald-600 dark:text-emerald-400";
  return "text-purple-600 dark:text-purple-400";
}

export function BroksumPage() {
  // Job Controls State
  const [histDays, setHistDays] = useState(10);
  const [histTickerFilter, setHistTickerFilter] = useState("");
  const [allowSim, setAllowSim] = useState(false);
  const [jobToast, setJobToast] = useState<string | null>(null);

  // Explorer State
  const [ticker, setTicker] = useState("BBCA");
  const [tickerInput, setTickerInput] = useState("BBCA");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [investorType, setInvestorType] = useState("ALL");
  const [marketType, setMarketType] = useState("RG");
  const [mode, setMode] = useState<"net" | "gross">("net");
  const [summary, setSummary] = useState<BroksumResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirmTruncate, setConfirmTruncate] = useState(false);

  const fetchSummary = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        ticker,
        market_type: marketType,
        investor_type: investorType,
        mode,
      });
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      const res = await apiFetch<BroksumResponse>(`/api/broksum/summary?${params.toString()}`);
      setSummary(res);
    } catch (err) {
      setJobToast(err instanceof Error ? err.message : "Gagal memuat data");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchSummary();
  }, [ticker, dateFrom, dateTo, investorType, marketType, mode]);

  const applyRangeDays = (daysBack: number) => {
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - Math.max(0, daysBack - 1));
    setDateFrom(start.toISOString().slice(0, 10));
    setDateTo(end.toISOString().slice(0, 10));
  };

  const triggerHistoricalJob = async () => {
    const tickers = histTickerFilter
      .split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    const res = await apiFetch<{ message: string }>("/api/jobs/broksum/historical", {
      method: "POST",
      body: JSON.stringify({
        days: histDays,
        tickers: tickers.length > 0 ? tickers : null,
        market_type: "RG",
        investor_type: "ALL",
        use_simulation_if_no_jwt: allowSim,
      }),
    });
    setJobToast(res.message);
    window.setTimeout(fetchSummary, 2500);
  };

  const triggerEodJob = async () => {
    const res = await apiFetch<{ message: string }>("/api/jobs/broksum/eod", {
      method: "POST",
      body: JSON.stringify({
        skip_readiness_probe: allowSim,
        use_simulation_if_no_jwt: allowSim,
      }),
    });
    setJobToast(res.message);
    window.setTimeout(fetchSummary, 2500);
  };

  const handleTruncateStaging = async () => {
    const res = await apiFetch<{ message: string }>("/api/broksum/truncate", { method: "POST" });
    setJobToast(res.message);
    await fetchSummary();
  };

  const maxRows = Math.max(summary?.buyers.length ?? 0, summary?.sellers.length ?? 0);
  // Marker position 0..100% from -100..+100 score
  const markerPct = Math.max(2, Math.min(98, ((summary?.bandar_score ?? 0) + 100) / 2));

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
            Broker Summary (Broksum) — Seluruh Ticker BEI
          </h1>
          <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
            Eksekusi Job 1 (Historis x Hari Harian) & Job 2 (Penutupan EOD 18:30 WITA) serta kalkulasi SQL dinamis.
          </p>
        </div>
      </div>

      {jobToast && (
        <div className="flex items-center justify-between rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
          <span>{jobToast}</span>
          <button
            type="button"
            onClick={() => setJobToast(null)}
            className="text-xs font-semibold underline"
          >
            Tutup
          </button>
        </div>
      )}

      {/* 2 Main Jobs Panel */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-gray-900 dark:text-white">
              Job 1 — Ambil Data Historis (x Hari Bursa)
            </h2>
            <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-600 dark:bg-brand-500/15 dark:text-brand-400">
              Daily Grain UPSERT
            </span>
          </div>
          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
            Menyimpan per tanggal harian sehingga akumulasi berapapun harinya dapat dijumlahkan instan via SQL.
          </p>
          <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label className="block text-xs font-medium text-gray-600 dark:text-gray-400">
                Jumlah Hari (x)
              </label>
              <input
                type="number"
                min={1}
                max={365}
                value={histDays}
                onChange={(e) => setHistDays(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <div className="sm:col-span-2">
              <label className="block text-xs font-medium text-gray-600 dark:text-gray-400">
                Filter Ticker (Kosongkan = SELURUH Ticker BEI)
              </label>
              <input
                type="text"
                placeholder="Misal: BBCA, BMRI, BBRI (atau kosongkan)"
                value={histTickerFilter}
                onChange={(e) => setHistTickerFilter(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
          </div>
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-gray-600 dark:text-gray-400">
              <input
                type="checkbox"
                checked={allowSim}
                onChange={(e) => setAllowSim(e.target.checked)}
                className="rounded"
              />
              <span>Gunakan Simulasi Demo bila JWT belum aktif</span>
            </label>
            <button
              type="button"
              onClick={triggerHistoricalJob}
              className="inline-flex items-center gap-2 rounded-xl bg-brand-500 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-600"
            >
              <Play className="h-4 w-4" />
              <span>Jalankan Job 1</span>
            </button>
          </div>
        </div>

        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-gray-900 dark:text-white">
              Job 2 — Ambil Data Penutupan Hari Ini (EOD)
            </h2>
            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400">
              Auto Cron: 18:30 WITA
            </span>
          </div>
          <p className="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
            Pasar tutup pukul 17:15 WITA, namun data Broksum Stockbit rilis sekitar pukul 18:00–19:00 WITA. Dilengkapi{" "}
            <strong>Readiness Probe</strong> otomatis sebelum menarik seluruh ticker.
          </p>
          <div className="mt-6 flex flex-wrap items-center justify-between gap-3 pt-2">
            <div className="text-xs text-gray-500 dark:text-gray-400">
              Cakupan: <strong>Seluruh Emiten Aktif (ALL, FOREIGN, DOMESTIC)</strong>
            </div>
            <button
              type="button"
              onClick={triggerEodJob}
              className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-emerald-700"
            >
              <Play className="h-4 w-4" />
              <span>Jalankan Job 2 Sekarang</span>
            </button>
          </div>
        </div>
      </div>

      {/* Stockbit-Style Broker Summary Explorer Card */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        {/* Filter Controls */}
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-gray-100 pb-5 dark:border-gray-800">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-500">Kode Saham</label>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (tickerInput.trim()) setTicker(tickerInput.trim().toUpperCase());
                }}
                className="mt-1 flex"
              >
                <input
                  type="text"
                  value={tickerInput}
                  onChange={(e) => setTickerInput(e.target.value.toUpperCase())}
                  className="w-28 rounded-l-xl border border-gray-300 bg-white px-3 py-2 text-sm font-bold uppercase dark:border-gray-700 dark:bg-gray-800"
                />
                <button
                  type="submit"
                  aria-label="Cari ticker"
                  className="rounded-r-xl bg-brand-500 px-3 text-white hover:bg-brand-600"
                >
                  <Search className="h-4 w-4" />
                </button>
              </form>
            </div>

            <div>
              <label className="block text-xs font-medium text-gray-500">Investor</label>
              <select
                value={investorType}
                onChange={(e) => setInvestorType(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="ALL">All Investor</option>
                <option value="FOREIGN">Foreign Only</option>
                <option value="DOMESTIC">Domestic Only</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-gray-500">Pasar</label>
              <select
                value={marketType}
                onChange={(e) => setMarketType(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="RG">Regular</option>
                <option value="TN">Tunai</option>
                <option value="NG">Negosiasi</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-gray-500">Dari Tanggal</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-gray-500">Sampai Tanggal</label>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div className="flex gap-1.5 pb-0.5">
              {[
                { label: "Latest", days: 0 },
                { label: "5H", days: 5 },
                { label: "20H", days: 20 },
              ].map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() =>
                    p.days === 0 ? (setDateFrom(""), setDateTo("")) : applyRangeDays(p.days)
                  }
                  className="rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs font-medium hover:bg-gray-100 dark:border-gray-700 dark:hover:bg-gray-800"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {/* Net / Gross Toggle */}
            <div className="inline-flex rounded-xl border border-gray-200 bg-gray-100 p-1 dark:border-gray-800 dark:bg-gray-800">
              <button
                type="button"
                onClick={() => setMode("net")}
                className={`rounded-lg px-3 py-1 text-xs font-semibold ${
                  mode === "net"
                    ? "bg-emerald-600 text-white"
                    : "text-gray-600 dark:text-gray-300"
                }`}
              >
                Net
              </button>
              <button
                type="button"
                onClick={() => setMode("gross")}
                className={`rounded-lg px-3 py-1 text-xs font-semibold ${
                  mode === "gross"
                    ? "bg-brand-500 text-white"
                    : "text-gray-600 dark:text-gray-300"
                }`}
              >
                Gross
              </button>
            </div>

            <a
              href={`/api/broksum/export.csv?ticker=${ticker}`}
              className="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-2 text-xs font-medium text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Export CSV</span>
            </a>

            <button
              type="button"
              onClick={() => setConfirmTruncate(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 px-3 py-2 text-xs font-medium text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400 dark:hover:bg-red-500/10"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Truncate Staging</span>
            </button>
          </div>
        </div>

        {/* Stockbit-Style Broker Action Spectrum Bar */}
        <div className="mt-5 rounded-xl bg-gray-50 p-4 dark:bg-gray-800/50">
          <div className="flex items-center justify-between text-xs font-semibold">
            <span className="text-gray-500 dark:text-gray-400">
              Broker Action — <strong className="text-gray-900 dark:text-white">{summary?.ticker}</strong>{" "}
              ({summary?.days_covered ?? 0} hari bursa terhitung)
            </span>
            <span
              className={`rounded-full px-3 py-0.5 font-bold ${
                (summary?.bandar_score ?? 0) > 10
                  ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300"
                  : (summary?.bandar_score ?? 0) < -10
                    ? "bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-300"
                    : "bg-gray-200 text-gray-700 dark:bg-gray-700 dark:text-gray-200"
              }`}
            >
              {summary?.bandar_action ?? "Neutral"}
            </span>
          </div>
          <div className="relative mt-3 h-3 w-full rounded-full bg-gradient-to-r from-red-500 via-gray-300 to-emerald-500 dark:via-gray-600">
            <div
              style={{ left: `${markerPct}%` }}
              className="absolute -top-1.5 h-6 w-2 -translate-x-1/2 rounded-full bg-purple-600 ring-2 ring-white dark:ring-gray-900"
            />
          </div>
          <div className="mt-2 flex justify-between text-[11px] font-medium text-gray-500 dark:text-gray-400">
            <span>Big Dist</span>
            <span>Neutral</span>
            <span>Big Acc</span>
          </div>
        </div>

        {/* Side-by-Side Buyer & Seller Table (Matching Screenshot 1) */}
        <div className="mt-5">
          <DataTable caption={`Tabel Broker Summary ${ticker}`}>
            <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
              <tr>
                <th className="px-3 py-3">BY</th>
                <th className="px-3 py-3 text-right">B.val</th>
                <th className="px-3 py-3 text-right">B.lot</th>
                <th className="px-3 py-3 text-right">B.Freq</th>
                <th className="border-r border-gray-200 px-3 py-3 text-right dark:border-gray-700">
                  B.avg
                </th>
                <th className="px-3 py-3">SL</th>
                <th className="px-3 py-3 text-right">S.val</th>
                <th className="px-3 py-3 text-right">S.lot</th>
                <th className="px-3 py-3 text-right">S.Freq</th>
                <th className="px-3 py-3 text-right">S.avg</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
              {loading ? (
                <tr>
                  <td colSpan={10} className="py-10 text-center text-gray-400">
                    Memuat data Broker Summary...
                  </td>
                </tr>
              ) : maxRows === 0 ? (
                <tr>
                  <td colSpan={10} className="py-10 text-center text-gray-400">
                    Belum ada data Broksum untuk {ticker} pada rentang tanggal ini. Jalankan Job 1 / Job 2 di atas.
                  </td>
                </tr>
              ) : (
                Array.from({ length: maxRows }).map((_, idx) => {
                  const b = summary?.buyers[idx];
                  const s = summary?.sellers[idx];
                  return (
                    <tr key={idx} className="hover:bg-gray-50/80 dark:hover:bg-gray-800/40">
                      <td
                        className={`px-3 py-2.5 font-bold ${b ? brokerCodeColor(b.category) : ""}`}
                        title={b ? `${b.broker_name} (${b.category})` : ""}
                      >
                        {b?.broker_code ?? "-"}
                      </td>
                      <td
                        className="px-3 py-2.5 text-right font-semibold text-emerald-600 dark:text-emerald-400"
                        title={b ? formatInt(b.val) : ""}
                      >
                        {b ? formatCompactId(b.val) : "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right text-emerald-600 dark:text-emerald-400">
                        {b ? formatCompactId(b.lot) : "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right text-emerald-600 dark:text-emerald-400">
                        {b ? formatCompactId(b.freq) : "-"}
                      </td>
                      <td className="border-r border-gray-200 px-3 py-2.5 text-right font-medium dark:border-gray-800">
                        {b ? formatInt(b.avg) : "-"}
                      </td>

                      <td
                        className={`px-3 py-2.5 font-bold ${s ? brokerCodeColor(s.category) : ""}`}
                        title={s ? `${s.broker_name} (${s.category})` : ""}
                      >
                        {s?.broker_code ?? "-"}
                      </td>
                      <td
                        className="px-3 py-2.5 text-right font-semibold text-red-500 dark:text-red-400"
                        title={s ? formatInt(s.val) : ""}
                      >
                        {s ? formatCompactId(s.val) : "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right text-red-500 dark:text-red-400">
                        {s ? formatCompactId(s.lot) : "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right text-red-500 dark:text-red-400">
                        {s ? formatCompactId(s.freq) : "-"}
                      </td>
                      <td className="px-3 py-2.5 text-right font-medium">
                        {s ? formatInt(s.avg) : "-"}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </DataTable>
        </div>
      </div>

      <ConfirmDialog
        open={confirmTruncate}
        title="Kosongkan (Truncate) Tabel Staging Broksum?"
        description="Seluruh baris di broker_summary_daily dan broker_summary_meta akan dihapus. Pastikan data sudah diekspor bila masih dibutuhkan."
        confirmLabel="Ya, Truncate Sekarang"
        onConfirm={handleTruncateStaging}
        onClose={() => setConfirmTruncate(false)}
      />
    </div>
  );
}
