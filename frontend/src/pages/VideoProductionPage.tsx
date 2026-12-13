import React, { useCallback, useEffect, useState } from 'react';
import { Clapperboard, Film, RefreshCw, RotateCcw, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  AsyncExecutionStatusResponse,
  MotionRenderOutput,
  ProductionProject,
  StoryboardTimelineSummary,
  VideoGeneration,
  VideoStoryboard,
} from '../types/studio';

export const VideoProductionPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [storyboards, setStoryboards] = useState<VideoStoryboard[]>([]);
  const [timeline, setTimeline] = useState<StoryboardTimelineSummary | null>(null);
  const [videoGens, setVideoGens] = useState<VideoGeneration[]>([]);
  const [aspectRatio, setAspectRatio] = useState<'16:9' | '9:16'>('16:9');
  const [videoStyle, setVideoStyle] = useState('cinematic storytelling');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  // Phase D: Shot import & motion rendering state
  const [shotSceneId, setShotSceneId] = useState<number | ''>('');
  const [shotFile, setShotFile] = useState<File | null>(null);
  const [shotNumber, setShotNumber] = useState('');
  const [shotDuration, setShotDuration] = useState('5.0');
  const [shotMotion, setShotMotion] = useState('zoom_in');
  const [shotTransition, setShotTransition] = useState('fade');
  const [shotTransitionDur, setShotTransitionDur] = useState('0.5');
  const [shotMsg, setShotMsg] = useState('');
  const [renderStatusByScene, setRenderStatusByScene] = useState<
    Record<number, AsyncExecutionStatusResponse<MotionRenderOutput>>
  >({});
  const [assemblyStatus, setAssemblyStatus] = useState<AsyncExecutionStatusResponse | null>(null);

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
      if (sbs.length > 0 && sbs[0].scenes.length > 0 && shotSceneId === '') {
        setShotSceneId(sbs[0].scenes[0].id);
      }
      if (sbs.length > 0 && typeof studioApi.getStoryboardTimeline === 'function') {
        try {
          const tl = await studioApi.getStoryboardTimeline(activeId, sbs[0].id);
          setTimeline(tl && typeof tl.registered_video_duration_seconds === 'number' ? tl : null);
        } catch {
          setTimeline(null);
        }
      } else {
        setTimeline(null);
      }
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

  const handleAssemble = async (previewOnly = false) => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      if (activeStoryboard && typeof studioApi.assembleStoryboard === 'function') {
        const res = await studioApi.assembleStoryboard(Number(selectedProjectId), activeStoryboard.id, {
          aspect_ratio: aspectRatio,
          normalize_audio: true,
          preview_only: previewOnly,
        });
        setAssemblyStatus({
          execution_id: res.execution_id,
          status: res.status,
          celery_task_id: res.task_id,
        });
        if (typeof studioApi.getStoryboardAssemblyStatus === 'function') {
          for (let i = 0; i < 30; i += 1) {
            await new Promise((r) => setTimeout(r, 1500));
            const st = await studioApi.getStoryboardAssemblyStatus(
              Number(selectedProjectId),
              activeStoryboard.id,
              res.execution_id
            );
            setAssemblyStatus(st);
            if (st.status === 'COMPLETED' || st.status === 'FAILED') break;
          }
        }
      } else {
        const res = await studioApi.assembleVideo(Number(selectedProjectId), aspectRatio);
        if (!res.success && res.error_message) setError(res.error_message);
      }
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Video assembly failed');
    } finally {
      setBusy(false);
    }
  };

  const handleImportShot = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProjectId || !shotSceneId || !shotFile) return;
    setBusy(true);
    setError('');
    setShotMsg('');
    try {
      const fd = new FormData();
      fd.append('file', shotFile);
      if (shotNumber.trim()) fd.append('shot_number', shotNumber.trim());
      fd.append('duration_seconds', shotDuration || '5.0');
      fd.append('motion_effect', shotMotion);
      fd.append('transition_type', shotTransition);
      fd.append('transition_duration', shotTransition === 'cut' ? '0' : shotTransitionDur || '0.5');
      const created = await studioApi.importSceneShot(Number(selectedProjectId), Number(shotSceneId), fd);
      setShotMsg(`Imported Shot #${created.shot_number} (${created.width}x${created.height}) — unapproved.`);
      setShotFile(null);
      setShotNumber('');
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Shot import failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRenderSceneMotion = async (sceneId: number) => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.renderSceneMotion(Number(selectedProjectId), sceneId, {
        replace_scene_file: false,
      });
      setRenderStatusByScene((prev) => ({
        ...prev,
        [sceneId]: { execution_id: res.execution_id, status: res.status, celery_task_id: res.task_id },
      }));
      for (let i = 0; i < 30; i += 1) {
        await new Promise((r) => setTimeout(r, 1500));
        const st = (await studioApi.getSceneMotionStatus(
          Number(selectedProjectId),
          sceneId,
          res.execution_id
        )) as AsyncExecutionStatusResponse<MotionRenderOutput>;
        setRenderStatusByScene((prev) => ({ ...prev, [sceneId]: st }));
        if (st.status === 'COMPLETED' || st.status === 'FAILED') break;
      }
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Motion rendering failed');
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
          {(!timeline || timeline.assembly_ready) && (
            <button
              disabled={!activeStoryboard || busy}
              onClick={() => void handleAssemble(false)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
            >
              <Film className="h-3.5 w-3.5" /> Assemble Final Video
            </button>
          )}
          {timeline && !timeline.assembly_ready && timeline.scene_count > 0 && (
            <button
              disabled={!activeStoryboard || busy}
              onClick={() => void handleAssemble(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600/20 hover:bg-amber-600/30 border border-amber-500/40 disabled:opacity-40 px-3 py-2 text-xs font-medium text-amber-200"
            >
              <Film className="h-3.5 w-3.5" /> Preview Partial Assembly
            </button>
          )}
        </div>
      </div>

      {assemblyStatus && (
        <div className="rounded-lg bg-[#131726] border border-slate-800 px-4 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
          <span className="text-slate-300">
            Assembly Task #{assemblyStatus.execution_id ?? '-'}:{' '}
            <strong className="text-white">{assemblyStatus.status}</strong>
          </span>
          {assemblyStatus.error_message && (
            <span className="text-rose-300">{assemblyStatus.error_message}</span>
          )}
        </div>
      )}

      {timeline && (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Storyboard Timeline Summary
            </h3>
            <div className="flex items-center gap-2 text-[11px]">
              <span
                className={`rounded px-2 py-0.5 font-medium ${
                  timeline.is_complete
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : 'bg-amber-500/20 text-amber-300'
                }`}
              >
                {timeline.is_complete ? 'Timeline Complete' : 'Incomplete Timeline'}
              </span>
              <span
                className={`rounded px-2 py-0.5 font-medium ${
                  timeline.assembly_ready
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : 'bg-slate-800 text-slate-300'
                }`}
              >
                {timeline.assembly_ready ? 'Assembly Ready' : 'Not Assembly Ready'}
              </span>
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3 text-xs">
            <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-2.5">
              <div className="text-slate-400">Target Audio</div>
              <div className="text-white font-semibold">
                {timeline.target_audio_duration_seconds != null
                  ? `${timeline.target_audio_duration_seconds.toFixed(3)}s`
                  : 'N/A'}
              </div>
            </div>
            <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-2.5">
              <div className="text-slate-400">Registered Video</div>
              <div className="text-white font-semibold">
                {timeline.registered_video_duration_seconds.toFixed(3)}s
              </div>
            </div>
            <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-2.5">
              <div className="text-slate-400">Missing Duration</div>
              <div className="text-amber-300 font-semibold">
                {timeline.missing_duration_seconds != null
                  ? `${timeline.missing_duration_seconds.toFixed(3)}s`
                  : 'N/A'}
              </div>
            </div>
          </div>
          {timeline.scenes.length > 0 && (
            <div className="space-y-1 text-[11px] text-slate-300">
              {timeline.scenes.map((sc) => (
                <div key={sc.id} className="flex items-center justify-between border-b border-slate-800/60 py-1">
                  <span>
                    Scene {sc.scene_number}: {sc.scene_title || 'Untitled'}
                  </span>
                  <span className="text-slate-400">
                    {sc.actual_duration_seconds != null
                      ? `${sc.actual_duration_seconds.toFixed(3)}s`
                      : `${sc.planned_duration_seconds.toFixed(3)}s (planned)`}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {activeStoryboard ? (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-white">
              Storyboard v{activeStoryboard.version_number} ({activeStoryboard.scenes.length} scenes ·{' '}
              {activeStoryboard.total_duration_seconds}s)
            </h2>
            <span className="text-xs text-slate-400">{activeStoryboard.visual_style}</span>
          </div>

          {activeStoryboard.scenes.length > 0 && (
            <form
              onSubmit={handleImportShot}
              className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-3"
            >
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Visual Shot Import (PNG / JPG / WebP)
                </h3>
                {shotMsg && <span className="text-[11px] text-emerald-300">{shotMsg}</span>}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-6 gap-2.5 text-xs">
                <select
                  value={shotSceneId}
                  onChange={(e) => setShotSceneId(e.target.value ? Number(e.target.value) : '')}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white"
                >
                  {activeStoryboard.scenes.map((sc) => (
                    <option key={sc.id} value={sc.id}>
                      Scene {sc.scene_number}: {sc.scene_title || 'Untitled'}
                    </option>
                  ))}
                </select>
                <input
                  type="file"
                  accept=".png,.jpg,.jpeg,.webp"
                  onChange={(e) => setShotFile(e.target.files?.[0] ?? null)}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2 py-1 text-slate-300 md:col-span-2"
                />
                <input
                  type="number"
                  min={1}
                  placeholder="Shot # (auto)"
                  value={shotNumber}
                  onChange={(e) => setShotNumber(e.target.value)}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white"
                />
                <input
                  type="number"
                  step="0.1"
                  min="0.5"
                  placeholder="Duration (s)"
                  value={shotDuration}
                  onChange={(e) => setShotDuration(e.target.value)}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white"
                />
                <select
                  value={shotMotion}
                  onChange={(e) => setShotMotion(e.target.value)}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white"
                >
                  <option value="zoom_in">zoom_in</option>
                  <option value="zoom_out">zoom_out</option>
                  <option value="pan_left">pan_left</option>
                  <option value="pan_right">pan_right</option>
                  <option value="static_breathe">static_breathe</option>
                </select>
              </div>
              <div className="flex flex-wrap items-center gap-2.5 text-xs">
                <select
                  value={shotTransition}
                  onChange={(e) => setShotTransition(e.target.value)}
                  className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white"
                >
                  <option value="fade">fade</option>
                  <option value="dissolve">dissolve</option>
                  <option value="cut">cut</option>
                </select>
                {shotTransition !== 'cut' && (
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    placeholder="Transition (s)"
                    value={shotTransitionDur}
                    onChange={(e) => setShotTransitionDur(e.target.value)}
                    className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-white w-28"
                  />
                )}
                <button
                  type="submit"
                  disabled={!shotFile || !shotSceneId || busy}
                  className="rounded-lg bg-purple-600 hover:bg-purple-500 disabled:opacity-40 px-3 py-1.5 font-medium text-white"
                >
                  Import Visual Shot
                </button>
              </div>
            </form>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {activeStoryboard.scenes.map((scene) => {
              const tlScene = timeline?.scenes.find((ts) => ts.id === scene.id);
              const shots = tlScene?.visual_shots ?? [];
              const renderSt = renderStatusByScene[scene.id];
              return (
                <div
                  key={scene.id}
                  className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-white">
                      {scene.scene_title || `Scene ${scene.scene_number}`}
                    </span>
                    <div className="flex items-center gap-2">
                      <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                        {scene.start_time_seconds}s – {scene.end_time_seconds}s · {scene.status}
                      </span>
                      {shots.length > 0 && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRenderSceneMotion(scene.id)}
                          className="inline-flex items-center gap-1 rounded bg-purple-600/20 px-2 py-1 text-[10px] text-purple-200 hover:bg-purple-600/30"
                        >
                          <Film className="h-3 w-3" /> Render Scene Motion
                        </button>
                      )}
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
                  {shots.length > 0 && (
                    <div className="space-y-1.5 pt-1 border-t border-slate-800/70">
                      <div className="text-[11px] font-medium text-slate-300">
                        Visual Shots ({shots.length})
                      </div>
                      <div className="space-y-1.5">
                        {shots.map((sh) => (
                          <div
                            key={sh.id}
                            className="flex items-center gap-2.5 rounded-lg bg-[#0b0d14] border border-slate-800 p-2 text-[11px]"
                          >
                            <img
                              src={sh.media_url}
                              alt={`Shot ${sh.shot_number}`}
                              className="h-10 w-16 rounded object-cover bg-slate-900 shrink-0"
                            />
                            <div className="min-w-0 flex-1">
                              <div className="text-white font-medium">
                                Shot #{sh.shot_number} · {sh.duration_seconds}s · {sh.motion_effect}
                              </div>
                              <div className="text-slate-400">
                                {sh.transition_type} ({sh.transition_duration}s) ·{' '}
                                {sh.is_approved ? 'Approved' : 'Unapproved'}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  {renderSt && (
                    <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-2 text-[11px] space-y-1">
                      <div className="text-slate-300">
                        Motion Render: <strong className="text-white">{renderSt.status}</strong>
                      </div>
                      {renderSt.error_message && (
                        <div className="text-rose-300">{renderSt.error_message}</div>
                      )}
                      {renderSt.output && (
                        <div className="text-emerald-300">
                          {renderSt.output.resolution} · {renderSt.output.codec} ·{' '}
                          {renderSt.output.duration_seconds}s · Validation:{' '}
                          {renderSt.output.validation?.passed ? 'PASS' : 'FAIL'} (Unapproved)
                        </div>
                      )}
                    </div>
                  )}
                  {scene.error_message && (
                    <p className="text-[11px] text-rose-300">{scene.error_message}</p>
                  )}
                </div>
              );
            })}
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
