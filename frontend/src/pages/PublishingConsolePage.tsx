import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ChevronRight,
  Clock,
  Film,
  Image as ImageIcon,
  Radio,
  ShieldAlert,
  ShieldCheck,
  UploadCloud,
  XCircle,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  ConsoleReleaseOption,
  PublishingMonitorJob,
  ReadinessChecklistItem,
  YouTubeChannelConnectionItem,
} from '../types/studio';

const TIMEZONES = ['UTC', 'America/New_York', 'America/Los_Angeles', 'Europe/London', 'Asia/Kolkata', 'Asia/Tokyo'];

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

export const PublishingConsolePage: React.FC = () => {
  const [releases, setReleases] = useState<ConsoleReleaseOption[]>([]);
  const [channels, setChannels] = useState<YouTubeChannelConnectionItem[]>([]);
  const [simWarning, setSimWarning] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [selectedReleaseId, setSelectedReleaseId] = useState<number | null>(null);
  const [selectedChannelId, setSelectedChannelId] = useState<number | null>(null);
  const [visibility, setVisibility] = useState<'private' | 'unlisted' | 'public'>('private');
  const [scheduledLocal, setScheduledLocal] = useState('');
  const [timezoneName, setTimezoneName] = useState('UTC');

  // Controlled metadata editing state
  const [editTitle, setEditTitle] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editTags, setEditTags] = useState('');
  const [editHashtags, setEditHashtags] = useState('');
  const [editPinnedComment, setEditPinnedComment] = useState('');
  const [savingMeta, setSavingMeta] = useState(false);

  // Preflight & Two-stage execution state
  const [checklist, setChecklist] = useState<ReadinessChecklistItem[]>([]);
  const [preflightPassed, setPreflightPassed] = useState(false);
  const [preflightErrors, setPreflightErrors] = useState<string[]>([]);
  const [checkingPreflight, setCheckingPreflight] = useState(false);

  const [preparedJob, setPreparedJob] = useState<PublishingMonitorJob | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [showConfirmModal, setShowConfirmModal] = useState(false);
  const [confirmationNote, setConfirmationNote] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [cancelling, setCancelling] = useState(false);

  const selectedRelease = useMemo(
    () => releases.find((r) => r.id === selectedReleaseId) || null,
    [releases, selectedReleaseId]
  );

  const selectedChannel = useMemo(
    () => channels.find((c) => c.id === selectedChannelId) || null,
    [channels, selectedChannelId]
  );

  const syncMetadataForm = useCallback((rel: ConsoleReleaseOption | null) => {
    if (!rel) return;
    setEditTitle(rel.youtube_title || '');
    setEditDescription(rel.description || '');
    setEditTags((rel.tags || []).join(', '));
    setEditHashtags((rel.hashtags || []).join(' '));
    setEditPinnedComment(rel.pinned_comment || '');
  }, []);

  const loadOptions = useCallback(async () => {
    try {
      setError(null);
      const res = await studioApi.getPublishingConsoleOptions();
      setReleases(res.releases);
      setChannels(res.channels);
      setSimWarning(res.simulation_warning);

      const firstEligible = res.releases.find((r) => r.eligible) || res.releases[0] || null;
      setSelectedReleaseId((prev) => {
        if (prev && res.releases.some((r) => r.id === prev)) return prev;
        return firstEligible ? firstEligible.id : null;
      });
      if (firstEligible && !selectedReleaseId) {
        syncMetadataForm(firstEligible);
      }

      const firstConn = res.channels.find((c) => c.status === 'connected') || null;
      setSelectedChannelId((prev) => prev ?? (firstConn ? firstConn.id : null));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Publishing Console options.');
    } finally {
      setLoading(false);
    }
  }, [selectedReleaseId, syncMetadataForm]);

  useEffect(() => {
    void loadOptions();
  }, [loadOptions]);

  useEffect(() => {
    syncMetadataForm(selectedRelease);
  }, [selectedRelease, syncMetadataForm]);

  const schedulePreview = useMemo(() => {
    if (!scheduledLocal) return { valid: true, utcText: 'Immediate (on confirmation)', error: '' };
    const parsed = new Date(scheduledLocal);
    if (Number.isNaN(parsed.getTime())) {
      return { valid: false, utcText: 'Invalid date', error: 'Invalid date/time format.' };
    }
    if (parsed.getTime() <= Date.now()) {
      return {
        valid: false,
        utcText: parsed.toISOString(),
        error: 'Scheduled time must be in the future.',
      };
    }
    return { valid: true, utcText: parsed.toISOString(), error: '' };
  }, [scheduledLocal]);

  const handleRunPreflight = async () => {
    if (!selectedRelease) return;
    setCheckingPreflight(true);
    setError(null);
    try {
      const res = await studioApi.runPublishingConsolePreflight({
        release_package_id: selectedRelease.id,
        channel_connection_id: selectedChannelId,
        visibility,
        scheduled_for: scheduledLocal ? new Date(scheduledLocal).toISOString() : null,
        publication_timezone: timezoneName,
      });
      setChecklist(res.checklist);
      setPreflightPassed(res.passed);
      setPreflightErrors(res.errors);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Preflight check failed.');
    } finally {
      setCheckingPreflight(false);
    }
  };

  const handleSaveMetadata = async () => {
    if (!selectedRelease) return;
    setSavingMeta(true);
    setError(null);
    setNotice(null);
    try {
      await studioApi.updateReleaseMetadata(selectedRelease.project_id, {
        youtube_title: editTitle,
        description: editDescription,
        tags: editTags
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
        hashtags: editHashtags
          .split(/\s+/)
          .map((h) => h.trim())
          .filter(Boolean),
        pinned_comment: editPinnedComment,
      });
      setNotice('Metadata saved as a new versioned release revision.');
      await loadOptions();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update metadata.');
    } finally {
      setSavingMeta(false);
    }
  };

  const handleSelectThumbnail = async (thumbId: number) => {
    if (!selectedRelease) return;
    setError(null);
    try {
      await studioApi.selectReleaseThumbnail(selectedRelease.project_id, thumbId);
      setNotice('Thumbnail selection updated.');
      await loadOptions();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to select thumbnail.');
    }
  };

  const handlePrepare = async () => {
    if (!selectedRelease || !selectedChannelId) return;
    setPreparing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await studioApi.preparePublishingConsoleJob({
        release_package_id: selectedRelease.id,
        channel_connection_id: selectedChannelId,
        visibility,
        scheduled_for: scheduledLocal ? new Date(scheduledLocal).toISOString() : null,
        publication_timezone: timezoneName,
      });
      setPreparedJob(res.job);
      setChecklist(res.checklist);
      setPreflightPassed(true);
      setPreflightErrors([]);
      setNotice(`Stage 1 prepared: PublishingJob #${res.job.id} is in PENDING_CONFIRMATION.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Preparation failed.');
    } finally {
      setPreparing(false);
    }
  };

  const handleConfirm = async () => {
    if (!preparedJob) return;
    setConfirming(true);
    setError(null);
    try {
      const res = await studioApi.confirmPublishingConsoleJob(preparedJob.id, {
        confirm_publish: true,
        confirmation_note: confirmationNote,
      });
      setPreparedJob(res.job);
      setShowConfirmModal(false);
      setNotice(
        res.already_confirmed
          ? `Job #${res.job.id} was already confirmed (${res.job.publishing_status}).`
          : `Stage 2 confirmed: Simulation workflow queued for Job #${res.job.id}.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Confirmation failed.');
    } finally {
      setConfirming(false);
    }
  };

  const handleCancel = async () => {
    if (!preparedJob) return;
    setCancelling(true);
    setError(null);
    try {
      const res = await studioApi.cancelPublishingConsoleJob(preparedJob.id);
      setPreparedJob(res.job);
      setNotice(`PublishingJob #${res.job.id} cancelled.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cancellation failed.');
    } finally {
      setCancelling(false);
    }
  };

  const currentStep = useMemo(() => {
    if (preparedJob && preparedJob.publishing_status !== 'PENDING_CONFIRMATION') return 5;
    if (preparedJob) return 5;
    if (preflightPassed) return 4;
    if (selectedRelease && selectedChannel) return 2;
    return 1;
  }, [preparedJob, preflightPassed, selectedRelease, selectedChannel]);

  if (loading) {
    return (
      <div className="p-6 text-slate-300" data-testid="publishing-console-loading">
        Loading Publishing Console...
      </div>
    );
  }

  return (
    <div className="space-y-6 p-6">
      {/* Header & Simulation Warning */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold text-white">YouTube Publishing Console</h1>
            <span
              data-testid="console-simulation-badge"
              className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/40 bg-indigo-500/20 px-3 py-1 text-xs font-semibold text-indigo-200"
            >
              <ShieldAlert className="h-3.5 w-3.5" />
              SIMULATION — NO YOUTUBE UPLOAD
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            {simWarning || 'Human-controlled two-stage release preparation and simulated execution.'}
          </p>
        </div>

        <Link
          to="/publishing-monitor"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
        >
          Open Publishing Monitor
          <ChevronRight className="h-4 w-4" />
        </Link>
      </div>

      {/* Activation Readiness Summary */}
      <div
        data-testid="activation-readiness-summary"
        className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"
      >
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
            Production Activation Readiness Gate
          </span>
          <span className="text-xs text-slate-400">
            External activation remains blocked until infrastructure, OAuth, and owner sign-off complete.
          </span>
        </div>
        <div className="flex flex-wrap gap-2">
          <span className="rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-xs font-semibold text-emerald-200">
            ENGINEERING VERIFIED
          </span>
          <span className="rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-200">
            INFRASTRUCTURE BLOCKED
          </span>
          <span className="rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-xs font-semibold text-rose-200">
            OAUTH BLOCKED
          </span>
          <span className="rounded-md border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1 text-xs font-semibold text-indigo-200">
            REAL PUBLISHING DISABLED
          </span>
          <span className="rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-200">
            OWNER APPROVAL REQUIRED
          </span>
        </div>
      </div>

      {/* Multi-step Progress Indicator */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {[
          '1. Release & Channel',
          '2. Assets & Metadata',
          '3. Privacy & Schedule',
          '4. Readiness & Prepare',
          '5. Final Confirmation',
        ].map((label, idx) => {
          const stepNum = idx + 1;
          const active = currentStep >= stepNum;
          return (
            <div
              key={label}
              className={`rounded-lg border px-3 py-2 text-xs font-medium ${
                active
                  ? 'border-indigo-500/50 bg-indigo-500/15 text-indigo-200'
                  : 'border-slate-800 bg-slate-900/60 text-slate-500'
              }`}
            >
              {label}
            </div>
          );
        })}
      </div>

      {error && (
        <div
          data-testid="console-error-banner"
          className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-3.5 text-sm text-rose-200"
        >
          {error}
        </div>
      )}
      {notice && (
        <div
          data-testid="console-notice-banner"
          className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 p-3.5 text-sm text-emerald-200"
        >
          {notice}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {/* A. Release Selection */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
            <h2 className="text-base font-semibold text-white">A. Release Selection</h2>
            {releases.length === 0 ? (
              <p className="mt-2 text-sm text-slate-400">No release packages available.</p>
            ) : (
              <div className="mt-3 space-y-2">
                {releases.map((rel) => {
                  const isSelected = rel.id === selectedReleaseId;
                  return (
                    <button
                      key={rel.id}
                      type="button"
                      disabled={!rel.eligible}
                      onClick={() => {
                        setSelectedReleaseId(rel.id);
                        setPreparedJob(null);
                      }}
                      className={`w-full rounded-lg border p-3.5 text-left transition ${
                        !rel.eligible
                          ? 'cursor-not-allowed border-slate-800/80 bg-slate-950/40 opacity-60'
                          : isSelected
                          ? 'border-indigo-500/60 bg-slate-900'
                          : 'border-slate-800 bg-slate-900/50 hover:border-slate-700'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="font-medium text-white">
                            {rel.project_title} — {rel.youtube_title || 'Untitled Release'}
                          </div>
                          <div className="mt-0.5 text-xs text-slate-400">
                            Version v{rel.version_number} • Approval: {rel.approved_by || 'Pending'} • Auth:{' '}
                            {rel.published_authorized_by || 'Missing'}
                          </div>
                        </div>
                        <span
                          className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                            rel.eligible
                              ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                              : 'border-slate-700 bg-slate-800 text-slate-400'
                          }`}
                        >
                          {rel.eligible ? 'Eligible' : rel.ineligible_reason || 'Ineligible'}
                        </span>
                      </div>
                      <div className="mt-1.5 text-[11px] text-slate-400">
                        Evidence: {rel.publication_evidence?.display_label || rel.status} (External:{' '}
                        {rel.publication_evidence?.verified_externally ? 'Yes' : 'No'})
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* B. YouTube Channel Selection */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
            <h2 className="text-base font-semibold text-white">B. YouTube Channel Selection</h2>
            {channels.length === 0 ? (
              <p className="mt-2 text-sm text-slate-400">
                No YouTube channel connections found. Connect a verified channel in Settings.
              </p>
            ) : (
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                {channels.map((ch) => {
                  const isConnected = ch.status === 'connected';
                  const isSelected = ch.id === selectedChannelId;
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      disabled={!isConnected}
                      onClick={() => setSelectedChannelId(ch.id)}
                      className={`rounded-lg border p-3.5 text-left transition ${
                        !isConnected
                          ? 'cursor-not-allowed border-slate-800 bg-slate-950/40 opacity-60'
                          : isSelected
                          ? 'border-indigo-500/60 bg-slate-900'
                          : 'border-slate-800 bg-slate-900/50 hover:border-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 font-medium text-white">
                          <Radio className="h-4 w-4 text-indigo-400" />
                          {ch.channel_title || ch.channel_id}
                        </span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            isConnected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'
                          }`}
                        >
                          {ch.status}
                        </span>
                      </div>
                      <div className="mt-1 text-xs text-slate-400">
                        ID: {ch.channel_id} • Owner #{ch.owner}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        Token: {ch.token_expired ? 'Expired' : 'Healthy'}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* C & D. Video Master & Thumbnail Selection */}
          {selectedRelease && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-5">
              <div>
                <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                  <Film className="h-4 w-4 text-indigo-400" />
                  C. Video Master Selection
                </h2>
                {selectedRelease.video_masters.length === 0 ? (
                  <p className="mt-2 text-sm text-rose-300">No validated video master found.</p>
                ) : (
                  <div className="mt-3 space-y-3">
                    {selectedRelease.video_masters.map((m) => (
                      <div key={m.path} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
                        <div className="flex items-center justify-between text-sm">
                          <span className="font-medium text-white">{m.label}</span>
                          <span className={m.exists ? 'text-emerald-300 text-xs' : 'text-rose-300 text-xs'}>
                            {m.exists ? 'Validated Master' : 'Missing on Disk'}
                          </span>
                        </div>
                        <div className="mt-1 text-xs text-slate-400">
                          Size: {formatBytes(m.size_bytes)} • Duration:{' '}
                          {String(m.metrics.duration_seconds ?? '—')}s • Resolution:{' '}
                          {String(m.metrics.resolution ?? '1920x1080')} • FPS:{' '}
                          {String(m.metrics.fps ?? '30')} • Codec: {String(m.metrics.codec ?? 'h264')}
                        </div>
                        {m.exists && (
                          <video
                            controls
                            preload="metadata"
                            src={m.stream_url}
                            className="mt-3 max-h-48 w-full rounded bg-black"
                          />
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div>
                <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                  <ImageIcon className="h-4 w-4 text-indigo-400" />
                  D. Thumbnail Selection
                </h2>
                <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
                  {selectedRelease.thumbnails.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      disabled={!t.validation_passed}
                      onClick={() => void handleSelectThumbnail(t.id)}
                      className={`rounded-lg border p-2 text-left transition ${
                        !t.validation_passed
                          ? 'cursor-not-allowed border-slate-800 opacity-50'
                          : t.is_selected
                          ? 'border-indigo-500 bg-indigo-500/10'
                          : 'border-slate-800 hover:border-slate-700'
                      }`}
                    >
                      <img
                        src={t.media_url}
                        alt={`Thumbnail ${t.id}`}
                        className="h-24 w-full rounded object-cover bg-slate-950"
                      />
                      <div className="mt-1.5 flex items-center justify-between text-[11px]">
                        <span className="text-slate-300">
                          {t.width}x{t.height}
                        </span>
                        <span className={t.validation_passed ? 'text-emerald-300' : 'text-rose-300'}>
                          {t.is_selected ? 'Selected' : t.validation_passed ? 'Valid' : 'Invalid'}
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            </section>
          )}

          {/* E. Metadata Review */}
          {selectedRelease && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-base font-semibold text-white">E. Metadata Review</h2>
                <span className="text-xs text-slate-400">
                  Category: Music (10) • Language: {selectedRelease.language} • AI Disclosure:{' '}
                  {selectedRelease.ai_disclosure_confirmed ? 'Confirmed' : 'Pending'}
                </span>
              </div>

              <div>
                <label className="block text-xs text-slate-300">
                  YouTube Title ({editTitle.length}/100)
                </label>
                <input
                  type="text"
                  maxLength={100}
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                />
              </div>

              <div>
                <label className="block text-xs text-slate-300">
                  Description ({editDescription.length}/5000)
                </label>
                <textarea
                  rows={4}
                  maxLength={5000}
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs text-slate-300">Tags (comma-separated)</label>
                  <input
                    type="text"
                    value={editTags}
                    onChange={(e) => setEditTags(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-300">Hashtags</label>
                  <input
                    type="text"
                    value={editHashtags}
                    onChange={(e) => setEditHashtags(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs text-slate-300">Pinned Comment Preview</label>
                <input
                  type="text"
                  value={editPinnedComment}
                  onChange={(e) => setEditPinnedComment(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                />
              </div>

              <button
                type="button"
                disabled={savingMeta}
                onClick={() => void handleSaveMetadata()}
                className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
              >
                {savingMeta ? 'Saving New Version...' : 'Save Metadata (Creates New Version)'}
              </button>
            </section>
          )}

          {/* F. Privacy & Scheduling */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <Calendar className="h-4 w-4 text-indigo-400" />
                F. Privacy & Scheduling (Simulation Metadata Only)
              </h2>
            </div>

            <div className="grid grid-cols-3 gap-2">
              {(['private', 'unlisted', 'public'] as const).map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => setVisibility(opt)}
                  className={`rounded-lg border py-2 text-xs font-medium capitalize ${
                    visibility === opt
                      ? 'border-indigo-500 bg-indigo-500/20 text-indigo-200'
                      : 'border-slate-800 bg-slate-950/60 text-slate-400'
                  }`}
                >
                  {opt}
                </button>
              ))}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="block text-xs text-slate-300">Optional Local Date & Time</label>
                <input
                  type="datetime-local"
                  value={scheduledLocal}
                  onChange={(e) => setScheduledLocal(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-300">Timezone</label>
                <select
                  value={timezoneName}
                  onChange={(e) => setTimezoneName(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
                >
                  {TIMEZONES.map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="text-xs text-slate-400">
              UTC Preview: <span className="text-slate-200">{schedulePreview.utcText}</span>
              {!schedulePreview.valid && (
                <span className="ml-2 text-rose-300">{schedulePreview.error}</span>
              )}
            </div>
          </section>
        </div>

        {/* Right Column: Backend Readiness Checklist & Two-Stage Controls */}
        <div className="space-y-6">
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-base font-semibold text-white">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                Backend Readiness Checklist
              </h2>
              <button
                type="button"
                disabled={!selectedRelease || checkingPreflight}
                onClick={() => void handleRunPreflight()}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
              >
                {checkingPreflight ? 'Checking...' : 'Run Preflight'}
              </button>
            </div>

            {checklist.length === 0 ? (
              <p className="text-xs text-slate-400">
                Click "Run Preflight" or "Stage 1: Prepare Release" to run authoritative backend validation.
              </p>
            ) : (
              <ul className="space-y-2">
                {checklist.map((item) => (
                  <li
                    key={item.key}
                    className="flex items-start justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-xs"
                  >
                    <div>
                      <div className="font-medium text-slate-200">{item.label}</div>
                      <div className="text-[11px] text-slate-400 break-all">{item.detail}</div>
                    </div>
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        item.status === 'PASS'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : item.status === 'WARNING'
                          ? 'bg-amber-500/20 text-amber-300'
                          : 'bg-rose-500/20 text-rose-300'
                      }`}
                    >
                      {item.status === 'PASS' && <CheckCircle2 className="h-3 w-3" />}
                      {item.status === 'WARNING' && <AlertTriangle className="h-3 w-3" />}
                      {item.status === 'FAIL' && <XCircle className="h-3 w-3" />}
                      {item.status}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            {preflightErrors.length > 0 && (
              <div className="rounded-lg border border-rose-500/30 bg-rose-950/30 p-3 text-xs text-rose-200">
                {preflightErrors.map((e) => (
                  <div key={e}>• {e}</div>
                ))}
              </div>
            )}

            {/* Stage 1: Prepare Release */}
            <button
              type="button"
              disabled={!selectedRelease || !selectedChannelId || preparing || !schedulePreview.valid}
              onClick={() => void handlePrepare()}
              className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {preparing ? 'Preparing...' : 'Stage 1: Prepare Release (PENDING_CONFIRMATION)'}
            </button>

            {/* Stage 2: Final Human Confirmation */}
            {preparedJob && (
              <div className="rounded-lg border border-indigo-500/40 bg-indigo-950/20 p-4 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-indigo-200">
                    Prepared Job #{preparedJob.id}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-slate-200">
                    <Clock className="h-3 w-3" />
                    {preparedJob.publishing_status}
                  </span>
                </div>

                {preparedJob.publishing_status === 'PENDING_CONFIRMATION' && (
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => setShowConfirmModal(true)}
                      className="flex-1 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
                    >
                      Stage 2: Final Human Confirmation
                    </button>
                    <button
                      type="button"
                      disabled={cancelling}
                      onClick={() => void handleCancel()}
                      className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs font-medium text-rose-200 hover:bg-rose-900/50"
                    >
                      Cancel
                    </button>
                  </div>
                )}

                <Link
                  to="/publishing-monitor"
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-300 hover:text-indigo-200"
                >
                  <UploadCloud className="h-3.5 w-3.5" />
                  Track in Publishing Monitor
                </Link>
              </div>
            )}
          </section>
        </div>
      </div>

      {/* Stage 2 Confirmation Modal */}
      {showConfirmModal && preparedJob && selectedRelease && (
        <div
          role="dialog"
          aria-modal="true"
          data-testid="stage2-confirm-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
        >
          <div className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-6 space-y-4">
            <h3 className="text-lg font-bold text-white">Stage 2 — Final Human Confirmation</h3>
            <div className="rounded-lg border border-amber-500/40 bg-amber-950/30 p-3 text-xs text-amber-200">
              SIMULATION — NO YOUTUBE UPLOAD. Confirming transitions Job #{preparedJob.id} to QUEUED and runs the local Celery simulation pipeline only.
            </div>

            <dl className="space-y-1.5 text-xs text-slate-300">
              <div className="flex justify-between">
                <dt className="text-slate-400">Project / Release</dt>
                <dd>{selectedRelease.project_title} (v{selectedRelease.version_number})</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Channel</dt>
                <dd>{selectedChannel?.channel_title || preparedJob.channel_name}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Privacy / Schedule</dt>
                <dd>{visibility} ({schedulePreview.utcText})</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-400">Idempotency Key</dt>
                <dd className="font-mono text-[10px]">{preparedJob.idempotency_key?.slice(0, 16)}...</dd>
              </div>
            </dl>

            <div>
              <label className="block text-xs text-slate-300">Confirmation Note (optional)</label>
              <input
                type="text"
                value={confirmationNote}
                onChange={(e) => setConfirmationNote(e.target.value)}
                placeholder="Operator sign-off note"
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
              />
            </div>

            <div className="flex justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setShowConfirmModal(false)}
                className="rounded-lg border border-slate-700 px-4 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
              >
                Close
              </button>
              <button
                type="button"
                disabled={confirming}
                onClick={() => void handleConfirm()}
                className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {confirming ? 'Confirming...' : 'Confirm & Queue Simulation'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
