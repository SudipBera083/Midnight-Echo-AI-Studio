import React, { useCallback, useEffect, useState } from 'react';
import { Calendar, Check, Link2, Link2Off, RotateCcw, Upload } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, PublishingPreview } from '../types/studio';

export const PublishingCalendarPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [preview, setPreview] = useState<PublishingPreview | null>(null);
  const [visibility, setVisibility] = useState<'private' | 'unlisted' | 'public'>('private');
  const [scheduledFor, setScheduledFor] = useState('');
  const [timezoneName, setTimezoneName] = useState('UTC');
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
      const prev = await studioApi.getPublishingPreview(activeId);
      setPreview(prev);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load publishing preview');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleConnectYouTube = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.connectYouTube();
      window.open(res.authorization_url, '_blank', 'noopener,noreferrer');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'OAuth connect failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnectYouTube = async () => {
    setBusy(true);
    try {
      await studioApi.disconnectYouTube();
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } finally {
      setBusy(false);
    }
  };

  const handleApprovePublishing = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.approvePublishing(Number(selectedProjectId), {
        visibility,
        scheduled_for: scheduledFor || null,
        publication_timezone: timezoneName,
      });
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Publishing approval failed');
    } finally {
      setBusy(false);
    }
  };

  const handlePublish = async (jobId?: number) => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.publishProject(Number(selectedProjectId), jobId);
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRetryJob = async (jobId: number) => {
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.retryPublishingJob(jobId);
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
    } finally {
      setBusy(false);
    }
  };

  const ytConn = preview?.youtube_connection;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Publishing Calendar</h1>
          <p className="text-sm text-slate-400">
            YouTube OAuth 2.0 channel connection, publishing preview, approval gate, and scheduled upload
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

      <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="text-xs">
          <p className="text-slate-400">YouTube OAuth 2.0 Channel Connection</p>
          <p className="mt-1 text-sm font-semibold text-white">
            {ytConn?.connected
              ? `Connected${ytConn.channel_title ? ` (${ytConn.channel_title})` : ''}`
              : 'Not Connected'}
          </p>
        </div>
        <div className="flex gap-2">
          {ytConn?.connected ? (
            <button
              disabled={busy}
              onClick={() => void handleDisconnectYouTube()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600/20 border border-rose-500/30 px-3 py-1.5 text-xs text-rose-300"
            >
              <Link2Off className="h-3.5 w-3.5" /> Disconnect
            </button>
          ) : (
            <button
              disabled={busy}
              onClick={() => void handleConnectYouTube()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600/20 border border-blue-500/30 px-3 py-1.5 text-xs text-blue-300"
            >
              <Link2 className="h-3.5 w-3.5" /> Connect YouTube Channel
            </button>
          )}
        </div>
      </div>

      {preview && (
        <>
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2">
              <h2 className="text-sm font-semibold text-white">Approved Video</h2>
              {preview.approved_video ? (
                <video
                  controls
                  className="w-full rounded bg-black max-h-44"
                  src={studioApi.getVideoStreamUrl(preview.approved_video.id)}
                />
              ) : (
                <p className="text-xs text-amber-300">No approved VideoGeneration yet.</p>
              )}
            </div>

            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2">
              <h2 className="text-sm font-semibold text-white">Selected Thumbnail</h2>
              {preview.selected_thumbnail ? (
                <img
                  src={studioApi.getThumbnailImageUrl(preview.selected_thumbnail.id)}
                  alt="Selected thumbnail"
                  className="w-full aspect-video object-cover rounded border border-slate-800"
                />
              ) : (
                <p className="text-xs text-amber-300">No validated Thumbnail selected yet.</p>
              )}
            </div>

            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2 text-xs">
              <h2 className="text-sm font-semibold text-white">SEO Metadata Preview</h2>
              {preview.seo_data ? (
                <>
                  <p className="font-semibold text-purple-300">{preview.seo_data.youtube_title}</p>
                  <p className="text-slate-400 line-clamp-4">{preview.seo_data.description}</p>
                  <p className="text-slate-500">
                    Tags: {(preview.seo_data.tags ?? []).slice(0, 6).join(', ')}
                  </p>
                </>
              ) : (
                <p className="text-amber-300">No approved SEOData yet.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Calendar className="h-4 w-4 text-purple-400" /> Schedule &amp; Approval Gate
            </h2>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">Privacy Status (Default: Private)</label>
                <select
                  value={visibility}
                  onChange={(e) => setVisibility(e.target.value as 'private' | 'unlisted' | 'public')}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
                >
                  <option value="private">Private</option>
                  <option value="unlisted">Unlisted</option>
                  <option value="public">Public</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Scheduled Publish Time (Optional)</label>
                <input
                  type="datetime-local"
                  value={scheduledFor}
                  onChange={(e) => setScheduledFor(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Timezone</label>
                <input
                  type="text"
                  value={timezoneName}
                  onChange={(e) => setTimezoneName(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
                />
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <button
                disabled={busy}
                onClick={() => void handleApprovePublishing()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 px-4 py-2 text-xs font-semibold text-emerald-300"
              >
                <Check className="h-3.5 w-3.5" /> Approve Publishing Preview
              </button>
              <button
                disabled={busy || preview.publishing_jobs.length === 0}
                onClick={() => void handlePublish(preview.publishing_jobs[0]?.id)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
              >
                <Upload className="h-3.5 w-3.5" /> Upload to YouTube
              </button>
            </div>
          </div>

          {preview.publishing_jobs.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-lg font-semibold text-white">Publishing History</h2>
              <div className="space-y-2">
                {preview.publishing_jobs.map((job) => (
                  <div
                    key={job.id}
                    className="rounded-xl bg-[#131726] border border-slate-800 p-4 flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div>
                      <p className="font-semibold text-white">
                        Job #{job.id} · {job.visibility} · {job.status} ({job.upload_progress}%)
                      </p>
                      {job.error_message && <p className="text-rose-300 mt-1">{job.error_message}</p>}
                    </div>
                    <div className="flex items-center gap-2">
                      {typeof job.provider_metadata?.youtube_url === 'string' && (
                        <a
                          href={job.provider_metadata.youtube_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-blue-400 underline"
                        >
                          View on YouTube
                        </a>
                      )}
                      {job.status === 'FAILED' && (
                        <button
                          disabled={busy}
                          onClick={() => void handleRetryJob(job.id)}
                          className="inline-flex items-center gap-1 rounded bg-amber-600/20 px-2.5 py-1 text-amber-300"
                        >
                          <RotateCcw className="h-3 w-3" /> Retry
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
};
