import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Image as ImageIcon, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, Thumbnail } from '../types/studio';

export const ThumbnailStudioPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [thumbnails, setThumbnails] = useState<Thumbnail[]>([]);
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
      const list = await studioApi.getThumbnails(activeId);
      setThumbnails(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load thumbnails');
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
      const res = await studioApi.generateThumbnails(Number(selectedProjectId));
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Thumbnail generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleValidate = async (thumbId: number) => {
    setBusy(true);
    setError('');
    try {
      await studioApi.validateThumbnail(thumbId);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Validation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleSelect = async (thumbId: number) => {
    setBusy(true);
    setError('');
    try {
      await studioApi.selectThumbnail(thumbId);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Selection failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Thumbnail Studio</h1>
          <p className="text-sm text-slate-400">
            Generate, validate (1280x720 16:9), and select YouTube thumbnails
          </p>
        </div>

        <div className="flex items-center gap-2.5">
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
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleGenerate()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            Generate Thumbnails
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {thumbnails.length === 0 ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          No thumbnails generated yet. Approve a final video in Phase 4, then click &ldquo;Generate Thumbnails&rdquo;.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {thumbnails.map((t) => (
            <div
              key={t.id}
              className={`rounded-xl bg-[#131726] border p-4 space-y-3 ${
                t.is_selected ? 'border-emerald-500/60' : 'border-slate-800'
              }`}
            >
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-white">
                    v{t.version_number} — {t.concept_name || 'Thumbnail'}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    {t.width}x{t.height} · {t.aspect_ratio} · {t.mime_type || 'image/png'}
                  </p>
                </div>
                <div className="flex gap-1.5">
                  {t.validation_passed && (
                    <span className="rounded-full bg-blue-500/15 px-2 py-0.5 text-[10px] text-blue-300">
                      Validated
                    </span>
                  )}
                  {t.is_selected && (
                    <span className="rounded-full bg-emerald-500/20 px-2 py-0.5 text-[10px] text-emerald-300">
                      Selected
                    </span>
                  )}
                </div>
              </div>

              {t.file_path ? (
                <img
                  src={studioApi.getThumbnailImageUrl(t.id)}
                  alt={t.concept_name || 'Thumbnail'}
                  className="w-full aspect-video object-cover rounded-lg border border-slate-800 bg-black"
                />
              ) : (
                <div className="w-full aspect-video rounded-lg border border-slate-800 bg-[#0b0d14] flex items-center justify-center text-slate-500">
                  <ImageIcon className="h-8 w-8" />
                </div>
              )}

              {t.validation_notes && (
                <p className="text-xs text-slate-400">{t.validation_notes}</p>
              )}

              <div className="flex gap-2 pt-1">
                <button
                  disabled={busy}
                  onClick={() => void handleValidate(t.id)}
                  className="inline-flex items-center gap-1 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 px-3 py-1.5 text-xs text-blue-300"
                >
                  <ShieldCheck className="h-3.5 w-3.5" /> Validate
                </button>
                <button
                  disabled={busy || !t.validation_passed || t.is_selected}
                  onClick={() => void handleSelect(t.id)}
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-emerald-300"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" /> {t.is_selected ? 'Selected' : 'Select'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
