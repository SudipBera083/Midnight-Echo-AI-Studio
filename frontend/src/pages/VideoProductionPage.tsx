import React, { useCallback, useEffect, useState } from 'react';
import { Clapperboard, Film, RefreshCw, RotateCcw, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, VideoGeneration, VideoStoryboard } from '../types/studio';

export const VideoProductionPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [storyboards, setStoryboards] = useState<VideoStoryboard[]>([]);
  const [videoGens, setVideoGens] = useState<VideoGeneration[]>([]);
  const [aspectRatio, setAspectRatio] = useState<'16:9' | '9:16'>('16:9');
  const [videoStyle, setVideoStyle] = useState('cinematic storytelling');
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
      const [sbs, vgs] = await Promise.all([
        studioApi.getStoryboards(activeId),
        studioApi.getVideoGenerations(activeId),
      ]);
      setStoryboards(sbs);
      setVideoGens(vgs);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load video production');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleGenerateStoryboard = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.generateStoryboard(Number(selectedProjectId), {
        aspect_ratio: aspectRatio,
        video_style: videoStyle,
      });
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Storyboard generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateScenes = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.generateScenes(Number(selectedProjectId));
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scene generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRegenerateScene = async (sceneId: number) => {
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.regenerateScene(sceneId);
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scene regeneration failed');
    } finally {
      setBusy(false);
    }
  };

  const handleAssemble = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.assembleVideo(Number(selectedProjectId), aspectRatio);
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Video assembly failed');
    } finally {
      setBusy(false);
    }
  };

  const activeStoryboard = storyboards[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Video Production</h1>
          <p className="text-sm text-slate-400">
            Song analysis, visual direction, storyboard scenes, Google Veo clips, and FFmpeg assembly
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

      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 flex flex-wrap items-end gap-4 justify-between">
        <div className="flex flex-wrap gap-3">
          <div>
            <label className="block text-[11px] text-slate-400 mb-1">Aspect Ratio</label>
            <select
              value={aspectRatio}
              onChange={(e) => setAspectRatio(e.target.value as '16:9' | '9:16')}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
            >
              <option value="16:9">16:9 (YouTube Master)</option>
              <option value="9:16">9:16 (YouTube Shorts)</option>
            </select>
          </div>
          <div>
            <label className="block text-[11px] text-slate-400 mb-1">Video Treatment</label>
            <input
              type="text"
              value={videoStyle}
              onChange={(e) => setVideoStyle(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white w-56"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleGenerateStoryboard()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-2 text-xs font-medium text-slate-200"
          >
            <Sparkles className="h-3.5 w-3.5" /> Generate Storyboard
          </button>
          <button
            disabled={!activeStoryboard || busy}
            onClick={() => void handleGenerateScenes()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600/20 hover:bg-purple-600/30 border border-purple-500/30 disabled:opacity-40 px-3 py-2 text-xs font-medium text-purple-200"
          >
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Clapperboard className="h-3.5 w-3.5" />}
            Generate Scenes (Veo)
          </button>
          <button
            disabled={!activeStoryboard || busy}
            onClick={() => void handleAssemble()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            <Film className="h-3.5 w-3.5" /> Assemble Final Video
          </button>
        </div>
      </div>

      {activeStoryboard ? (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-white">
              Storyboard v{activeStoryboard.version_number} ({activeStoryboard.scenes.length} scenes ·{' '}
              {activeStoryboard.total_duration_seconds}s)
            </h2>
            <span className="text-xs text-slate-400">{activeStoryboard.visual_style}</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {activeStoryboard.scenes.map((scene) => (
              <div
                key={scene.id}
                className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-white">
                    {scene.scene_title || `Scene ${scene.scene_number}`}
                  </span>
                  <div className="flex items-center gap-2">
                    <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                      {scene.start_time_seconds}s – {scene.end_time_seconds}s · {scene.status}
                    </span>
                    <button
                      disabled={busy}
                      onClick={() => void handleRegenerateScene(scene.id)}
                      className="inline-flex items-center gap-1 rounded bg-blue-600/20 px-2 py-1 text-[10px] text-blue-300 hover:bg-blue-600/30"
                    >
                      <RotateCcw className="h-3 w-3" /> Retry
                    </button>
                  </div>
                </div>
                <p className="text-xs text-slate-400">{scene.visual_description}</p>
                {scene.error_message && (
                  <p className="text-[11px] text-rose-300">{scene.error_message}</p>
                )}
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          No storyboard generated yet. Approve an audio track in Phase 3, then click &ldquo;Generate Storyboard&rdquo;.
        </div>
      )}

      {videoGens.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold text-white">Assembled Videos</h2>
          <div className="space-y-3">
            {videoGens.map((vg) => (
              <div key={vg.id} className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2">
                <div className="flex justify-between text-xs">
                  <span className="font-semibold text-white">
                    Video v{vg.version_number} ({vg.aspect_ratio})
                  </span>
                  <span className="text-slate-400">{vg.status}</span>
                </div>
                {vg.output_file_path && vg.status === 'COMPLETED' && (
                  <video
                    controls
                    className="w-full max-h-72 rounded-lg bg-black"
                    src={studioApi.getVideoStreamUrl(vg.id)}
                  />
                )}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};
