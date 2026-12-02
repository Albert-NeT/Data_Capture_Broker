import { useEffect, useState } from "react";
import { KeyRound, RefreshCw, Save } from "lucide-react";
import { apiFetch, formatDurationSeconds, formatWitaTime } from "../services/api";
import { TriStateThemeControl } from "../components/ThemeToggle";

interface AuthStatusResp {
  current: {
    configured: boolean;
    is_valid: boolean;
    account_label: string | null;
    token_preview: string | null;
    source: string | null;
    expires_at: string | null;
    remaining_seconds: number | null;
  };
}

interface RuntimeSettings {
  broksum: {
    default_historical_days: number;
    eod_cron_wita: string;
    retention_mode: string;
  };
  orderbook: {
    max_levels: number;
    poll_interval_sec: number;
    deduplicate_unchanged: boolean;
    scope: string;
  };
  running_trade?: {
    poll_interval_sec: number;
    scope: string;
    min_lot: number;
    retention_days: number;
    max_rps: number;
  };
  workers: {
    broksum_concurrency: number;
    orderbook_concurrency: number;
  };
  stockbit: {
    rate_limit: {
      max_requests_per_second: number;
    };
  };
}

export function SettingsPage() {
  const [auth, setAuth] = useState<AuthStatusResp | null>(null);
  const [jwtInput, setJwtInput] = useState("");
  const [accountLabel, setAccountLabel] = useState("Stockbit Session");

  const [histDays, setHistDays] = useState(30);
  const [eodCron, setEodCron] = useState("30 18 * * 1-5");
  const [retention, setRetention] = useState("permanent");
  const [obMaxLevels, setObMaxLevels] = useState(5);
  const [obInterval, setObInterval] = useState(2.0);
  const [obDedup, setObDedup] = useState(true);
  const [rtInterval, setRtInterval] = useState(1.0);
  const [rtScope, setRtScope] = useState("watchlist");
  const [rtMinLot, setRtMinLot] = useState(1);
  const [rtRetentionDays, setRtRetentionDays] = useState(7);
  const [broksumWorkers, setBroksumWorkers] = useState(10);
  const [obWorkers, setObWorkers] = useState(15);
  const [rateLimitRps, setRateLimitRps] = useState(8);

  const [toast, setToast] = useState<string | null>(null);

  const loadAll = async () => {
    try {
      const [authRes, cfgRes] = await Promise.all([
        apiFetch<AuthStatusResp>("/api/auth/status"),
        apiFetch<RuntimeSettings>("/api/settings"),
      ]);
      setAuth(authRes);
      setHistDays(cfgRes.broksum.default_historical_days);
      setEodCron(cfgRes.broksum.eod_cron_wita);
      setRetention(cfgRes.broksum.retention_mode);
      setObMaxLevels(cfgRes.orderbook.max_levels);
      setObInterval(cfgRes.orderbook.poll_interval_sec);
      setObDedup(cfgRes.orderbook.deduplicate_unchanged);
      if (cfgRes.running_trade) {
        setRtInterval(cfgRes.running_trade.poll_interval_sec);
        setRtScope(cfgRes.running_trade.scope);
        setRtMinLot(cfgRes.running_trade.min_lot);
        setRtRetentionDays(cfgRes.running_trade.retention_days);
      }
      setBroksumWorkers(cfgRes.workers.broksum_concurrency);
      setObWorkers(cfgRes.workers.orderbook_concurrency);
      setRateLimitRps(cfgRes.stockbit.rate_limit.max_requests_per_second);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSaveToken = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await apiFetch<{ message: string }>("/api/auth/token", {
        method: "POST",
        body: JSON.stringify({ token: jwtInput, account_label: accountLabel }),
      });
      setToast(res.message);
      setJwtInput("");
      await loadAll();
    } catch (err) {
      setToast(err instanceof Error ? err.message : "Token tidak valid");
    }
  };

  const handlePlaywrightRefresh = async () => {
    const res = await apiFetch<{ message: string }>("/api/auth/refresh", { method: "POST" });
    setToast(res.message);
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    await apiFetch("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        default_historical_days: histDays,
        eod_cron_wita: eodCron,
        retention_mode: retention,
        orderbook_max_levels: obMaxLevels,
        orderbook_poll_interval_sec: obInterval,
        orderbook_deduplicate: obDedup,
        running_trade_poll_interval_sec: rtInterval,
        running_trade_scope: rtScope,
        running_trade_min_lot: rtMinLot,
        running_trade_retention_days: rtRetentionDays,
        broksum_concurrency: broksumWorkers,
        orderbook_concurrency: obWorkers,
        max_requests_per_second: rateLimitRps,
      }),
    });
    setToast("Pengaturan disimpan.");
    await loadAll();
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white">Settings</h1>
        <TriStateThemeControl />
      </div>

      {toast && (
        <div className="rounded-xl border border-brand-200 bg-brand-50 px-4 py-2.5 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
          {toast}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <KeyRound className="h-5 w-5 text-brand-500" />
              <h2 className="text-base font-semibold text-gray-900 dark:text-white">
                Sesi Token Stockbit
              </h2>
            </div>
            <button
              type="button"
              onClick={handlePlaywrightRefresh}
              className="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-1.5 text-xs font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Auto Refresh</span>
            </button>
          </div>

          <div className="mt-4 space-y-1.5 rounded-xl bg-gray-50 p-4 text-xs dark:bg-gray-800/60">
            <div className="flex justify-between">
              <span className="text-gray-500">Status</span>
              <strong
                className={
                  auth?.current.is_valid
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-amber-600 dark:text-amber-400"
                }
              >
                {auth?.current.is_valid ? "Aktif" : "Tidak Aktif"}
              </strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Akun</span>
              <strong>{auth?.current.account_label ?? "-"}</strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Token</span>
              <code className="font-mono">{auth?.current.token_preview ?? "-"}</code>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Sisa Aktif</span>
              <strong>{formatDurationSeconds(auth?.current.remaining_seconds)}</strong>
            </div>
            <div className="flex justify-between">
              <span className="text-gray-500">Kedaluwarsa</span>
              <span>{formatWitaTime(auth?.current.expires_at)}</span>
            </div>
          </div>

          <form onSubmit={handleSaveToken} className="mt-5 space-y-3">
            <div>
              <label className="block text-xs text-gray-500">Label</label>
              <input
                type="text"
                value={accountLabel}
                onChange={(e) => setAccountLabel(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <div>
              <label className="block text-xs text-gray-500">Bearer Token</label>
              <textarea
                rows={3}
                required
                placeholder="eyJ..."
                value={jwtInput}
                onChange={(e) => setJwtInput(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white p-3 font-mono text-xs dark:border-gray-700 dark:bg-gray-800"
              />
            </div>
            <button
              type="submit"
              className="w-full rounded-xl bg-brand-500 py-2.5 text-sm font-medium text-white transition hover:bg-brand-600"
            >
              Simpan Token
            </button>
          </form>
        </div>

        <form
          onSubmit={handleSaveSettings}
          className="space-y-4 rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900"
        >
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">
            Parameter Sistem
          </h2>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs text-gray-500">Baris Orderbook (1–12)</label>
              <input
                type="number"
                min={1}
                max={12}
                value={obMaxLevels}
                onChange={(e) => setObMaxLevels(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm font-semibold dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Interval Orderbook (Detik)</label>
              <input
                type="number"
                step="0.5"
                min={0.5}
                max={60}
                value={obInterval}
                onChange={(e) => setObInterval(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Default Hari Historis</label>
              <input
                type="number"
                min={1}
                max={365}
                value={histDays}
                onChange={(e) => setHistDays(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Jadwal Cron EOD (WITA)</label>
              <input
                type="text"
                value={eodCron}
                onChange={(e) => setEodCron(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 font-mono text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Worker Broksum</label>
              <input
                type="number"
                min={1}
                max={50}
                value={broksumWorkers}
                onChange={(e) => setBroksumWorkers(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Worker Orderbook</label>
              <input
                type="number"
                min={1}
                max={50}
                value={obWorkers}
                onChange={(e) => setObWorkers(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Batas Request / Detik</label>
              <input
                type="number"
                min={1}
                max={50}
                value={rateLimitRps}
                onChange={(e) => setRateLimitRps(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Mode Penyimpanan</label>
              <select
                value={retention}
                onChange={(e) => setRetention(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="permanent">Permanen</option>
                <option value="staging_manual_truncate">Staging</option>
              </select>
            </div>

            <div>
              <label className="block text-xs text-gray-500">Interval Poll Running Trade (Detik)</label>
              <input
                type="number"
                step="0.5"
                min={0.5}
                max={30}
                value={rtInterval}
                onChange={(e) => setRtInterval(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Filter Min Lot RT</label>
              <input
                type="number"
                min={1}
                max={100000}
                value={rtMinLot}
                onChange={(e) => setRtMinLot(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Retensi Partisi RT (Hari)</label>
              <input
                type="number"
                min={1}
                max={90}
                value={rtRetentionDays}
                onChange={(e) => setRtRetentionDays(Number(e.target.value))}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-500">Scope RT</label>
              <select
                value={rtScope}
                onChange={(e) => setRtScope(e.target.value)}
                className="mt-1 w-full rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm dark:border-gray-700 dark:bg-gray-800"
              >
                <option value="watchlist">Watchlist LQ45</option>
                <option value="all_active">Global Semua Emiten</option>
              </select>
            </div>
          </div>

          <label className="flex items-center gap-2 pt-1 text-xs text-gray-600 dark:text-gray-400">
            <input
              type="checkbox"
              checked={obDedup}
              onChange={(e) => setObDedup(e.target.checked)}
              className="rounded"
            />
            <span>Lewati snapshot Orderbook yang tidak berubah</span>
          </label>

          <button
            type="submit"
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 py-2.5 text-sm font-medium text-white transition hover:bg-emerald-700"
          >
            <Save className="h-4 w-4" />
            <span>Simpan Pengaturan</span>
          </button>
        </form>
      </div>
    </div>
  );
}
