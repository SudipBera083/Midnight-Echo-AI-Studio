import React, { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProviderConfiguration, SystemHealth } from '../types/studio';

export const SettingsPage: React.FC = () => {
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [providers, setProviders] = useState<ProviderConfiguration[]>([]);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const [h, p] = await Promise.all([studioApi.getHealth(), studioApi.getProviders()]);
      setHealth(h);
      setProviders(p);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Settings &amp; Diagnostics</h1>
          <p className="text-sm text-slate-400">
            Live connectivity, provider quotas, and zero-cost configuration
          </p>
        </div>
        <button
          onClick={() => void load()}
          className="inline-flex items-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-700 px-3.5 py-2 text-xs font-medium text-slate-200"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          Re-check Health
        </button>
      </div>

      {health && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-1">
            <p className="text-xs text-slate-400">Database</p>
            <p className="text-sm font-semibold text-white">{health.database.status}</p>
            <p className="text-xs text-slate-500">{health.database.engine}</p>
          </div>
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-1">
            <p className="text-xs text-slate-400">Redis Broker</p>
            <p className="text-sm font-semibold text-white">{health.redis.status}</p>
            <p className="text-xs text-slate-500">{health.redis.error || health.redis.url}</p>
          </div>
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-1">
            <p className="text-xs text-slate-400">Celery Workers</p>
            <p className="text-sm font-semibold text-white">{health.celery.status}</p>
            <p className="text-xs text-slate-500">
              {health.celery.workers.length ? health.celery.workers.join(', ') : 'No active workers detected'}
            </p>
          </div>
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-1">
            <p className="text-xs text-slate-400">Local Ollama (Qwen3)</p>
            <p className="text-sm font-semibold text-white">{health.ollama.status}</p>
            <p className="text-xs text-slate-500">
              {health.ollama.base_url} · Model: {health.ollama.configured_model}
            </p>
          </div>
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-1">
            <p className="text-xs text-slate-400">Google Gemini</p>
            <p className="text-sm font-semibold text-white">{health.gemini.status}</p>
            <p className="text-xs text-slate-500">Model: {health.gemini.configured_model}</p>
          </div>
        </div>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Provider Configurations</h2>
        <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-900/70 text-slate-400">
              <tr>
                <th className="px-4 py-3">Provider</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Model</th>
                <th className="px-4 py-3">Quota Used Today</th>
                <th className="px-4 py-3">Free Tier</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {providers.length > 0 ? (
                providers.map((p) => (
                  <tr key={p.id} className="text-slate-300">
                    <td className="px-4 py-2.5 font-medium">{p.name}</td>
                    <td className="px-4 py-2.5">{p.provider_type}</td>
                    <td className="px-4 py-2.5">{p.default_model || '—'}</td>
                    <td className="px-4 py-2.5">
                      {p.usage_today} / {p.daily_quota_limit || '∞'}
                    </td>
                    <td className="px-4 py-2.5">{p.is_free_tier ? 'Yes' : 'Paid'}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                    No provider configuration entries in database yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
