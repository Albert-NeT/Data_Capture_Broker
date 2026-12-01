import { useEffect, useId, useState } from "react";
import { Download, Play, RefreshCw, Search, Trash2 } from "lucide-react";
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

interface CapturedTickerOverview {
  ticker: string;
  company_name: string;
  sector: string;
  is_lq45: boolean;
  latest_date: string | null;
  bandar_action: string;
  bandar_score: number;
  top3_net_val: number;
  total_buy_val: number;
}

function brokerCodeColor(category: string): string {
  if (category === "Foreign") return "text-red-500 dark:text-red-400";
  if (category === "Gov") return "text-emerald-600 dark:text-emerald-400";
  return "text-purple-600 dark:text-purple-400";
}

function bandarBadgeClass(action: string): string {
  if (action === "Big Acc" || action === "Acc") {
    return "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300";
  }
  if (action === "Big Dist" || action === "Dist") {
    return "bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-300";
  }
  if (action === "Belum Ditarik") {
    return "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400";
  }
  return "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300";
}

export function BroksumPage() {
  const datalistId = useId();

  const [histDays, setHistDays] = useState(5);
  const [histTickerFilter, setHistTickerFilter] = useState("");
  const [allowSim, setAllowSim] = useState(false);
  const [jobToast, setJobToast] = useState<string | null>(null);

  const [directoryQuery, setDirectoryQuery] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [directoryRows, setDirectoryRows] = useState<CapturedTickerOverview[]>([]);
  const [directoryLoading, setDirectoryLoading] = useState(false);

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

  const fetchDirectory = async () => {
    setDirectoryLoading(true);
    try {
      const params = new URLSearchParams({
        q: directoryQuery,
        action_filter: actionFilter,
        investor_type: investorType,
        limit: "150",
      });
      const rows = await apiFetch<CapturedTickerOverview[]>(
        `/api/broksum/captured-overview?${params.toString()}`
      );
      setDirectoryRows(rows);
    } catch {
      // ignore
    } finally {
      setDirectoryLoading(false);
    }
  };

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
    fetchDirectory();
  }, [directoryQuery, actionFilter, investorType]);

  useEffect(() => {
    fetchSummary();
  }, [ticker, dateFrom, dateTo, investorType, marketType, mode]);

  const selectStockFromList = (code: string) => {
    setTicker(code);
    setTickerInput(code);
  };

  const quickFetchSingleTicker = async (code: string, days = 5) => {
    selectStockFromList(code);
    await apiFetch<{ message: string }>("/api/jobs/broksum/historical", {
      method: "POST",
      body: JSON.stringify({
        days,
        tickers: [code],
        market_type: marketType,
        investor_type: investorType,
        use_simulation_if_no_jwt: allowSim,
      }),
    });
    setJobToast(`Menarik Broksum ${code} (${days} hari)...`);
    window.setTimeout(() => {
      fetchDirectory();
      fetchSummary();
    }, 2500);
  };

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
    await apiFetch<{ message: string }>("/api/jobs/broksum/historical", {
      method: "POST",
      body: JSON.stringify({
        days: histDays,
        tickers: tickers.length > 0 ? tickers : null,
        market_type: "RG",
        investor_type: "ALL",
        use_simulation_if_no_jwt: allowSim,
      }),
    });
    setJobToast(`Job historis (${histDays} hari) berjalan.`);
    window.setTimeout(() => {
      fetchDirectory();
      fetchSummary();
    }, 3000);
  };

  const triggerEodJob = async () => {
    await apiFetch<{ message: string }>("/api/jobs/broksum/eod", {
      method: "POST",
      body: JSON.stringify({
        skip_readiness_probe: true,
        use_simulation_if_no_jwt: allowSim,
      }),
    });
    setJobToast("Job EOD seluruh emiten berjalan.");
    window.setTimeout(() => {
      fetchDirectory();
      fetchSummary();
    }, 3000);
  };

  const handleTruncateStaging = async () => {
    await apiFetch<{ message: string }>("/api/broksum/truncate", { method: "POST" });
    setJobToast("Data Broker Summary dikosongkan.");
    await fetchDirectory();
    await fetchSummary();
  };

  const maxRows = Math.max(summary?.buyers.length ?? 0, summary?.sellers.length ?? 0);
  const markerPct = Math.max(2, Math.min(98, ((summary?.bandar_score ?? 0) + 100) / 2));
  const selectedCompany = directoryRows.find((d) => d.ticker === ticker)?.company_name;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Broker Summary</h1>

      {jobToast && (
        <div className="flex items-center justify-between rounded-xl border border-brand-200 bg-brand-50 px-4 py-2.5 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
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

      {/* Jobs Control */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-gray-900 dark:text-white">Job Historis</h2>
            <label className="flex items-center gap-1.5 text-xs text-gray-500">
              <input
                type="checkbox"
                checked={allowSim}
                onChange={(e) => setAllowSim(e.target.checked)}
                className="rounded"
              />
              <span>Mode Demo</span>
            </label>
          </div>
          <div className="mt-3 flex flex-wrap items-end gap-2.5">
            <div className="w-24">
              <label className="block text-xs text-gray-500">Hari</label>
              <input
                type="number"
                min={1}
                max={365}
                value={histDays}
                onChange={(e) => setHistDays(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <div className="min-w-44 flex-1">
              <label className="block text-xs text-gray-500">Emiten (kosong = semua)</label>
              <input
                type="text"
                placeholder="Semua emiten"
                value={histTickerFilter}
                onChange={(e) => setHistTickerFilter(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <button
              type="button"
              onClick={triggerHistoricalJob}
              className="inline-flex items-center gap-1.5 rounded-xl bg-brand-500 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-600"
            >
              <Play className="h-4 w-4" />
              <span>Mulai</span>
            </button>
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-gray-900 dark:text-white">
              Job Harian (EOD)
            </h2>
            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400">
              18:30 WITA
            </span>
          </div>
          <div className="mt-3 flex items-center justify-between gap-3">
            <span className="text-xs text-gray-500 dark:text-gray-400">
              Tarik data penutupan seluruh emiten aktif
            </span>
            <button
              type="button"
              onClick={triggerEodJob}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-emerald-700"
            >
              <Play className="h-4 w-4" />
              <span>Jalankan EOD</span>
            </button>
          </div>
        </div>
      </div>

      {/* Stock Directory & Signal Screener */}
      <div className="rounded-2xl border border-gray-200 bg-white p-5 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">Daftar Emiten</h2>
          <button
            type="button"
            onClick={fetchDirectory}
            className="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${directoryLoading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <div className="relative min-w-60 flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-gray-400" />
            <input
              type="search"
              placeholder="Cari kode, nama emiten, atau sektor..."
              value={directoryQuery}
              onChange={(e) => setDirectoryQuery(e.target.value)}
              className="w-full rounded-xl border border-gray-300 bg-white py-2 pr-3 pl-9 text-sm dark:border-gray-700 dark:bg-gray-800"
            />
          </div>

          <div className="flex flex-wrap gap-1.5">
            {[
              { label: "Semua", val: "" },
              { label: "Big Acc", val: "Big Acc" },
              { label: "Acc", val: "Acc" },
              { label: "Neutral", val: "Neutral" },
              { label: "Dist", val: "Dist" },
              { label: "Big Dist", val: "Big Dist" },
            ].map((tab) => (
              <button
                key={tab.label}
                type="button"
                onClick={() => setActionFilter(tab.val)}
                className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition ${
                  actionFilter === tab.val
                    ? "bg-brand-500 text-white"
                    : "border border-gray-200 bg-gray-50 text-gray-600 hover:bg-gray-100 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3">
          <DataTable caption="Daftar emiten BEI" maxHeightClass="!max-h-60">
            <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
              <tr>
                <th className="px-3 py-2.5">Kode</th>
                <th className="px-3 py-2.5">Emiten</th>
                <th className="px-3 py-2.5">Sektor</th>
                <th className="px-3 py-2.5">Sinyal</th>
                <th className="px-3 py-2.5 text-right">Top 3 Net</th>
                <th className="px-3 py-2.5">Tanggal</th>
                <th className="px-3 py-2.5 text-right">Aksi</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
              {directoryRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-xs text-gray-400">
                    Emiten tidak ditemukan
                  </td>
                </tr>
              ) : (
                directoryRows.map((item) => {
                  const isSelected = item.ticker === ticker;
                  return (
                    <tr
                      key={item.ticker}
                      onClick={() => selectStockFromList(item.ticker)}
                      className={`cursor-pointer transition ${
                        isSelected
                          ? "bg-brand-50/80 dark:bg-brand-500/15"
                          : "hover:bg-gray-50 dark:hover:bg-gray-800/50"
                      }`}
                    >
                      <td className="px-3 py-2 font-bold text-brand-600 dark:text-brand-400">
                        {item.ticker}
                      </td>
                      <td className="px-3 py-2 text-xs font-medium text-gray-800 dark:text-gray-200">
                        {item.company_name}
                      </td>
                      <td className="px-3 py-2 text-xs text-gray-500 dark:text-gray-400">
                        {item.sector}
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${bandarBadgeClass(
                            item.bandar_action
                          )}`}
                        >
                          {item.bandar_action}
                        </span>
                      </td>
                      <td
                        className={`px-3 py-2 text-right text-xs font-semibold ${
                          item.top3_net_val > 0
                            ? "text-emerald-600 dark:text-emerald-400"
                            : item.top3_net_val < 0
                              ? "text-red-500 dark:text-red-400"
                              : "text-gray-400"
                        }`}
                      >
                        {item.latest_date ? formatCompactId(item.top3_net_val) : "-"}
                      </td>
                      <td className="px-3 py-2 text-xs text-gray-500">
                        {item.latest_date ?? "-"}
                      </td>
                      <td
                        className="px-3 py-2 text-right"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          onClick={() => quickFetchSingleTicker(item.ticker, 5)}
                          className="rounded-lg border border-brand-200 bg-brand-50 px-2.5 py-1 text-[11px] font-semibold text-brand-600 hover:bg-brand-100 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-300"
                        >
                          Tarik
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </DataTable>
        </div>
      </div>

      {/* Broker Summary Detail */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <datalist id={datalistId}>
          {directoryRows.map((d) => (
            <option key={d.ticker} value={d.ticker}>
              {d.company_name}
            </option>
          ))}
        </datalist>

        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-gray-100 pb-4 dark:border-gray-800">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-xs text-gray-500">Saham</label>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (tickerInput.trim()) setTicker(tickerInput.trim().toUpperCase());
                }}
                className="mt-1 flex"
              >
                <input
                  type="text"
                  list={datalistId}
                  value={tickerInput}
                  onChange={(e) => setTickerInput(e.target.value.toUpperCase())}
                  className="w-28 rounded-l-xl border border-gray-300 bg-white px-3 py-2 text-sm font-bold uppercase dark:border-gray-700 dark:bg-gray-800"
                />
                <button
                  type="submit"
                  aria-label="Cari"
                  className="rounded-r-xl bg-brand-500 px-3 text-white hover:bg-brand-600"
                >
                  <Search className="h-4 w-4" />
                </button>
              </form>
            </div>

            <div>
              <label className="block text-xs text-gray-500">Investor</label>
              <select
                value={investorType}
                onChange={(e) => setInvestorType(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="ALL">All Investor</option>
                <option value="FOREIGN">Foreign</option>
                <option value="DOMESTIC">Domestic</option>
              </select>
            </div>

            <div>
              <label className="block text-xs text-gray-500">Pasar</label>
              <select
                value={marketType}
                onChange={(e) => setMarketType(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="RG">Regular</option>
                <option value="TN">Tunai</option>
                <option value="NG">Nego</option>
              </select>
            </div>

            <div>
              <label className="block text-xs text-gray-500">Dari</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="mt-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Sampai</label>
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

          <div className="flex flex-wrap items-center gap-2">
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
              <span>CSV</span>
            </a>

            <button
              type="button"
              onClick={() => setConfirmTruncate(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 px-3 py-2 text-xs font-medium text-red-600 hover:bg-red-50 dark:border-red-500/30 dark:text-red-400 dark:hover:bg-red-500/10"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Reset</span>
            </button>
          </div>
        </div>

        <div className="mt-4 rounded-xl bg-gray-50 p-4 dark:bg-gray-800/50">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold">
            <span className="text-gray-600 dark:text-gray-300">
              <strong className="text-gray-900 dark:text-white">
                {summary?.ticker} {selectedCompany ? `— ${selectedCompany}` : ""}
              </strong>{" "}
              ({summary?.days_covered ?? 0} hari)
            </span>
            <span
              className={`rounded-full px-3 py-0.5 font-bold ${bandarBadgeClass(
                summary?.bandar_action ?? "Neutral"
              )}`}
            >
              {summary?.bandar_action ?? "Neutral"}
            </span>
          </div>
          <div className="relative mt-3 h-2.5 w-full rounded-full bg-gradient-to-r from-red-500 via-gray-300 to-emerald-500 dark:via-gray-600">
            <div
              style={{ left: `${markerPct}%` }}
              className="absolute -top-1.5 h-5 w-2 -translate-x-1/2 rounded-full bg-purple-600 ring-2 ring-white dark:ring-gray-900"
            />
          </div>
          <div className="mt-2 flex justify-between text-[11px] font-medium text-gray-500 dark:text-gray-400">
            <span>Big Dist</span>
            <span>Neutral</span>
            <span>Big Acc</span>
          </div>
        </div>

        <div className="mt-4">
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
                    Memuat data...
                  </td>
                </tr>
              ) : maxRows === 0 ? (
                <tr>
                  <td colSpan={10} className="py-10 text-center text-gray-500">
                    <div className="text-xs">Belum ada data untuk {ticker}</div>
                    <button
                      type="button"
                      onClick={() => quickFetchSingleTicker(ticker, 5)}
                      className="mt-3 inline-flex items-center gap-1.5 rounded-xl bg-brand-500 px-4 py-2 text-xs font-semibold text-white hover:bg-brand-600"
                    >
                      <Play className="h-3.5 w-3.5" />
                      <span>Tarik Data {ticker}</span>
                    </button>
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
        title="Reset Data Broker Summary?"
        description="Seluruh data Broker Summary yang tersimpan di database akan dikosongkan."
        confirmLabel="Reset Data"
        onConfirm={handleTruncateStaging}
        onClose={() => setConfirmTruncate(false)}
      />
    </div>
  );
}
