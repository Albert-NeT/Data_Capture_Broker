import { useEffect, useState } from "react";
import { Moon, Sun, Monitor } from "lucide-react";

export type ColorSchemePref = "light dark" | "light" | "dark";

function getStoredScheme(): ColorSchemePref {
  try {
    const v = localStorage.getItem("color-scheme");
    if (v === "light" || v === "dark") return v;
  } catch {
    // ignore blocked storage
  }
  return "light dark";
}

function getSystemDark(): boolean {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function applyMetaScheme(scheme: ColorSchemePref): void {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute("content", scheme);
  }
}

export function useColorScheme() {
  const [scheme, setSchemeState] = useState<ColorSchemePref>(() => getStoredScheme());
  const [osDark, setOsDark] = useState<boolean>(() => getSystemDark());

  useEffect(() => {
    const mql = window.matchMedia("(prefers-color-scheme: dark)");
    const onMqlChange = (e: MediaQueryListEvent) => setOsDark(e.matches);
    const onStorage = (e: StorageEvent) => {
      if (e.key === "color-scheme") {
        const next: ColorSchemePref =
          e.newValue === "light" || e.newValue === "dark" ? e.newValue : "light dark";
        setSchemeState(next);
        applyMetaScheme(next);
      }
    };
    mql.addEventListener("change", onMqlChange);
    window.addEventListener("storage", onStorage);
    return () => {
      mql.removeEventListener("change", onMqlChange);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const resolvedDark = scheme === "dark" || (scheme === "light dark" && osDark);

  const setExplicitScheme = (next: ColorSchemePref) => {
    try {
      if (next === "light dark") {
        localStorage.removeItem("color-scheme");
      } else {
        localStorage.setItem("color-scheme", next);
      }
    } catch {
      // ignore storage error
    }
    setSchemeState(next);
    applyMetaScheme(next);
  };

  /** Two-state header toggle per modern-web-guidance: revert to system when target matches OS */
  const toggleOpposite = () => {
    const target: "light" | "dark" = resolvedDark ? "light" : "dark";
    const systemCurrent: "light" | "dark" = getSystemDark() ? "dark" : "light";
    if (target === systemCurrent) {
      setExplicitScheme("light dark");
    } else {
      setExplicitScheme(target);
    }
  };

  return { scheme, resolvedDark, osDark, setExplicitScheme, toggleOpposite };
}

export function HeaderThemeToggle() {
  const { resolvedDark, toggleOpposite } = useColorScheme();
  return (
    <button
      type="button"
      onClick={toggleOpposite}
      aria-label={resolvedDark ? "Beralih ke tema terang" : "Beralih ke tema gelap"}
      title={resolvedDark ? "Beralih ke tema terang" : "Beralih ke tema gelap"}
      className="flex h-10 w-10 items-center justify-center rounded-full border border-gray-200 bg-white text-gray-600 transition hover:bg-gray-100 dark:border-gray-800 dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-gray-800"
    >
      {resolvedDark ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
    </button>
  );
}

export function TriStateThemeControl() {
  const { scheme, osDark, setExplicitScheme } = useColorScheme();
  const options: { value: ColorSchemePref; label: string; icon: typeof Sun }[] = [
    { value: "light dark", label: `System (${osDark ? "Dark" : "Light"})`, icon: Monitor },
    { value: "light", label: "Light", icon: Sun },
    { value: "dark", label: "Dark", icon: Moon },
  ];
  return (
    <div className="inline-flex rounded-xl border border-gray-200 bg-gray-100 p-1 dark:border-gray-800 dark:bg-gray-900">
      {options.map((opt) => {
        const Icon = opt.icon;
        const active = scheme === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            onClick={() => setExplicitScheme(opt.value)}
            className={`flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition ${
              active
                ? "bg-white text-brand-600 shadow-theme-xs dark:bg-gray-800 dark:text-brand-400"
                : "text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-200"
            }`}
          >
            <Icon className="h-4 w-4" />
            <span>{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}
