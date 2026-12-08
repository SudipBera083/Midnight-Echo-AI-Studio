import React, { useCallback, useEffect, useState } from 'react';
import { Check, RefreshCw, Save, ShieldCheck, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type { LyricsValidation, LyricsVersion, ProductionProject } from '../types/studio';

export const LyricsStudioPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [versions, setVersions] = useState<LyricsVersion[]>([]);
  const [activeVersion, setActiveVersion] = useState<LyricsVersion | null>(null);
  const [editorContent, setEditorContent] = useState('');
  const [validations, setValidations] = useState<LyricsValidation[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadData = useCallback(async (projId?: number) => {
    try {
      const [projs, vers] = await Promise.all([
        studioApi.listProjects(),
        studioApi.getLyricsVersions(projId),
      ]);
      setProjects(projs);
      setVersions(vers);
      if (!projId && projs.length > 0 && selectedProjectId === '') {
        setSelectedProjectId(projs[0].id);
      }
      if (vers.length > 0) {
        setActiveVersion(vers[0]);
        setEditorContent(vers[0].content);
        const vals = await studioApi.getLyricsValidations(vers[0].id);
        setValidations(vals);
      } else {
        setActiveVersion(null);
        setEditorContent('');
        setValidations([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load lyrics');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const selectVersion = async (ver: LyricsVersion) => {
    setActiveVersion(ver);
    setEditorContent(ver.content);
    const vals = await studioApi.getLyricsValidations(ver.id);
    setValidations(vals);
  };

  const handleGenerate = async (withCritic: boolean) => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.generateLyrics(Number(selectedProjectId), withCritic);
      if (res.error_message) setError(String(res.error_message));
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate lyrics');
    } finally {
      setBusy(false);
    }
  };

  const handleSave = async () => {
    if (!activeVersion) return;
    setBusy(true);
    try {
      await studioApi.updateLyricsContent(activeVersion.id, editorContent);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save edits');
    } finally {
      setBusy(false);
    }
  };

  const handleValidate = async () => {
    if (!activeVersion) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.validateLyrics(activeVersion.id);
      if (!res.success && res.error_message) setError(res.error_message);
      const vals = await studioApi.getLyricsValidations(activeVersion.id);
      setValidations(vals);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Validation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!activeVersion) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.approveLyrics(activeVersion.id);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed');
    } finally {
      setBusy(false);
    }
  };

  const latestValidation = validations[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Lyrics Studio</h1>
          <p className="text-sm text-slate-400">
            Local Qwen3 multilingual songwriter + independent 100-point Critic (min score 85)
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
            onClick={() => void handleGenerate(false)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-2 text-xs font-medium text-slate-200"
          >
            Draft Only
          </button>
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleGenerate(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            Generate + Critic Loop
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-4 gap-5">
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2">
          <h2 className="text-sm font-semibold text-white">Version History</h2>
          {versions.length === 0 ? (
            <p className="text-xs text-slate-500">No lyrics versions yet.</p>
          ) : (
            versions.map((ver) => (
              <button
                key={ver.id}
                onClick={() => void selectVersion(ver)}
                className={`w-full text-left rounded-lg border px-3 py-2 text-xs transition ${
                  activeVersion?.id === ver.id
                    ? 'bg-purple-600/20 border-purple-500/50 text-white'
                    : 'bg-slate-900/60 border-slate-800 text-slate-300 hover:bg-slate-800/60'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold">Version {ver.version_number}</span>
                  {ver.is_approved && (
                    <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300">
                      Approved
                    </span>
                  )}
                </div>
                <p className="text-[11px] text-slate-400">
                  {ver.language} · {ver.model_used}
                </p>
              </button>
            ))
          )}
        </div>

        <div className="lg:col-span-2 rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white">
              {activeVersion ? `Lyrics Editor — v${activeVersion.version_number}` : 'Lyrics Editor'}
            </h2>
            <div className="flex gap-2">
              <button
                disabled={!activeVersion || busy}
                onClick={() => void handleSave()}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-1.5 text-xs text-slate-200"
              >
                <Save className="h-3.5 w-3.5" /> Save
              </button>
              <button
                disabled={!activeVersion || busy}
                onClick={() => void handleValidate()}
                className="inline-flex items-center gap-1 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-blue-300"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> Critic Check
              </button>
              <button
                disabled={!activeVersion || busy || activeVersion?.is_approved}
                onClick={() => void handleApprove()}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-emerald-300"
              >
                <Check className="h-3.5 w-3.5" /> Approve
              </button>
            </div>
          </div>

          <textarea
            rows={18}
            value={editorContent}
            onChange={(e) => setEditorContent(e.target.value)}
            placeholder="Generated lyrics will appear here..."
            className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 p-3 text-xs font-mono text-slate-200 focus:outline-none focus:border-purple-500"
          />
        </div>

        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-3">
          <h2 className="text-sm font-semibold text-white">Critic Evaluation</h2>
          {latestValidation ? (
            <div className="space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-400">Overall Score</span>
                <span
                  className={`text-lg font-bold ${
                    latestValidation.passed ? 'text-emerald-400' : 'text-amber-400'
                  }`}
                >
                  {latestValidation.overall_score}/100
                </span>
              </div>
              <div className="space-y-1.5 border-t border-slate-800 pt-2">
                {Object.entries(latestValidation.criteria_scores).map(([k, v]) => (
                  <div key={k} className="flex justify-between text-slate-300">
                    <span className="capitalize">{k.replace(/_/g, ' ')}</span>
                    <span className="font-medium">{v}</span>
                  </div>
                ))}
              </div>
              <div className="border-t border-slate-800 pt-2">
                <p className="text-slate-400 mb-1 font-medium">Feedback</p>
                <p className="text-slate-300 whitespace-pre-wrap leading-relaxed">
                  {latestValidation.feedback}
                </p>
              </div>
            </div>
          ) : (
            <p className="text-xs text-slate-500">
              No critic evaluation recorded for this version yet.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
