export async function apiFetch<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers ?? {}),
    },
    ...options,
  });
  if (!res.ok) {
    let errText = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      errText = data.detail || data.message || errText;
    } catch {
      // ignore json parse failure
    }
    throw new Error(errText);
  }
  return res.json() as Promise<T>;
}

/** Format large Rupiah/Lot figures in Stockbit Indonesian compact style (e.g. 7,3B / 511,5M / 347,3K) */
export function formatCompactId(value: number | null | undefined, decimals = 1): string {
  const num = Number(value ?? 0);
  const abs = Math.abs(num);
  const sign = num < 0 ? "-" : "";
  const fmt = (n: number) => n.toFixed(decimals).replace(/\.0$/, "").replace(".", ",");
  if (abs >= 1_000_000_000_000) return `${sign}${fmt(abs / 1_000_000_000_000)}T`;
  if (abs >= 1_000_000_000) return `${sign}${fmt(abs / 1_000_000_000)}B`;
  if (abs >= 1_000_000) return `${sign}${fmt(abs / 1_000_000)}M`;
  if (abs >= 1_000) return `${sign}${fmt(abs / 1_000)}K`;
  return `${sign}${Math.round(abs).toLocaleString("id-ID")}`;
}

export function formatInt(value: number | null | undefined): string {
  return Math.round(Number(value ?? 0)).toLocaleString("id-ID");
}

export function formatDurationSeconds(seconds: number | null | undefined): string {
  if (seconds == null) return "N/A";
  if (seconds <= 0) return "Expired";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (h > 0) return `${h}j ${m}m`;
  return `${m}m`;
}

export function formatWitaTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  try {
    return new Intl.DateTimeFormat("id-ID", {
      timeZone: "Asia/Makassar",
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}
