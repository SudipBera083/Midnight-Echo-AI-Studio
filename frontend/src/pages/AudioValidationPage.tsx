import React, { useCallback, useEffect, useState } from 'react';
import { Check, ShieldCheck, XCircle } from 'lucide-react';
import { studioApi } from '../api/client';
import type { AudioValidation, MusicGeneration, ProductionProject } from '../types/studio';

export const AudioValidationPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [generations, setGenerations] = useState<MusicGeneration[]>([]);
  const [activeGen, setActiveGen] = useState<MusicGeneration | null>(null);
  const [validations, setValidations] = useState<AudioValidation[]>([]);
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
      const gens = await studioApi.getMusicGenerations(activeId);
      setGenerations(gens);
      if (gens.length > 0) {
        setActiveGen(gens[0]);
        const vals = await studioApi.getAudioValidations(gens[0].id);
        setValidations(vals);
      } else {
        setActiveGen(null);
        setValidations([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load audio validations');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const selectGen = async (gen: MusicGeneration) => {
    setActiveGen(gen);
    const vals = await studioApi.getAudioValidations(gen.id);
    setValidations(vals);
  };

  const handleValidate = async () => {
    if (!activeGen) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.validateAudio(activeGen.id);
      if (!res.success && res.error_message) setError(res.error_message);
      const vals = await studioApi.getAudioValidations(activeGen.id);
      setValidations(vals);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Audio validation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!activeGen) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.approveMusic(activeGen.id, notes);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed');
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!activeGen) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.rejectMusic(activeGen.id, notes || 'Rejected during audio validation');
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rejection failed');
    } finally {
      setBusy(false);
    }
  };

  const latest = validations[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Audio Validation &amp; Approval</h1>
          <p className="text-sm text-slate-400">
            Technical audio integrity inspection, peak/RMS metrics, and manual approval gate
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

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2">
          <h2 className="text-sm font-semibold text-white">Audio Versions</h2>
          {generations.length === 0 ? (
            <p className="text-xs text-slate-500">No audio generations available.</p>
          ) : (
            generations.map((g) => (
              <button
                key={g.id}
                onClick={() => void selectGen(g)}
                className={`w-full text-left rounded-lg border px-3 py-2 text-xs transition ${
                  activeGen?.id === g.id
                    ? 'bg-purple-600/20 border-purple-500/50 text-white'
                    : 'bg-slate-900/60 border-slate-800 text-slate-300'
                }`}
              >
                <div className="flex justify-between">
                  <span className="font-semibold">Version {g.version_number}</span>
                  {g.is_approved && (
                    <span className="text-emerald-400 text-[10px] font-medium">Approved</span>
                  )}
                </div>
                <p className="text-[11px] text-slate-400">
                  {g.model_used} · {g.status}
                </p>
              </button>
            ))
          )}
        </div>

        <div className="lg:col-span-2 rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
          {activeGen ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold text-white">
                  Version {activeGen.version_number} Inspection
                </h2>
                <button
                  disabled={busy}
                  onClick={() => void handleValidate()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-blue-300"
                >
                  <ShieldCheck className="h-3.5 w-3.5" /> Run Audio Validation
                </button>
              </div>

              {activeGen.audio_file_path && (
                <audio
                  controls
                  className="w-full h-9"
                  src={studioApi.getAudioStreamUrl(activeGen.id)}
                />
              )}

              {latest ? (
                <div className="space-y-4">
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                    <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                      <p className="text-slate-400">Technical Score</p>
                      <p
                        className={`mt-1 text-lg font-bold ${
                          latest.passed ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {latest.overall_score}/100
                      </p>
                    </div>
                    <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                      <p className="text-slate-400">Peak / RMS (dB)</p>
                      <p className="mt-1 text-sm font-semibold text-white">
                        {latest.peak_amplitude_db ?? '—'} / {latest.rms_loudness_db ?? '—'}
                      </p>
                    </div>
                    <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                      <p className="text-slate-400">Duration / SR</p>
                      <p className="mt-1 text-sm font-semibold text-white">
                        {latest.duration_seconds}s · {latest.sample_rate} Hz
                      </p>
                    </div>
                    <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
                      <p className="text-slate-400">Lyric Verification</p>
                      <p className="mt-1 text-sm font-semibold text-amber-300">
                        {latest.lyric_verification_status}
                      </p>
                    </div>
                  </div>

                  {(latest.critical_errors ?? []).length > 0 && (
                    <div className="rounded-lg bg-rose-950/40 border border-rose-800/50 p-3 text-xs text-rose-300">
                      <strong>Critical Errors:</strong> {(latest.critical_errors ?? []).join('; ')}
                    </div>
                  )}

                  {(latest.warnings ?? []).length > 0 && (
                    <div className="rounded-lg bg-amber-950/40 border border-amber-800/50 p-3 text-xs text-amber-300">
                      <strong>Warnings:</strong> {(latest.warnings ?? []).join('; ')}
                    </div>
                  )}
                </div>
              ) : (
                <p className="text-xs text-slate-400">
                  No validation report yet. Click &ldquo;Run Audio Validation&rdquo; to inspect this audio file.
                </p>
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
                    disabled={busy || !latest?.passed || activeGen.is_approved}
                    onClick={() => void handleApprove()}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-emerald-300"
                  >
                    <Check className="h-3.5 w-3.5" /> Approve for Video Production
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
            <p className="text-xs text-slate-400">Select an audio version to inspect.</p>
          )}
        </div>
      </div>
    </div>
  );
};
