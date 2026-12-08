import React, { useCallback, useEffect, useState } from 'react';
import { Plus, RefreshCw } from 'lucide-react';
import { studioApi } from '../api/client';
import { PipelineCard } from '../components/PipelineCard';
import type { OverviewResponse, SystemHealth } from '../types/studio';

export const OverviewPage: React.FC = () => {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [health, setHealth] = useState<SystemHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState<number | null>(null);

  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState('');
  const [language, setLanguage] = useState('English');
  const [genre, setGenre] = useState('Ambient Lo-Fi');
  const [brief, setBrief] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [ov, hl] = await Promise.all([studioApi.getOverview(), studioApi.getHealth()]);
      setOverview(ov);
      setHealth(hl);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load dashboard data');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    try {
      await studioApi.createProject({
        title: title.trim(),
        language,
        target_genre: genre,
        creative_brief: brief,
      });
      setTitle('');
      setBrief('');
      setShowCreate(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create project');
    }
  };

  const handleAction = async (
    id: number,
    action: 'pause' | 'resume' | 'retry' | 'cancel' | 'approve'
  ) => {
    setBusyId(id);
    setError('');
    try {
      await studioApi.projectAction(id, action);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusyId(null);
    }
  };

  const metrics = overview?.metrics;
  const statCards = [
    { label: 'Total Projects', value: metrics?.total_projects ?? 0, accent: 'text-white' },
    { label: 'Active Generations', value: metrics?.active_generations ?? 0, accent: 'text-purple-400' },
    { label: 'Completed Productions', value: metrics?.completed_productions ?? 0, accent: 'text-emerald-400' },
    { label: 'Failed Tasks', value: metrics?.failed_tasks ?? 0, accent: 'text-rose-400' },
    { label: 'Scheduled Uploads', value: metrics?.scheduled_uploads ?? 0, accent: 'text-blue-400' },
    { label: 'Published Videos', value: metrics?.published_videos ?? 0, accent: 'text-indigo-400' },
  ];

  const badgeClass = (status: string) =>
    status === 'online' || status === 'configured'
      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
      : 'bg-amber-500/15 text-amber-300 border-amber-500/30';

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">
            Midnight Echo AI Studio
          </h1>
          <p className="text-sm text-slate-400">
            Autonomous YouTube music production pipeline &amp; orchestrator overview
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={() => void load()}
            className="inline-flex items-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-700 px-3.5 py-2 text-xs font-medium text-slate-200 transition"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            onClick={() => setShowCreate((s) => !s)}
            className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:opacity-90 px-4 py-2 text-xs font-semibold text-white shadow-lg shadow-purple-900/30 transition"
          >
            <Plus className="h-4 w-4" />
            New Production
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {health && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl bg-[#131726] border border-slate-800 px-4 py-3 text-xs">
          <span className="text-slate-400 font-medium mr-2">System Health:</span>
          <span className={`rounded-full border px-2.5 py-0.5 ${badgeClass(health.database.status)}`}>
            DB: {health.database.status}
          </span>
          <span className={`rounded-full border px-2.5 py-0.5 ${badgeClass(health.redis.status)}`}>
            Redis: {health.redis.status}
          </span>
          <span className={`rounded-full border px-2.5 py-0.5 ${badgeClass(health.celery.status)}`}>
            Celery: {health.celery.status}
          </span>
          <span className={`rounded-full border px-2.5 py-0.5 ${badgeClass(health.ollama.status)}`}>
            Ollama ({health.ollama.configured_model}): {health.ollama.status}
          </span>
          <span className={`rounded-full border px-2.5 py-0.5 ${badgeClass(health.gemini.status)}`}>
            Gemini: {health.gemini.status}
          </span>
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="rounded-xl bg-[#131726] border border-purple-500/30 p-5 space-y-4"
        >
          <h2 className="text-base font-semibold text-white">Start New Production</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <input
              type="text"
              required
              placeholder="Production title (e.g. Neon Monsoon)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:border-purple-500"
            />
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:border-purple-500"
            >
              <option value="English">English</option>
              <option value="Hindi">Hindi</option>
              <option value="Bengali">Bengali</option>
              <option value="Sanskrit">Sanskrit</option>
            </select>
            <input
              type="text"
              placeholder="Target genre (e.g. Ambient Lo-Fi)"
              value={genre}
              onChange={(e) => setGenre(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:border-purple-500"
            />
          </div>
          <textarea
            rows={2}
            placeholder="Creative brief / mood / theme..."
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
            className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white focus:outline-none focus:border-purple-500"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-300"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg bg-purple-600 hover:bg-purple-500 px-4 py-2 text-xs font-semibold text-white"
            >
              Create Production
            </button>
          </div>
        </form>
      )}

      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4">
        {statCards.map((card) => (
          <div
            key={card.label}
            className="rounded-xl bg-[#131726] border border-slate-800 p-4"
          >
            <p className="text-xs text-slate-400">{card.label}</p>
            <p className={`mt-2 text-2xl font-bold ${card.accent}`}>{card.value}</p>
          </div>
        ))}
      </div>

      <section className="space-y-4">
        <h2 className="text-lg font-semibold text-white">Production Pipelines</h2>
        {overview && overview.latest_projects.length > 0 ? (
          <div className="space-y-4">
            {overview.latest_projects.map((project) => (
              <PipelineCard
                key={project.id}
                project={project}
                stages={overview.pipeline_stages}
                onAction={handleAction}
                busy={busyId === project.id}
              />
            ))}
          </div>
        ) : (
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
            No production projects yet. Click &ldquo;New Production&rdquo; to initialize a pipeline.
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Latest Production Activity</h2>
        <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-hidden">
          {overview && overview.recent_executions.length > 0 ? (
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/70 text-slate-400">
                <tr>
                  <th className="px-4 py-3">Agent</th>
                  <th className="px-4 py-3">Stage</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Retries</th>
                  <th className="px-4 py-3">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {overview.recent_executions.map((exec) => (
                  <tr key={exec.id} className="text-slate-300">
                    <td className="px-4 py-2.5 font-medium">{exec.agent_name}</td>
                    <td className="px-4 py-2.5">{exec.stage}</td>
                    <td className="px-4 py-2.5">{exec.status}</td>
                    <td className="px-4 py-2.5">{exec.retry_count}</td>
                    <td className="px-4 py-2.5 text-slate-400">
                      {new Date(exec.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-6 text-center text-xs text-slate-500">
              No agent executions recorded yet.
            </div>
          )}
        </div>
      </section>
    </div>
  );
};
