import React, { useCallback, useEffect, useState } from 'react';
import { HeartPulse, RefreshCw } from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  ProviderHealthEntry,
  ProviderHealthHistoryRecord,
  ProvidersHealthSummary,
} from '../types/studio';

const STATUS_STYLE: Record<string, string> = {
  HEALTHY: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  DEGRADED: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  UNAVAILABLE: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  NOT_CONFIGURED: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
  AUTHENTICATION_ERROR: 'bg-rose-600/20 text-rose-300 border-rose-500/40',
  QUOTA_EXHAUSTED: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
  UNKNOWN: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
};

export const ProviderHealthPage: React.FC = () => {
  const [summaryData, setSummaryData] = useState<ProvidersHealthSummary | null>(null);
  const [history, setHistory] = useState<ProviderHealthHistoryRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [error, setError] = useState('');

  const loadHealth = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [sum, hist] = await Promise.all([
        studioApi.getProvidersHealth(),
        studioApi.getProviderHealthHistory(),
      ]);
      setSummaryData(sum);
      setHistory(hist);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load provider health');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadHealth();
  }, [loadHealth]);

  const handleCheckAll = async () => {
    setCheckingId('ALL');
    setError('');
    try {
      const res = (await studioApi.checkProviderHealth()) as ProvidersHealthSummary;
      setSummaryData(res);
      const hist = await studioApi.getProviderHealthHistory();
      setHistory(hist);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Manual health check failed');
    } finally {
      setCheckingId(null);
    }
  };

  const handleCheckSingle = async (providerId: string) => {
    setCheckingId(providerId);
    setError('');
    try {
      const updated = (await studioApi.checkProviderHealth(providerId)) as ProviderHealthEntry;
      setSummaryData((prev) =>
        prev
          ? {
              ...prev,
              providers: prev.providers.map((p) => (p.provider_id === providerId ? updated : p)),
            }
          : prev
      );
      const hist = await studioApi.getProviderHealthHistory();
      setHistory(hist);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to check ${providerId}`);
    } finally {
      setCheckingId(null);
    }
  };

  const categories = ['ai', 'youtube', 'infrastructure'];
  const summary = summaryData?.summary;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2">
            <HeartPulse className="h-6 w-6 text-purple-400" />
            Provider Health Center
          </h1>
          <p className="text-sm text-slate-400">
            Real, verifiable connectivity, authentication, and infrastructure health monitoring
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            disabled={loading || checkingId !== null}
            onClick={() => void loadHealth()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3.5 py-2 text-xs font-medium text-slate-200"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            disabled={checkingId !== null}
            onClick={() => void handleCheckAll()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${checkingId === 'ALL' ? 'animate-spin' : ''}`} />
            Run All Checks
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {loading && !summaryData ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          Running provider health diagnostics...
        </div>
      ) : (
        <>
          {summaryData && summary && (
            <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Overall Health</p>
                <span
                  className={`mt-2 inline-block rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                    STATUS_STYLE[summaryData.overall_status] || STATUS_STYLE.UNKNOWN
                  }`}
                >
                  {summaryData.overall_status}
                </span>
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Total Providers</p>
                <p className="mt-1 text-2xl font-bold text-white">{summary.total}</p>
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Healthy</p>
                <p className="mt-1 text-2xl font-bold text-emerald-400">{summary.healthy}</p>
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Degraded</p>
                <p className="mt-1 text-2xl font-bold text-amber-400">{summary.degraded}</p>
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Unavailable / Auth</p>
                <p className="mt-1 text-2xl font-bold text-rose-400">
                  {summary.unavailable + summary.authentication_error}
                </p>
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
                <p className="text-xs text-slate-400">Unconfigured</p>
                <p className="mt-1 text-2xl font-bold text-slate-300">{summary.not_configured}</p>
              </div>
            </div>
          )}

          {categories.map((cat) => {
            const items = (summaryData?.providers ?? []).filter((p) => p.category === cat);
            if (items.length === 0) return null;
            return (
              <section key={cat} className="space-y-3">
                <h2 className="text-sm font-bold uppercase tracking-wider text-purple-300">
                  {cat} Providers
                </h2>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {items.map((p) => (
                    <div
                      key={p.provider_id}
                      className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2.5 text-xs"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-semibold text-white">{p.provider_name}</h3>
                          <p className="text-[11px] text-slate-500">
                            {p.provider_id} · Check: {p.check_type}
                          </p>
                        </div>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            STATUS_STYLE[p.status] || STATUS_STYLE.UNKNOWN
                          }`}
                        >
                          {p.status}
                        </span>
                      </div>

                      <div className="grid grid-cols-2 gap-1 text-[11px] text-slate-400">
                        <span>Configured: {p.is_configured ? 'Yes' : 'No'}</span>
                        <span>
                          Auth:{' '}
                          {p.is_authenticated === null
                            ? 'N/A'
                            : p.is_authenticated
                            ? 'Verified'
                            : 'Unverified'}
                        </span>
                        <span>Latency: {p.latency_ms !== null ? `${p.latency_ms} ms` : '—'}</span>
                        <span>
                          Last Check: {new Date(p.last_attempted_check).toLocaleTimeString()}
                        </span>
                      </div>

                      {p.error_message && (
                        <p className="rounded bg-slate-900/80 border border-slate-800 p-2 text-[11px] text-rose-300">
                          {p.error_message}
                        </p>
                      )}

                      {p.remediation && (
                        <p className="text-[11px] text-slate-400">
                          <strong className="text-slate-300">Action:</strong> {p.remediation}
                        </p>
                      )}

                      <div className="pt-1 flex justify-end">
                        <button
                          disabled={checkingId !== null}
                          onClick={() => void handleCheckSingle(p.provider_id)}
                          className="inline-flex items-center gap-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-2.5 py-1 text-[11px] text-slate-200"
                        >
                          <RefreshCw
                            className={`h-3 w-3 ${checkingId === p.provider_id ? 'animate-spin' : ''}`}
                          />
                          Re-check
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            );
          })}

          <section className="space-y-3">
            <h2 className="text-lg font-semibold text-white">Recent Health History</h2>
            <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-x-auto">
              {history.length > 0 ? (
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900/70 text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5">Provider</th>
                      <th className="px-4 py-2.5">Status</th>
                      <th className="px-4 py-2.5">Type</th>
                      <th className="px-4 py-2.5">Latency</th>
                      <th className="px-4 py-2.5">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {history.slice(0, 20).map((h) => (
                      <tr key={h.id} className="text-slate-300">
                        <td className="px-4 py-2 font-medium">{h.provider_name}</td>
                        <td className="px-4 py-2">{h.status}</td>
                        <td className="px-4 py-2">{h.check_type}</td>
                        <td className="px-4 py-2">{h.latency_ms !== null ? `${h.latency_ms} ms` : '—'}</td>
                        <td className="px-4 py-2 text-slate-400">
                          {new Date(h.created_at).toLocaleString()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="p-6 text-center text-xs text-slate-500">
                  No provider health history recorded yet.
                </div>
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
};
