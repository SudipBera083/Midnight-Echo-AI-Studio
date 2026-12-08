import React, { useCallback, useEffect, useState } from 'react';
import { ArrowUpDown, CheckCircle2, RefreshCw, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, SongIdea } from '../types/studio';

export const SongIdeasPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [ideas, setIdeas] = useState<SongIdea[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadData = useCallback(async (projId?: number) => {
    try {
      const [projs, list] = await Promise.all([
        studioApi.listProjects(),
        studioApi.getSongIdeas(projId),
      ]);
      setProjects(projs);
      setIdeas(list);
      if (!projId && projs.length > 0 && selectedProjectId === '') {
        setSelectedProjectId(projs[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load song ideas');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleGenerate = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.generateIdeas(Number(selectedProjectId));
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate song concepts');
    } finally {
      setBusy(false);
    }
  };

  const handleRank = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    try {
      const ranked = await studioApi.rankIdeas(Number(selectedProjectId));
      setIdeas(ranked);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to rank ideas');
    } finally {
      setBusy(false);
    }
  };

  const handleSelect = async (ideaId: number) => {
    setBusy(true);
    setError('');
    try {
      await studioApi.selectIdea(ideaId);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to select idea');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Song Ideas</h1>
          <p className="text-sm text-slate-400">
            Gemini Creative Director generates, scores, and ranks 10 original song concepts
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <select
            value={selectedProjectId}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : '')}
            className="rounded-lg bg-[#131726] border border-slate-700 px-3 py-2 text-xs text-white"
          >
            <option value="">All projects</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleRank()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-2 text-xs font-medium text-slate-200"
          >
            <ArrowUpDown className="h-3.5 w-3.5" /> Re-rank
          </button>
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleGenerate()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            Generate 10 Concepts
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {ideas.length === 0 ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          No song concepts generated yet. Select a project and click &ldquo;Generate 10 Concepts&rdquo;.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {ideas.map((idea) => (
            <div
              key={idea.id}
              className={`rounded-xl bg-[#131726] border p-5 space-y-3 ${
                idea.is_selected ? 'border-emerald-500/60' : 'border-slate-800'
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-purple-400">#{idea.rank}</span>
                    <h3 className="text-base font-semibold text-white">{idea.song_title}</h3>
                  </div>
                  <p className="text-xs text-slate-400">
                    {idea.language} · {idea.genre} · {idea.mood} · {idea.bpm_recommendation} BPM ·{' '}
                    {idea.target_duration_seconds}s
                  </p>
                </div>
                <span className="rounded-full bg-purple-500/15 border border-purple-500/30 px-2.5 py-0.5 text-xs font-semibold text-purple-300">
                  {idea.opportunity_score}/100
                </span>
              </div>

              <p className="text-xs text-slate-300 leading-relaxed">{idea.storyline}</p>
              <div className="text-[11px] text-slate-400 space-y-1">
                <p>
                  <strong className="text-slate-300">Direction:</strong> {idea.musical_direction}
                </p>
                <p>
                  <strong className="text-slate-300">Audience:</strong> {idea.target_audience} ·{' '}
                  <strong className="text-slate-300">Theme:</strong> {idea.emotional_theme}
                </p>
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-slate-800/80">
                <div className="flex gap-2">
                  {idea.is_recommended && (
                    <span className="rounded-full bg-blue-500/15 border border-blue-500/30 px-2 py-0.5 text-[10px] text-blue-300">
                      Recommended
                    </span>
                  )}
                  {idea.is_selected && (
                    <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-[10px] text-emerald-300">
                      Selected
                    </span>
                  )}
                </div>
                <button
                  disabled={busy || idea.is_selected}
                  onClick={() => void handleSelect(idea.id)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-3 py-1 text-xs font-medium text-emerald-300"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {idea.is_selected ? 'Selected' : 'Select Concept'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
