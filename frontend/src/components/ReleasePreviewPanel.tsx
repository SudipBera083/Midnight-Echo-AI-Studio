import React from 'react';
import { CheckCircle2, Eye, MessageSquare, ShieldCheck, Tag } from 'lucide-react';
import type { ProjectWorkspaceDetail } from '../types/studio';
import { resolveReleaseDisplay } from '../utils/releaseStatus';
import { AudioPlayer } from './AudioPlayer';
import type { MediaPreviewTarget } from './MediaPreviewModal';
import { VideoPlayer } from './VideoPlayer';

interface ReleasePreviewPanelProps {
  workspace: ProjectWorkspaceDetail;
  onExpandMedia: (target: MediaPreviewTarget) => void;
}

export const ReleasePreviewPanel: React.FC<ReleasePreviewPanelProps> = ({
  workspace,
  onExpandMedia,
}) => {
  const rel = workspace.release;
  const activeVideo =
    workspace.video.masters.find((m) => m.is_active) ?? workspace.video.masters[0] ?? null;
  const approvedAudio =
    workspace.music.generations.find((m) => m.is_approved) ??
    workspace.music.generations[0] ??
    null;

  if (!rel) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#0b0d14] p-6 text-center text-xs text-slate-400">
        No YouTube Release Package created for this project yet.
      </div>
    );
  }

  return (
    <div className="rounded-2xl border border-slate-800 bg-gradient-to-br from-[#0b0d14] to-[#111420] p-5 space-y-5">
      {/* Preview-Only Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Eye className="h-4 w-4 text-purple-400" />
          <span className="text-xs font-bold uppercase tracking-wider text-purple-300">
            Release Presentation Preview (Read-Only)
          </span>
        </div>
        <div className="flex items-center gap-2">
          {(() => {
            const disp = resolveReleaseDisplay(rel.status, rel.publication_evidence);
            return (
              <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${disp.badgeClass}`}>
                {disp.label}
              </span>
            );
          })()}
          <span className="text-xs font-semibold text-emerald-400">
            {Math.round(rel.readiness_score)}% Ready
          </span>
        </div>
      </div>

      {/* Thumbnail + Video Presentation */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="space-y-3">
          <div className="aspect-video rounded-xl overflow-hidden border border-slate-800 bg-black">
            {rel.thumbnail ? (
              <img
                src={rel.thumbnail.media_url}
                alt={rel.youtube_title || workspace.title}
                className="w-full h-full object-cover"
              />
            ) : (
              <div className="h-full flex items-center justify-center text-xs text-slate-500">
                No Thumbnail Selected
              </div>
            )}
          </div>
          {approvedAudio && (
            <AudioPlayer
              src={approvedAudio.stream_url}
              title={approvedAudio.title}
              projectTitle={workspace.title}
              versionLabel={`MG #${approvedAudio.id} · v${approvedAudio.version_number}`}
              isApproved={approvedAudio.is_approved}
              fileAvailable={approvedAudio.file_available}
              durationHint={approvedAudio.duration_seconds}
              compact
              onExpand={(t) =>
                onExpandMedia({
                  type: 'audio',
                  src: approvedAudio.stream_url,
                  title: approvedAudio.title,
                  projectTitle: workspace.title,
                  versionLabel: `MG #${approvedAudio.id} · v${approvedAudio.version_number}`,
                  isApproved: approvedAudio.is_approved,
                  fileAvailable: approvedAudio.file_available,
                  durationHint: approvedAudio.duration_seconds,
                  initialTime: t,
                })
              }
            />
          )}
        </div>

        <div>
          {activeVideo ? (
            <VideoPlayer
              src={activeVideo.stream_url}
              title={activeVideo.label}
              projectTitle={workspace.title}
              versionLabel={activeVideo.version_label}
              resolution={activeVideo.resolution}
              isActive={activeVideo.is_active}
              fileAvailable={activeVideo.file_available}
              durationHint={activeVideo.duration_seconds}
              onExpand={(t) =>
                onExpandMedia({
                  type: 'video',
                  src: activeVideo.stream_url,
                  title: activeVideo.label,
                  projectTitle: workspace.title,
                  versionLabel: activeVideo.version_label,
                  resolution: activeVideo.resolution,
                  isActive: activeVideo.is_active,
                  fileAvailable: activeVideo.file_available,
                  durationHint: activeVideo.duration_seconds,
                  initialTime: t,
                })
              }
            />
          ) : (
            <div className="aspect-video rounded-xl border border-slate-800 bg-[#0b0d14] flex items-center justify-center text-xs text-slate-500">
              No active video master
            </div>
          )}
        </div>
      </div>

      {/* Title, Description, Tags, Pinned Comment, AI Disclosure */}
      <div className="space-y-4 rounded-xl border border-slate-800 bg-[#0b0d14] p-4">
        <div>
          <h3 className="text-lg font-bold text-white">{rel.youtube_title || workspace.title}</h3>
          <p className="text-xs text-slate-400 mt-1">
            Release v{rel.version_number} ·{' '}
            {rel.approved_by
              ? `Approved by ${rel.approved_by}`
              : 'Awaiting human approval'}
          </p>
        </div>

        {rel.description && (
          <p className="text-xs text-slate-300 whitespace-pre-line leading-relaxed border-t border-slate-800 pt-3">
            {rel.description}
          </p>
        )}

        {(rel.hashtags?.length || rel.tags?.length) && (
          <div className="flex flex-wrap gap-1.5 border-t border-slate-800 pt-3">
            {(rel.hashtags ?? []).map((h) => (
              <span
                key={h}
                className="rounded-full bg-purple-500/15 border border-purple-500/30 px-2.5 py-0.5 text-[11px] text-purple-300"
              >
                {h}
              </span>
            ))}
            {(rel.tags ?? []).map((t) => (
              <span
                key={t}
                className="inline-flex items-center gap-1 rounded-full bg-slate-800 px-2.5 py-0.5 text-[11px] text-slate-300"
              >
                <Tag className="h-2.5 w-2.5" />
                {t}
              </span>
            ))}
          </div>
        )}

        {rel.pinned_comment && (
          <div className="rounded-lg border border-slate-800 bg-[#111420] p-3 text-xs space-y-1">
            <p className="font-semibold text-slate-300 inline-flex items-center gap-1.5">
              <MessageSquare className="h-3.5 w-3.5 text-blue-400" />
              Pinned Comment
            </p>
            <p className="text-slate-400">{rel.pinned_comment}</p>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-3 text-xs">
          <span className="inline-flex items-center gap-1.5 text-emerald-300">
            <ShieldCheck className="h-4 w-4" />
            AI Disclosure: {rel.ai_disclosure_confirmed ? 'Confirmed' : 'Pending'}
            {rel.ai_disclosure_text ? ` — ${rel.ai_disclosure_text}` : ''}
          </span>
          {rel.missing_requirements.length === 0 && (
            <span className="inline-flex items-center gap-1 text-emerald-400 font-medium">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Preview-Only Mode · No Publishing Actions
            </span>
          )}
        </div>
      </div>
    </div>
  );
};
