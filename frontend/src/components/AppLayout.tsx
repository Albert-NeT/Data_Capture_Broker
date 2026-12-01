import { ReactNode, useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import {
  Activity,
  BarChart3,
  BookOpen,
  Cpu,
  KeyRound,
  LayoutDashboard,
  Menu,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { HeaderThemeToggle } from "./ThemeToggle";
import { apiFetch, formatDurationSeconds } from "../services/api";

export interface LiveEvent {
  timestamp: string;
  type: string;
  level: string;
  message: string;
  payload?: Record<string, unknown>;
}

interface AppLayoutProps {
  children: ReactNode;
  wsConnected: boolean;
}

const NAV_ITEMS = [
  { to: "/", label: "Overview Monitor", icon: LayoutDashboard },
  { to: "/broksum", label: "Broker Summary", icon: BarChart3 },
  { to: "/orderbook", label: "Orderbook Capture", icon: BookOpen },
  { to: "/workers", label: "Workers & Job Logs", icon: Cpu },
  { to: "/settings", label: "Auth JWT & Settings", icon: KeyRound },
];

export function AppLayout({ children, wsConnected }: AppLayoutProps) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [witaClock, setWitaClock] = useState("");
  const [jwtValid, setJwtValid] = useState<boolean | null>(null);
  const [jwtRem, setJwtRem] = useState<number | null>(null);

  useEffect(() => {
    const tick = () => {
      setWitaClock(
        new Intl.DateTimeFormat("id-ID", {
          timeZone: "Asia/Makassar",
          weekday: "short",
          day: "2-digit",
          month: "short",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }).format(new Date()) + " WITA"
      );
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    const loadJwt = async () => {
      try {
        const res = await apiFetch<{ current: { is_valid: boolean; remaining_seconds: number } }>(
          "/api/auth/status"
        );
        setJwtValid(res.current.is_valid);
        setJwtRem(res.current.remaining_seconds);
      } catch {
        setJwtValid(false);
      }
    };
    loadJwt();
    const id = window.setInterval(loadJwt, 20000);
    return () => window.clearInterval(id);
  }, []);

  return (
    <div className="flex min-h-screen bg-gray-50 dark:bg-gray-950">
      {/* Mobile Sidebar Overlay */}
      {sidebarOpen && (
        <div
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-gray-900/50 lg:hidden"
        />
      )}

      {/* Left Sidebar (TailAdmin Style) */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-72 flex-col border-r border-gray-200 bg-white transition-transform duration-200 dark:border-gray-800 dark:bg-gray-900 lg:static lg:translate-x-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex h-18 items-center justify-between border-b border-gray-100 px-6 py-4 dark:border-gray-800">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-500 text-white shadow-theme-xs">
              <Activity className="h-5 w-5" />
            </div>
            <div>
              <div className="text-base font-bold tracking-tight text-gray-900 dark:text-white">
                IDXCapture
              </div>
              <div className="text-xs text-gray-500 dark:text-gray-400">
                Stockbit Broksum & OB
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            aria-label="Tutup navigasi"
            className="rounded-lg p-1.5 text-gray-500 hover:bg-gray-100 lg:hidden dark:hover:bg-gray-800"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="px-4 pt-5 pb-2 text-xs font-semibold tracking-wider text-gray-400 uppercase">
          Menu Utama
        </div>
        <nav className="flex-1 space-y-1.5 px-4">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                onClick={() => setSidebarOpen(false)}
                className={({ isActive }) =>
                  `flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-brand-50 text-brand-600 dark:bg-brand-500/15 dark:text-brand-400"
                      : "text-gray-700 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/5"
                  }`
                }
              >
                <Icon className="h-5 w-5 shrink-0" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className="m-4 rounded-2xl border border-gray-200 bg-gray-50 p-4 dark:border-gray-800 dark:bg-gray-800/50">
          <div className="text-xs font-semibold text-gray-800 dark:text-gray-200">
            Jadwal Otomatis Profesor
          </div>
          <p className="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
            • Broksum EOD: <strong className="text-gray-700 dark:text-gray-200">18:30 WITA</strong>
            <br />• Orderbook Depth: <strong className="text-gray-700 dark:text-gray-200">4–6 Baris</strong>
            <br />• Engine: <strong className="text-gray-700 dark:text-gray-200">PostgreSQL 16 + Redis</strong>
          </p>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Header */}
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-gray-200 bg-white/95 px-4 backdrop-blur sm:px-6 dark:border-gray-800 dark:bg-gray-900/95">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Buka menu navigasi"
              className="rounded-xl border border-gray-200 p-2 text-gray-600 lg:hidden dark:border-gray-800 dark:text-gray-300"
            >
              <Menu className="h-5 w-5" />
            </button>
            <span className="hidden rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-700 sm:inline-block dark:bg-gray-800 dark:text-gray-300">
              {witaClock}
            </span>
          </div>

          <div className="flex items-center gap-2.5 sm:gap-3">
            {/* JWT Pill */}
            <NavLink
              to="/settings"
              className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition ${
                jwtValid
                  ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                  : "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-400"
              }`}
            >
              {jwtValid ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>JWT Aktif ({formatDurationSeconds(jwtRem)})</span>
                </>
              ) : (
                <>
                  <ShieldAlert className="h-3.5 w-3.5" />
                  <span>JWT Belum Diset</span>
                </>
              )}
            </NavLink>

            {/* Live WS Pill */}
            <div
              className={`hidden items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium md:flex ${
                wsConnected
                  ? "bg-brand-50 text-brand-600 dark:bg-brand-500/15 dark:text-brand-400"
                  : "bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400"
              }`}
            >
              {wsConnected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              <span>{wsConnected ? "Live Stream" : "Reconnecting"}</span>
            </div>

            <HeaderThemeToggle />
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">{children}</main>
      </div>
    </div>
  );
}
