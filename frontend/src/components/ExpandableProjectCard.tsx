import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ChevronDown,
  ChevronUp,
  Clapperboard,
  Disc3,
  FileText,
  Film,
  Sparkles,
  UploadCloud,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type { CommandCenterProjectItem, ProjectWorkspaceDetail } from '../types/studio';
import { resolveReleaseDisplay } from '../utils/releaseStatus';
import { AudioPlayer, formatMediaTime } from './AudioPlayer';
import { AudioWaveform } from './AudioWaveform';
import type { MediaPreviewTarget } from './MediaPreviewModal';
import { ReleasePreviewPanel } from './ReleasePreviewPanel';
import { SceneBrowser } from './SceneBrowser';
import { VideoPlayer } from './VideoPlayer';
import { VideoTimeline } from './VideoTimeline';

type WorkspaceTab = 'creative' | 'lyrics' | 'audio' | 'storyboard' | 'video' | 'release';

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B';
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

interface ExpandableProjectCardProps {
  project: CommandCenterProjectItem;
  onExpandMedia: (target: MediaPreviewTarget) => void;
}

export const ExpandableProjectCard: React.FC<ExpandableProjectCardProps> = ({
  project,
  onExpandMedia,
}) => {
  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('audio');
  const [workspace, setWorkspace] = useState<ProjectWorkspaceDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  // Synchronized playback & version comparison state
  const [selectedVideoVariant, setSelectedVideoVariant] = useState<string>('');
  const [videoTime, setVideoTime] = useState(0);
  const [seekRequest, setSeekRequest] = useState<{ time: number; seq: number } | null>(null);
  const [audioPauseToken, setAudioPauseToken] = useState(0);
  const [videoPauseToken, setVideoPauseToken] = useState(0);

  const handleToggle = async () => {
    const next = !expanded;
    setExpanded(next);
    if (next && !workspace && !loading) {
      setLoading(true);
      setError('');
      try {
        const ws = await studioApi.getProjectWorkspace(project.id);
        setWorkspace(ws);
        const activeMaster = ws.video.masters.find((m) => m.is_active) ?? ws.video.masters[0];
        if (activeMaster) setSelectedVideoVariant(activeMaster.variant);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load project workspace');
      } finally {
        setLoading(false);
      }
    }
  };

  const jumpToVideoTime = (seconds: number) => {
    setActiveTab('video');
    setSeekRequest((prev) => ({ time: seconds, seq: (prev?.seq ?? 0) + 1 }));
  };

  const stageLabel = project.current_state
    .toLowerCase()
    .split('_')
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');

  const currentVideoMaster =
    workspace?.video.masters.find((m) => m.variant === selectedVideoVariant) ??
    workspace?.video.masters.find((m) => m.is_active) ??
    workspace?.video.masters[0] ??
    null;

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0b0d14] overflow-hidden">
      <div className="p-4 flex flex-col md:flex-row md:items-center md:justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-mono text-purple-400">#{project.id}</span>
            <h3 className="text-sm font-semibold text-white truncate">{project.title}</h3>
            <span className="rounded-full border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-200">
              {stageLabel}
            </span>
          </div>
          <p className="text-xs text-slate-400">
            {project.target_genre} · {project.language} · Updated{' '}
            {new Date(project.updated_at).toLocaleDateString()}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 shrink-0">
          <div className="w-28">
            <div className="flex items-center justify-between text-[11px] text-slate-400 mb-1">
              <span>Progress</span>
              <span className="text-slate-200 font-medium">{project.progress_percent}%</span>
            </div>
            <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-purple-500 to-blue-500"
                style={{ width: `${project.progress_percent}%` }}
              />
            </div>
          </div>

          <span className="rounded-md border border-slate-800 bg-[#111420] px-2.5 py-1 text-[11px] text-slate-300">
            {workspace?.release
              ? resolveReleaseDisplay(workspace.release.status, workspace.release.publication_evidence).label
              : project.publishing_status || 'Draft'}
          </span>

          <Link
            to="/release-studio"
            className="rounded-lg border border-purple-500/30 bg-purple-600/15 hover:bg-purple-600/25 px-2.5 py-1.5 text-xs font-semibold text-purple-200"
          >
            Release Studio
          </Link>

          <button
            type="button"
            onClick={() => void handleToggle()}
            aria-expanded={expanded}
            aria-label={expanded ? `Collapse ${project.title}` : `Expand ${project.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-700 px-2.5 py-1.5 text-xs font-semibold text-white"
          >
            {expanded ? (
              <>
                Collapse <ChevronUp className="h-3.5 w-3.5" />
              </>
            ) : (
              <>
                Expand <ChevronDown className="h-3.5 w-3.5" />
              </>
            )}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="border-t border-slate-800 bg-[#111420]/60 p-4 space-y-4">
          {loading ? (
            <p className="text-xs text-slate-400">Loading creative workspace...</p>
          ) : error ? (
            <p role="alert" className="text-xs text-red-300">
              {error}
            </p>
          ) : workspace ? (
            <>
              <div className="flex flex-wrap gap-1.5 border-b border-slate-800 pb-3" role="tablist">
                {[
                  { key: 'creative', label: 'Creative', icon: Sparkles },
                  { key: 'lyrics', label: `Lyrics (${workspace.creative.lyrics_versions.length})`, icon: FileText },
                  { key: 'audio', label: `Audio (${workspace.music.generations.length})`, icon: Disc3 },
                  { key: 'storyboard', label: `Storyboard (${workspace.video.scene_count})`, icon: Clapperboard },
                  { key: 'video', label: `Video (${workspace.video.masters.length})`, icon: Film },
                  { key: 'release', label: 'Release', icon: UploadCloud },
                ].map(({ key, label, icon: Icon }) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === key}
                    onClick={() => setActiveTab(key as WorkspaceTab)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                      activeTab === key
                        ? 'bg-purple-600 text-white'
                        : 'bg-[#0b0d14] text-slate-400 hover:text-white border border-slate-800'
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {label}
                  </button>
                ))}
              </div>

              {activeTab === 'creative' && (
                <div className="space-y-3 text-xs">
                  <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3.5 space-y-1.5">
                    <p className="font-semibold text-slate-200">Creative Brief</p>
                    <p className="text-slate-400">
                      {workspace.creative.creative_brief || project.creative_brief || 'No creative brief recorded.'}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3.5 space-y-1.5">
                    <p className="font-semibold text-slate-200">Research Summary</p>
                    <p className="text-slate-400">
                      {workspace.creative.research_summary || 'No research report recorded.'}
                    </p>
                  </div>
                </div>
              )}

              {activeTab === 'lyrics' && (
                <div className="space-y-3 text-xs">
                  {workspace.creative.lyrics_versions.length === 0 ? (
                    <p className="text-slate-400">No lyrics versions generated yet.</p>
                  ) : (
                    workspace.creative.lyrics_versions.map((lv) => (
                      <div key={lv.id} className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3.5 space-y-2">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-white">
                            Lyrics v{lv.version_number} · {lv.language}
                          </span>
                          <span className={lv.is_approved ? 'text-emerald-400 font-semibold' : 'text-amber-300'}>
                            {lv.is_approved ? 'Approved' : 'Draft'}
                          </span>
                        </div>
                        {lv.content && (
                          <pre className="whitespace-pre-wrap font-sans text-slate-300 text-xs leading-relaxed max-h-48 overflow-y-auto">
                            {lv.content}
                          </pre>
                        )}
                      </div>
                    ))
                  )}
                </div>
              )}

              {activeTab === 'audio' && (
                <div className="space-y-4">
                  {workspace.music.generations.length === 0 ? (
                    <p className="text-xs text-slate-400">No music generations recorded yet.</p>
                  ) : (
                    workspace.music.generations.map((mg) => (
                      <div key={mg.id} className="space-y-2.5">
                        <AudioWaveform
                          generationId={mg.id}
                          src={mg.stream_url}
                          title={mg.title}
                          durationHint={mg.duration_seconds}
                          fileAvailable={mg.file_available}
                          externalPauseToken={audioPauseToken}
                          onPlayStart={() => setVideoPauseToken((n) => n + 1)}
                        />
                        <AudioPlayer
                          src={mg.stream_url}
                          title={mg.title}
                          projectTitle={project.title}
                          versionLabel={`MG #${mg.id} · v${mg.version_number}`}
                          isApproved={mg.is_approved}
                          fileAvailable={mg.file_available}
                          durationHint={mg.duration_seconds}
                          downloadUrl={mg.download_url}
                          onExpand={(t) =>
                            onExpandMedia({
                              type: 'audio',
                              src: mg.stream_url,
                              title: mg.title,
                              projectTitle: project.title,
                              versionLabel: `MG #${mg.id} · v${mg.version_number}`,
                              isApproved: mg.is_approved,
                              fileAvailable: mg.file_available,
                              durationHint: mg.duration_seconds,
                              initialTime: t,
                              downloadUrl: mg.download_url,
                            })
                          }
                        />
                        <div className="flex flex-wrap items-center gap-3 px-1 text-[11px] text-slate-400">
                          <span>Duration: {formatMediaTime(mg.duration_seconds)}</span>
                          <span>
                            AudioValidation:{' '}
                            <span className={mg.validation_passed ? 'text-emerald-400' : 'text-amber-300'}>
                              {mg.validation_passed
                                ? `Passed${mg.validation_score !== null ? ` (${mg.validation_score})` : ''}`
                                : 'Pending'}
                            </span>
                          </span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}

              {activeTab === 'storyboard' && (
                <div className="space-y-3">
                  <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3 text-xs flex flex-wrap items-center justify-between gap-2">
                    <span>
                      Storyboard{' '}
                      <span className="text-white font-semibold">
                        {workspace.video.storyboard_id ? `#${workspace.video.storyboard_id}` : 'None'}
                      </span>{' '}
                      · {workspace.video.scene_count} scenes
                    </span>
                    <span className={workspace.video.storyboard_approved ? 'text-emerald-400 font-semibold' : 'text-amber-300'}>
                      {workspace.video.storyboard_approved ? 'Approved Storyboard' : 'Storyboard Pending'}
                    </span>
                  </div>
                  <SceneBrowser
                    scenes={workspace.video.scenes ?? []}
                    onJumpToTimeline={jumpToVideoTime}
                  />
                </div>
              )}

              {activeTab === 'video' && (
                <div className="space-y-4">
                  {workspace.video.masters.length === 0 ? (
                    <p className="text-xs text-slate-400">No assembled video masters available yet.</p>
                  ) : (
                    <>
                      {/* Version Comparison */}
                      <div className="rounded-xl border border-slate-800 bg-[#0b0d14] p-3.5 space-y-2.5">
                        <div className="flex items-center justify-between">
                          <span className="text-xs font-semibold text-white">
                            Video Master Version Comparison
                          </span>
                          <span className="text-[11px] text-slate-400">
                            Select a version to preview
                          </span>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="w-full text-left text-xs">
                            <thead>
                              <tr className="border-b border-slate-800 text-slate-400">
                                <th className="py-1.5 pr-3">Master</th>
                                <th className="py-1.5 pr-3">Resolution</th>
                                <th className="py-1.5 pr-3">FPS</th>
                                <th className="py-1.5 pr-3">Codec</th>
                                <th className="py-1.5 pr-3">Duration</th>
                                <th className="py-1.5 pr-3">Size</th>
                                <th className="py-1.5 text-right">Preview</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-800/70">
                              {workspace.video.masters.map((vm) => {
                                const isViewing = currentVideoMaster?.variant === vm.variant;
                                return (
                                  <tr key={vm.variant} className={isViewing ? 'bg-purple-500/10' : ''}>
                                    <td className="py-2 pr-3 font-medium text-white">
                                      {vm.label}{' '}
                                      {vm.is_active ? (
                                        <span className="ml-1 rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300">
                                          Active Master
                                        </span>
                                      ) : (
                                        <span className="ml-1 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                                          Archived
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-2 pr-3 text-slate-300">{vm.resolution || '—'}</td>
                                    <td className="py-2 pr-3 text-slate-300">{vm.fps || '—'}</td>
                                    <td className="py-2 pr-3 text-slate-300">
                                      {vm.video_codec}/{vm.audio_codec}
                                    </td>
                                    <td className="py-2 pr-3 text-slate-300">
                                      {formatMediaTime(vm.duration_seconds)}
                                    </td>
                                    <td className="py-2 pr-3 text-slate-300">
                                      {formatBytes(vm.file_size_bytes)}
                                    </td>
                                    <td className="py-2 text-right">
                                      <button
                                        type="button"
                                        onClick={() => setSelectedVideoVariant(vm.variant)}
                                        className={`rounded px-2.5 py-1 text-[11px] font-semibold ${
                                          isViewing
                                            ? 'bg-purple-600 text-white'
                                            : 'bg-slate-800 hover:bg-slate-700 text-slate-200'
                                        }`}
                                      >
                                        {isViewing ? 'Viewing' : 'Switch'}
                                      </button>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>

                      {currentVideoMaster && (
                        <>
                          <VideoTimeline
                            duration={currentVideoMaster.duration_seconds}
                            currentTime={videoTime}
                            activeMasterLabel={currentVideoMaster.label}
                            scenes={workspace.video.scenes ?? []}
                            onSeek={(t) =>
                              setSeekRequest((prev) => ({ time: t, seq: (prev?.seq ?? 0) + 1 }))
                            }
                          />
                          <VideoPlayer
                            src={currentVideoMaster.stream_url}
                            title={currentVideoMaster.label}
                            projectTitle={project.title}
                            versionLabel={currentVideoMaster.version_label}
                            resolution={currentVideoMaster.resolution}
                            isActive={currentVideoMaster.is_active}
                            fileAvailable={currentVideoMaster.file_available}
                            durationHint={currentVideoMaster.duration_seconds}
                            seekRequest={seekRequest}
                            onTimeChange={setVideoTime}
                            externalPauseToken={videoPauseToken}
                            onPlayStart={() => setAudioPauseToken((n) => n + 1)}
                            downloadUrl={currentVideoMaster.download_url}
                            onExpand={(t) =>
                              onExpandMedia({
                                type: 'video',
                                src: currentVideoMaster.stream_url,
                                title: currentVideoMaster.label,
                                projectTitle: project.title,
                                versionLabel: currentVideoMaster.version_label,
                                resolution: currentVideoMaster.resolution,
                                isActive: currentVideoMaster.is_active,
                                fileAvailable: currentVideoMaster.file_available,
                                durationHint: currentVideoMaster.duration_seconds,
                                initialTime: t,
                                downloadUrl: currentVideoMaster.download_url,
                              })
                            }
                          />
                        </>
                      )}
                    </>
                  )}
                </div>
              )}

              {activeTab === 'release' && (
                <ReleasePreviewPanel workspace={workspace} onExpandMedia={onExpandMedia} />
              )}
            </>
          ) : null}
        </div>
      )}
    </div>
  );
};
