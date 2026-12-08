import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, ResearchReport } from '../types/studio';

export const ResearchPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [keywordsInput, setKeywordsInput] = useState('');
  const [reports, setReports] = useState<ResearchReport[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');

  const loadData = useCallback(async (projId?: number) => {
    try {
      const [projs, reps] = await Promise.all([
        studioApi.listProjects(),
        studioApi.getResearchReports(projId),
      ]);
      setProjects(projs);
      setReports(reps);
      if (!projId && projs.length > 0 && selectedProjectId === '') {
        setSelectedProjectId(projs[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load research data');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleStartResearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProjectId) return;
    setRunning(true);
    setError('');
    try {
      const kws = keywordsInput
        .split(',')
        .map((k) => k.trim())
        .filter(Boolean);
      const res = await studioApi.startResearch(Number(selectedProjectId), kws);
      if (!res.success && res.error_message) {
        setError(res.error_message);
      }
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Research request failed');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">YouTube Research</h1>
        <p className="text-sm text-slate-400">
          Quota-aware YouTube Data API v3 trend discovery across Hindi, Bengali, English, and Sanskrit music
        </p>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <form
        onSubmit={handleStartResearch}
        className="rounded-xl bg-[#131726] border border-slate-800 p-5 grid grid-cols-1 md:grid-cols-4 gap-4 items-end"
      >
        <div>
          <label className="block text-xs text-slate-400 mb-1">Production Project</label>
          <select
            value={selectedProjectId}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : '')}
            className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
          >
            <option value="">Select project...</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title} ({p.language})
              </option>
            ))}
          </select>
        </div>

        <div className="md:col-span-2">
          <label className="block text-xs text-slate-400 mb-1">
            Keywords (comma-separated, optional)
          </label>
          <input
            type="text"
            placeholder="e.g. hindi lofi, midnight acoustic"
            value={keywordsInput}
            onChange={(e) => setKeywordsInput(e.target.value)}
            className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
          />
        </div>

        <button
          type="submit"
          disabled={!selectedProjectId || running}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
        >
          {running ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          {running ? 'Researching...' : 'Start Research'}
        </button>
      </form>

      {reports.length === 0 ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          No research reports recorded yet for this selection.
        </div>
      ) : (
        <div className="space-y-5">
          {reports.map((rep) => (
            <div
              key={rep.id}
              className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-white">Report #{rep.id}</h2>
                  <p className="text-xs text-slate-400">{rep.summary}</p>
                </div>
                <span className="rounded-full bg-blue-500/15 border border-blue-500/30 px-3 py-1 text-xs text-blue-300">
                  Quota Used: {rep.quota_units_used} units
                </span>
              </div>

              {rep.keywords.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {rep.keywords.map((kw) => (
                    <span
                      key={kw}
                      className="rounded-md bg-purple-500/10 border border-purple-500/20 px-2 py-0.5 text-xs text-purple-300"
                    >
                      #{kw}
                    </span>
                  ))}
                </div>
              )}

              {rep.video_signals.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-900/70 text-slate-400">
                      <tr>
                        <th className="px-3 py-2">Video Title</th>
                        <th className="px-3 py-2">Channel</th>
                        <th className="px-3 py-2">Views</th>
                        <th className="px-3 py-2">Likes</th>
                        <th className="px-3 py-2">Comments</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800">
                      {rep.video_signals.map((v) => (
                        <tr key={v.video_id} className="text-slate-300">
                          <td className="px-3 py-2 font-medium">{v.title}</td>
                          <td className="px-3 py-2">{v.channel_title}</td>
                          <td className="px-3 py-2">{v.view_count.toLocaleString()}</td>
                          <td className="px-3 py-2">{v.like_count.toLocaleString()}</td>
                          <td className="px-3 py-2">{v.comment_count.toLocaleString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
