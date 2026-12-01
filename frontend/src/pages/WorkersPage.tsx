import { useEffect, useState } from "react";
import { Ban, RotateCcw } from "lucide-react";
import { apiFetch, formatInt, formatWitaTime } from "../services/api";
import { DataTable } from "../components/DataTable";

interface JobRunItem {
  id: string;
  job_type: string;
  status: string;
  triggered_by: string;
  parameters: Record<string, unknown>;
  total_tasks: number;
  success_tasks: number;
  empty_tasks: number;
  failed_tasks: number;
  notes: string | null;
  started_at: string;
  finished_at: string | null;
}

interface TaskLogItem {
  id: number;
  ticker: string;
  target_date: string | null;
  status: string;
  attempt_count: number;
  rows_saved: number;
  duration_ms: number;
  error_message: string | null;
  updated_at: string;
}

export function WorkersPage() {
  const [jobs, setJobs] = useState<JobRunItem[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [taskLogs, setTaskLogs] = useState<TaskLogItem[]>([]);
  const [statusFilter, setStatusFilter] = useState("");
  const [toast, setToast] = useState<string | null>(null);

  const loadJobs = async () => {
    try {
      const list = await apiFetch<JobRunItem[]>("/api/jobs?limit=30");
      setJobs(list);
      if (!selectedJobId && list.length > 0) {
        setSelectedJobId(list[0].id);
      }
    } catch {
      // ignore
    }
  };

  const loadTasks = async (jobId: string, st: string) => {
    try {
      const q = st ? `?status=${st}&limit=250` : "?limit=250";
      const rows = await apiFetch<TaskLogItem[]>(`/api/jobs/${jobId}/tasks${q}`);
      setTaskLogs(rows);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadJobs();
    const id = window.setInterval(loadJobs, 5000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!selectedJobId) return;
    loadTasks(selectedJobId, statusFilter);
    const id = window.setInterval(() => loadTasks(selectedJobId, statusFilter), 5000);
    return () => window.clearInterval(id);
  }, [selectedJobId, statusFilter]);

  const handleResume = async (jobId: string) => {
    const res = await apiFetch<{ message: string }>(`/api/jobs/${jobId}/resume`, {
      method: "POST",
    });
    setToast(res.message);
    await loadJobs();
  };

  const handleCancel = async (jobId: string) => {
    const res = await apiFetch<{ message: string }>(`/api/jobs/${jobId}/cancel`, {
      method: "POST",
    });
    setToast(res.message);
    await loadJobs();
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
          Workers, Queue & Riwayat Job
        </h1>
        <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
          Inspeksi eksekusi paralel per ticker serta fitur <strong>Resume Failed Tickers</strong> apabila terjadi gangguan jaringan atau sesi.
        </p>
      </div>

      {toast && (
        <div className="rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-800 dark:border-brand-500/30 dark:bg-brand-500/15 dark:text-brand-200">
          {toast}
        </div>
      )}

      {/* Job Runs Table */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <h2 className="text-base font-semibold text-gray-900 dark:text-white">
          Daftar Eksekusi Job (`public.job_runs`)
        </h2>
        <div className="mt-4">
          <DataTable caption="Riwayat eksekusi Job">
            <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
              <tr>
                <th className="px-3 py-3">Tipe Job</th>
                <th className="px-3 py-3">Status</th>
                <th className="px-3 py-3">Trigger</th>
                <th className="px-3 py-3 text-right">Total</th>
                <th className="px-3 py-3 text-right">Sukses / 0-Trade / Gagal</th>
                <th className="px-3 py-3">Waktu Mulai</th>
                <th className="px-3 py-3 text-right">Kontrol</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-gray-400">
                    Belum ada riwayat job.
                  </td>
                </tr>
              ) : (
                jobs.map((j) => (
                  <tr
                    key={j.id}
                    onClick={() => setSelectedJobId(j.id)}
                    className={`cursor-pointer transition ${
                      selectedJobId === j.id
                        ? "bg-brand-50/60 dark:bg-brand-500/10"
                        : "hover:bg-gray-50 dark:hover:bg-gray-800/50"
                    }`}
                  >
                    <td className="px-3 py-2.5 font-semibold">{j.job_type}</td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                          j.status === "COMPLETED"
                            ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-400"
                            : j.status === "RUNNING"
                              ? "bg-brand-50 text-brand-600 dark:bg-brand-500/15 dark:text-brand-400"
                              : "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-400"
                        }`}
                      >
                        {j.status}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-xs text-gray-500">{j.triggered_by}</td>
                    <td className="px-3 py-2.5 text-right font-medium">{formatInt(j.total_tasks)}</td>
                    <td className="px-3 py-2.5 text-right text-xs font-semibold">
                      <span className="text-emerald-600">{formatInt(j.success_tasks)}</span> /{" "}
                      <span className="text-gray-500">{formatInt(j.empty_tasks)}</span> /{" "}
                      <span className="text-red-500">{formatInt(j.failed_tasks)}</span>
                    </td>
                    <td className="px-3 py-2.5 text-xs text-gray-500">
                      {formatWitaTime(j.started_at)}
                    </td>
                    <td
                      className="px-3 py-2.5 text-right"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex gap-1.5">
                        {j.failed_tasks > 0 && j.status !== "RUNNING" && (
                          <button
                            type="button"
                            onClick={() => handleResume(j.id)}
                            title="Resume Failed Tickers"
                            className="inline-flex items-center gap-1 rounded-lg bg-brand-500 px-2.5 py-1 text-xs font-medium text-white hover:bg-brand-600"
                          >
                            <RotateCcw className="h-3 w-3" />
                            <span>Resume</span>
                          </button>
                        )}
                        {j.status === "RUNNING" && (
                          <button
                            type="button"
                            onClick={() => handleCancel(j.id)}
                            title="Cancel Job"
                            className="inline-flex items-center gap-1 rounded-lg bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-700"
                          >
                            <Ban className="h-3 w-3" />
                            <span>Stop</span>
                          </button>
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

      {/* Detailed Task Logs per Ticker */}
      <div className="rounded-2xl border border-gray-200 bg-white p-6 shadow-theme-xs dark:border-gray-800 dark:bg-gray-900">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">
            Rincian Log Eksekusi Ticker (`public.job_task_logs`)
          </h2>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-xl border border-gray-300 bg-white px-3 py-1.5 text-xs dark:border-gray-700 dark:bg-gray-800"
          >
            <option value="">Semua Status</option>
            <option value="SUCCESS">SUCCESS</option>
            <option value="EMPTY_NO_TRADE">EMPTY_NO_TRADE</option>
            <option value="FAILED">FAILED</option>
          </select>
        </div>

        <div className="mt-4">
          <DataTable caption="Log eksekusi per ticker">
            <thead className="bg-gray-100 text-xs font-semibold text-gray-600 uppercase dark:bg-gray-800 dark:text-gray-300">
              <tr>
                <th className="px-3 py-2.5">Ticker</th>
                <th className="px-3 py-2.5">Tanggal Target</th>
                <th className="px-3 py-2.5">Status</th>
                <th className="px-3 py-2.5 text-right">Baris</th>
                <th className="px-3 py-2.5 text-right">Durasi</th>
                <th className="px-3 py-2.5">Pesan / Error</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 bg-white dark:divide-gray-800 dark:bg-gray-900">
              {taskLogs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-xs text-gray-400">
                    Pilih salah satu baris Job di atas untuk melihat rincian per ticker.
                  </td>
                </tr>
              ) : (
                taskLogs.map((log) => (
                  <tr key={log.id}>
                    <td className="px-3 py-2 font-bold">{log.ticker}</td>
                    <td className="px-3 py-2 text-xs">{log.target_date ?? "-"}</td>
                    <td className="px-3 py-2 text-xs font-semibold">{log.status}</td>
                    <td className="px-3 py-2 text-right text-xs">{log.rows_saved}</td>
                    <td className="px-3 py-2 text-right text-xs text-gray-500">
                      {log.duration_ms} ms
                    </td>
                    <td className="max-w-xs truncate px-3 py-2 text-xs text-red-500">
                      {log.error_message ?? "-"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </DataTable>
        </div>
      </div>
    </div>
  );
}
