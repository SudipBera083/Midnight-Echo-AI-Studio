import React, { useCallback, useEffect, useState } from 'react';
import { Check, ShieldCheck, XCircle } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, VideoGeneration, VideoValidation } from '../types/studio';

export const VideoValidationPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [videoGens, setVideoGens] = useState<VideoGeneration[]>([]);
  const [activeVg, setActiveVg] = useState<VideoGeneration | null>(null);
  const [validations, setValidations] = useState<VideoValidation[]>([]);
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadData = useCallback(async (projId?: number) => {
    setError('');
    try {
      const projs = await studioApi.listProjects();
      setProjects(projs);
      const activeId = projId ?? (projs.length > 0 ? projs[0].id : undefined);
      if (!projId && activeId && selectedProjectId === '') {
        setSelectedProjectId(activeId);
      }
      if (!activeId) return;
      const vgs = await studioApi.getVideoGenerations(activeId);
      setVideoGens(vgs);
      if (vgs.length > 0) {
        setActiveVg(vgs[0]);
        const vals = await studioApi.getVideoValidations(vgs[0].id);
        setValidations(vals);
      } else {
        setActiveVg(null);
        setValidations([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load video validations');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleValidate = async () => {
    if (!activeVg) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.validateVideo(activeVg.id);
      if (!res.success && res.error_message) setError(res.error_message);
      const vals = await studioApi.getVideoValidations(activeVg.id);
      setValidations(vals);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Video validation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!activeVg) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.approveVideo(activeVg.id, notes);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed');
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!activeVg) return;
    setBusy(true);
    try {
      await studioApi.rejectVideo(activeVg.id, notes || 'Rejected');
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } finally {
      setBusy(false);
    }
  };

  const latest = validations[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Video Validation &amp; Approval</h1>
          <p className="text-sm text-slate-400">
            FFprobe/FFmpeg technical inspection, audio sync check, and manual approval gate
          </p>
        </div>

        <select
          value={selectedProjectId}
          onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : '')}
          className="rounded-lg bg-[#131726] border border-slate-700 px-3 py-2 text-xs text-white"
        >
          <option value="">Select project...</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.title}
            </option>
          ))}
        </select>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
        {activeVg ? (
          <>
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-white">
                Video v{activeVg.version_number} ({activeVg.aspect_ratio})
              </h2>
              <button
                disabled={busy}
                onClick={() => void handleValidate()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-blue-300"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> Run Video Validation
              </button>
            </div>

            {activeVg.output_file_path && activeVg.status === 'COMPLETED' && (
              <video
                controls
                className="w-full max-h-72 rounded-lg bg-black"
                src={studioApi.getVideoStreamUrl(activeVg.id)}
              />
            )}

            {latest ? (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                  <p className="text-slate-400">Technical Score</p>
                  <p className={`mt-1 text-lg font-bold ${latest.passed ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {latest.overall_score}/100
                  </p>
                </div>
                <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                  <p className="text-slate-400">Resolution / FPS</p>
                  <p className="mt-1 text-sm font-semibold text-white">
                    {latest.resolution || '—'} · {latest.frame_rate} fps
                  </p>
                </div>
                <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                  <p className="text-slate-400">Audio Sync</p>
                  <p className="mt-1 text-sm font-semibold text-white">
                    {latest.audio_present ? 'Present & Synced' : 'Missing'}
                  </p>
                </div>
                <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                  <p className="text-slate-400">Duration</p>
                  <p className="mt-1 text-sm font-semibold text-white">{latest.duration_seconds}s</p>
                </div>
              </div>
            ) : (
              <p className="text-xs text-slate-400">No video validation report yet.</p>
            )}

            {latest && (latest.critical_errors ?? []).length > 0 && (
              <div className="rounded-lg bg-rose-950/40 border border-rose-800/50 p-3 text-xs text-rose-300">
                {(latest.critical_errors ?? []).join('; ')}
              </div>
            )}

            <div className="border-t border-slate-800 pt-4 space-y-3">
              <input
                type="text"
                placeholder="Approval / rejection notes..."
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-white"
              />
              <div className="flex gap-2">
                <button
                  disabled={busy || !latest?.passed || activeVg.is_approved}
                  onClick={() => void handleApprove()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-emerald-300"
                >
                  <Check className="h-3.5 w-3.5" /> Approve Final Video
                </button>
                <button
                  disabled={busy}
                  onClick={() => void handleReject()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 border border-rose-500/30 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-rose-300"
                >
                  <XCircle className="h-3.5 w-3.5" /> Reject
                </button>
              </div>
            </div>
          </>
        ) : (
          <p className="text-xs text-slate-400">
            {videoGens.length === 0 ? 'No assembled video generations yet.' : 'Select a video.'}
          </p>
        )}
      </div>
    </div>
  );
};
