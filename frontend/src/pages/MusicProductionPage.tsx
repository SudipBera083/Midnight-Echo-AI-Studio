import React, { useCallback, useEffect, useState } from 'react';
import { Disc3, RefreshCw, RotateCcw, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  AudioComparisonEntry,
  LyricsVersion,
  MusicGeneration,
  ProductionProject,
  SongIdea,
} from '../types/studio';

export const MusicProductionPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [approvedLyrics, setApprovedLyrics] = useState<LyricsVersion | null>(null);
  const [selectedIdea, setSelectedIdea] = useState<SongIdea | null>(null);
  const [generations, setGenerations] = useState<MusicGeneration[]>([]);
  const [comparison, setComparison] = useState<AudioComparisonEntry[]>([]);

  const [genre, setGenre] = useState('Ambient Lo-Fi');
  const [bpm, setBpm] = useState(92);
  const [vocalStyle, setVocalStyle] = useState('Warm intimate lead vocal');
  const [instrumentsText, setInstrumentsText] = useState('warm piano, analog synth pad, subtle bass');
  const [durationSeconds, setDurationSeconds] = useState(180);
  const [directionJson, setDirectionJson] = useState('');

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadProjectData = useCallback(async (projId?: number) => {
    setLoading(true);
    setError('');
    try {
      const projs = await studioApi.listProjects();
      setProjects(projs);
      const activeId = projId ?? (projs.length > 0 ? projs[0].id : undefined);
      if (!projId && activeId && selectedProjectId === '') {
        setSelectedProjectId(activeId);
      }
      if (!activeId) {
        setLoading(false);
        return;
      }

      const [lyricsList, ideasList, gens, comp] = await Promise.all([
        studioApi.getLyricsVersions(activeId),
        studioApi.getSongIdeas(activeId),
        studioApi.getMusicGenerations(activeId),
        studioApi.getAudioComparison(activeId),
      ]);
      const appLv = lyricsList.find((l) => l.is_approved) ?? null;
      const selIdea = ideasList.find((i) => i.is_selected) ?? null;
      setApprovedLyrics(appLv);
      setSelectedIdea(selIdea);
      setGenerations(gens);
      setComparison(comp.versions);

      if (selIdea) {
        setGenre(selIdea.genre || 'Indie');
        setBpm(selIdea.bpm_recommendation || 92);
        setDurationSeconds(selIdea.target_duration_seconds || 180);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load music production data');
    } finally {
      setLoading(false);
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadProjectData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadProjectData, selectedProjectId]);

  const handleGenerateDirection = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.getMusicDirection(Number(selectedProjectId), {
        genre,
        bpm,
        vocal_style: vocalStyle,
        instruments: instrumentsText.split(',').map((s) => s.trim()).filter(Boolean),
        target_duration_seconds: durationSeconds,
      });
      setDirectionJson(JSON.stringify(res.music_direction, null, 2));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate music direction');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateMusic = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      let parsedDirection: Record<string, unknown> | undefined;
      if (directionJson.trim()) {
        parsedDirection = JSON.parse(directionJson);
      }
      const res = await studioApi.generateMusic(Number(selectedProjectId), {
        genre,
        bpm,
        vocal_style: vocalStyle,
        instruments: instrumentsText.split(',').map((s) => s.trim()).filter(Boolean),
        target_duration_seconds: durationSeconds,
        ...(parsedDirection ? { music_direction: parsedDirection } : {}),
      });
      if (!res.success && res.error_message) {
        setError(res.error_message);
      }
      await loadProjectData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Music generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRegenerate = async (genId: number) => {
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.regenerateMusic(genId, {
        genre,
        bpm,
        vocal_style: vocalStyle,
        instruments: instrumentsText.split(',').map((s) => s.trim()).filter(Boolean),
        target_duration_seconds: durationSeconds,
      });
      if (!res.success && res.error_message) setError(res.error_message);
      await loadProjectData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Regeneration failed');
    } finally {
      setBusy(false);
    }
  };

  const handleSelectVersion = async (genId: number) => {
    setBusy(true);
    try {
      await studioApi.selectMusic(genId);
      await loadProjectData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to select version');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Music Production</h1>
          <p className="text-sm text-slate-400">
            Generate structured music direction and produce audio via Google Lyria (Interactions API)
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
              {p.title} ({p.language})
            </option>
          ))}
        </select>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {loading ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          Loading music production studio...
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-2">
              <h2 className="text-sm font-semibold text-white">Selected Song Concept</h2>
              {selectedIdea ? (
                <div className="text-xs text-slate-300 space-y-1">
                  <p className="text-base font-semibold text-purple-300">{selectedIdea.song_title}</p>
                  <p>
                    {selectedIdea.language} · {selectedIdea.genre} · {selectedIdea.mood}
                  </p>
                  <p className="text-slate-400">{selectedIdea.storyline}</p>
                </div>
              ) : (
                <p className="text-xs text-amber-300">No SongIdea selected for this project.</p>
              )}
            </div>

            <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-2">
              <h2 className="text-sm font-semibold text-white">Approved Lyrics Prerequisite</h2>
              {approvedLyrics ? (
                <div className="text-xs text-slate-300 space-y-1">
                  <p className="text-emerald-400 font-medium">
                    Approved v{approvedLyrics.version_number} ({approvedLyrics.language})
                  </p>
                  <pre className="max-h-24 overflow-y-auto whitespace-pre-wrap text-[11px] text-slate-400 bg-[#0b0d14] p-2 rounded border border-slate-800">
                    {approvedLyrics.content}
                  </pre>
                </div>
              ) : (
                <p className="text-xs text-amber-300">
                  Approved LyricsVersion (score &ge; 85) required before music generation.
                </p>
              )}
            </div>
          </div>

          <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-white">Production Parameters &amp; Direction</h2>
              <div className="flex gap-2">
                <button
                  disabled={!approvedLyrics || busy}
                  onClick={() => void handleGenerateDirection()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-2 text-xs font-medium text-slate-200"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Generate Direction
                </button>
                <button
                  disabled={!approvedLyrics || busy}
                  onClick={() => void handleGenerateMusic()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
                >
                  {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Disc3 className="h-3.5 w-3.5" />}
                  Generate Music
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Genre</label>
                <input
                  type="text"
                  value={genre}
                  onChange={(e) => setGenre(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">BPM</label>
                <input
                  type="number"
                  min={40}
                  max={220}
                  value={bpm}
                  onChange={(e) => setBpm(Number(e.target.value))}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Vocal Style</label>
                <input
                  type="text"
                  value={vocalStyle}
                  onChange={(e) => setVocalStyle(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Duration (sec)</label>
                <input
                  type="number"
                  min={30}
                  max={600}
                  value={durationSeconds}
                  onChange={(e) => setDurationSeconds(Number(e.target.value))}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Instruments</label>
                <input
                  type="text"
                  value={instrumentsText}
                  onChange={(e) => setInstrumentsText(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-white"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] text-slate-400 mb-1">
                Music Direction JSON (optional override)
              </label>
              <textarea
                rows={6}
                value={directionJson}
                onChange={(e) => setDirectionJson(e.target.value)}
                placeholder="Click 'Generate Direction' to preview and customize the 23-field music direction..."
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 p-3 text-xs font-mono text-slate-200"
              />
            </div>
          </div>

          <section className="space-y-3">
            <h2 className="text-lg font-semibold text-white">Generation History &amp; Version Comparison</h2>
            {generations.length === 0 ? (
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-6 text-center text-xs text-slate-400">
                No music generations recorded yet for this project.
              </div>
            ) : (
              <div className="space-y-3">
                {comparison.map(({ generation: gen, latest_validation: val }) => (
                  <div
                    key={gen.id}
                    className={`rounded-xl bg-[#131726] border p-4 space-y-3 ${
                      gen.is_approved
                        ? 'border-emerald-500/60'
                        : gen.is_selected
                        ? 'border-purple-500/50'
                        : 'border-slate-800'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold text-white">
                            Version {gen.version_number}
                          </span>
                          <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                            {gen.status}
                          </span>
                          {gen.is_approved && (
                            <span className="rounded-full bg-emerald-500/20 px-2 py-0.5 text-[10px] text-emerald-300">
                              Approved
                            </span>
                          )}
                          {val && (
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] ${
                                val.passed
                                  ? 'bg-emerald-500/15 text-emerald-300'
                                  : 'bg-amber-500/15 text-amber-300'
                              }`}
                            >
                              Validation: {val.overall_score}/100
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-slate-400">
                          Provider: {gen.provider_name} · Model: {gen.model_used} · {gen.genre} · {gen.bpm} BPM
                        </p>
                      </div>

                      <div className="flex gap-2">
                        <button
                          disabled={busy || gen.is_selected}
                          onClick={() => void handleSelectVersion(gen.id)}
                          className="rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-1.5 text-xs text-slate-200"
                        >
                          {gen.is_selected ? 'Selected' : 'Select'}
                        </button>
                        <button
                          disabled={busy}
                          onClick={() => void handleRegenerate(gen.id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-blue-300"
                        >
                          <RotateCcw className="h-3.5 w-3.5" /> Regenerate
                        </button>
                      </div>
                    </div>

                    {gen.error_message && (
                      <div className="rounded bg-rose-950/40 border border-rose-800/50 px-3 py-2 text-xs text-rose-300">
                        {gen.error_message}
                      </div>
                    )}

                    {gen.audio_file_path && gen.status === 'COMPLETED' && (
                      <audio
                        controls
                        className="w-full h-9"
                        src={studioApi.getAudioStreamUrl(gen.id)}
                      />
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
};
