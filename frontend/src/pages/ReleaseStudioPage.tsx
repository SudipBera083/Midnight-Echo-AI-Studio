import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Disc3,
  Film,
  History,
  Image as ImageIcon,
  Lock,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UploadCloud,
} from 'lucide-react';
import { studioApi } from '../api/client';
import { YouTubeChannelConnectionsSection } from '../components/YouTubeChannelConnectionsSection';
import type {
  ProductionProject,
  YouTubeReleasePackage,
} from '../types/studio';
import { resolveReleaseDisplay } from '../utils/releaseStatus';

export const ReleaseStudioPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [pkg, setPkg] = useState<YouTubeReleasePackage | null>(null);
  const [missingPackage, setMissingPackage] = useState(false);

  const [youtubeTitle, setYoutubeTitle] = useState('');
  const [description, setDescription] = useState('');
  const [tagsText, setTagsText] = useState('');
  const [hashtagsText, setHashtagsText] = useState('');
  const [pinnedComment, setPinnedComment] = useState('');
  const [communityPost, setCommunityPost] = useState('');
  const [shortsTitle, setShortsTitle] = useState('');
  const [shortsDescription, setShortsDescription] = useState('');
  const [thumbnailPrompt, setThumbnailPrompt] = useState('');
  const [thumbConceptName, setThumbConceptName] = useState('Golden Sunrise Solitude');
  const [thumbOverlayText, setThumbOverlayText] = useState('');

  const [disclosureRequired, setDisclosureRequired] = useState(true);
  const [disclosureText, setDisclosureText] = useState('');
  const [approvalNotes, setApprovalNotes] = useState('');
  const [activeHistoryTab, setActiveHistoryTab] = useState<'versions' | 'audit'>('versions');

  const [busy, setBusy] = useState(false);
  const [approving, setApproving] = useState(false);
  const [showApprovalModal, setShowApprovalModal] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const syncForm = useCallback((release: YouTubeReleasePackage | null) => {
    setPkg(release);
    if (!release) {
      setYoutubeTitle('');
      setDescription('');
      setTagsText('');
      setHashtagsText('');
      setPinnedComment('');
      setCommunityPost('');
      setShortsTitle('');
      setShortsDescription('');
      setThumbnailPrompt('');
      setThumbOverlayText('');
      setDisclosureRequired(true);
      setDisclosureText('');
      setApprovalNotes('');
      return;
    }
    setYoutubeTitle(release.youtube_title || '');
    setDescription(release.description || '');
    setTagsText((release.tags ?? []).join(', '));
    setHashtagsText((release.hashtags ?? []).join(' '));
    setPinnedComment(release.pinned_comment || '');
    setCommunityPost(release.community_post || '');
    setShortsTitle(release.shorts_title || '');
    setShortsDescription(release.shorts_description || '');
    setThumbnailPrompt(release.thumbnail_prompt || '');
    setThumbOverlayText(release.youtube_title || release.project_summary?.title || '');
    setDisclosureRequired(release.ai_disclosure_required);
    setDisclosureText(release.ai_disclosure_text || '');
    setApprovalNotes(release.approval_notes || '');
  }, []);

  const loadData = useCallback(
    async (projId?: number) => {
      setError('');
      try {
        const projs = await studioApi.listProjects();
        setProjects(projs);
        const preferred = projs.find((p) => p.id === 18) ?? projs[0];
        const activeId = projId ?? (selectedProjectId ? Number(selectedProjectId) : preferred?.id);
        if (!projId && activeId && selectedProjectId === '') {
          setSelectedProjectId(activeId);
        }
        if (!activeId) return;

        try {
          const release = await studioApi.getReleasePackage(activeId);
          setMissingPackage(false);
          syncForm(release);
        } catch (err) {
          const msg = err instanceof Error ? err.message : '';
          if (msg.toLowerCase().includes('not created yet') || msg.includes('404')) {
            setMissingPackage(true);
            syncForm(null);
          } else {
            throw err;
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load Release Studio');
      }
    },
    [selectedProjectId, syncForm]
  );

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const runAction = async (fn: () => Promise<void>, successMessage?: string) => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await fn();
      if (successMessage) setNotice(successMessage);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Operation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleCreatePackage = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const created = await studioApi.createReleasePackage(Number(selectedProjectId));
      setMissingPackage(false);
      syncForm(created);
    }, 'Release package created and masters resolved.');

  const handleRefreshAssets = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.refreshReleaseAssets(Number(selectedProjectId));
      syncForm(updated);
    }, 'Project audio/video masters refreshed.');

  const handleGenerateCreative = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.generateReleaseCreative(Number(selectedProjectId), true);
      syncForm(updated);
    }, 'AI Creative Engine generated release metadata and saved a new version.');

  const handleSaveMetadata = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.updateReleaseMetadata(Number(selectedProjectId), {
        youtube_title: youtubeTitle,
        description,
        tags: tagsText
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
        hashtags: hashtagsText
          .split(/\s+/)
          .map((h) => h.trim())
          .filter(Boolean),
        pinned_comment: pinnedComment,
        community_post: communityPost,
        shorts_title: shortsTitle,
        shorts_description: shortsDescription,
        thumbnail_prompt: thumbnailPrompt,
      });
      syncForm(updated);
    }, 'Metadata saved as a new revision.');

  const handleGenerateThumbnail = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.generateReleaseThumbnail(Number(selectedProjectId), {
        concept_name: thumbConceptName,
        prompt: thumbnailPrompt,
        overlay_text: thumbOverlayText,
      });
      syncForm(updated);
    }, '1280x720 16:9 thumbnail generated and validated.');

  const handleSelectThumbnail = (thumbId: number) =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.selectReleaseThumbnail(Number(selectedProjectId), thumbId);
      syncForm(updated);
    }, `Thumbnail #${thumbId} selected.`);

  const handleConfirmDisclosure = (confirmed: boolean) =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.confirmReleaseDisclosure(Number(selectedProjectId), {
        confirmed,
        ai_disclosure_required: disclosureRequired,
        ai_disclosure_text: disclosureText,
      });
      syncForm(updated);
    }, confirmed ? 'AI disclosure confirmed.' : 'AI disclosure marked unconfirmed.');

  const handleTransitionStatus = (target: 'draft' | 'ready_for_review' | 'approved') =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.transitionReleaseStatus(Number(selectedProjectId), {
        status: target,
        notes: approvalNotes,
      });
      syncForm(updated);
    }, `Release status updated to ${target.replace(/_/g, ' ')}.`);

  const handleConfirmApproval = async () => {
    if (!selectedProjectId || approving) return;
    setApproving(true);
    setError('');
    setNotice('');
    try {
      const updated = await studioApi.transitionReleaseStatus(Number(selectedProjectId), {
        status: 'approved',
        notes: approvalNotes,
      });
      syncForm(updated);
      setShowApprovalModal(false);
      setNotice(
        `Release package approved by ${updated.approved_by || 'operator'}. Publish authorization remains a separate step.`
      );
    } catch (err) {
      setShowApprovalModal(false);
      const msg = err instanceof Error ? err.message : 'Approval request failed.';
      setError(msg);
      // Retrieve current package status before offering another attempt (never auto-retry approval).
      try {
        const latest = await studioApi.getReleasePackage(Number(selectedProjectId));
        syncForm(latest);
      } catch {
        // Keep original error message visible
      }
    } finally {
      setApproving(false);
    }
  };

  const handleAuthorizePublish = () =>
    runAction(async () => {
      if (!selectedProjectId) return;
      const updated = await studioApi.authorizeReleasePublish(Number(selectedProjectId));
      syncForm(updated);
    }, 'Publish authorization recorded. No automatic YouTube upload was performed.');

  const selectedProject = projects.find((p) => p.id === Number(selectedProjectId));
  const releaseDisplay = pkg ? resolveReleaseDisplay(pkg.status, pkg.publication_evidence) : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-widest text-purple-400">
            Phase E.7.43 · YouTube Release Studio
          </p>
          <h1 className="text-2xl font-bold text-white mt-1">YouTube Release Studio</h1>
          <p className="text-sm text-slate-400 mt-1">
            Transform completed music-production projects into publication-ready YouTube release packages.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <select
            aria-label="Select project"
            value={selectedProjectId}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : '')}
            className="rounded-lg bg-[#111420] border border-slate-700 px-3 py-2 text-sm text-slate-100"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                #{p.id} · {p.title}
              </option>
            ))}
          </select>

          {pkg && (
            <button
              onClick={handleRefreshAssets}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-2 text-sm font-medium text-slate-200 disabled:opacity-50"
            >
              <RefreshCw className="h-4 w-4" />
              Refresh Masters
            </button>
          )}
        </div>
      </div>

      {/* Safety Notice */}
      <div className="rounded-xl border border-blue-500/30 bg-blue-500/10 px-4 py-3 flex items-start gap-3 text-sm text-blue-200">
        <Lock className="h-4 w-4 mt-0.5 shrink-0 text-blue-400" />
        <div>
          <span className="font-semibold">Human-Gated Release Safety:</span> Generating or approving a release
          package never triggers automatic YouTube uploads, scheduling, or public API write operations.
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {missingPackage && selectedProject && (
        <div className="rounded-xl border border-slate-800 bg-[#111420] p-6 text-center space-y-4">
          <h2 className="text-lg font-semibold text-white">
            No Release Package Yet for #{selectedProject.id} · {selectedProject.title}
          </h2>
          <p className="text-sm text-slate-400 max-w-xl mx-auto">
            Create a non-destructive release package to link the approved audio master, best validated video
            master, and start metadata and thumbnail preparation.
          </p>
          <button
            onClick={handleCreatePackage}
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:from-purple-500 hover:to-blue-500 px-5 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            Create YouTube Release Package
          </button>
        </div>
      )}

      {pkg && (
        <>
          {/* 6-Stage Release Workflow Stepper & Status Banner */}
          <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
              {[
                {
                  step: '1. Creative Prep',
                  done: Boolean(pkg.youtube_title && pkg.description),
                  tip: 'Title, description, tags, Shorts & community copy.',
                },
                {
                  step: '2. Asset Validation',
                  done: Boolean(pkg.audio_master?.validation_passed && pkg.video_master_path && pkg.selected_thumbnail_detail?.validation_passed),
                  tip: 'Approved audio master, validated 16:9 video master, and 1280x720 thumbnail.',
                },
                {
                  step: '3. Release Readiness',
                  done: pkg.readiness_score >= 100 && pkg.missing_requirements.length === 0,
                  tip: 'All 7 checklist requirements and AI-content disclosure confirmed.',
                },
                {
                  step: '4. Human Approval',
                  done:
                    pkg.status === 'approved' ||
                    pkg.status === 'publish_authorized' ||
                    pkg.status === 'uploading' ||
                    pkg.status === 'published',
                  tip: 'Explicit operator sign-off recorded with username and timestamp.',
                },
                {
                  step: '5. Publish Auth',
                  done:
                    pkg.status === 'publish_authorized' ||
                    pkg.status === 'uploading' ||
                    pkg.status === 'published',
                  tip: 'Separate operator authorization gate before any external release.',
                },
                {
                  step: '6. Publishing',
                  done: Boolean(releaseDisplay?.verifiedExternally),
                  tip: 'Verified external YouTube publication (requires YouTubeVideo ID + timestamp).',
                },
              ].map((stage) => (
                <div
                  key={stage.step}
                  title={stage.tip}
                  className={`rounded-lg border px-3 py-2 text-xs ${
                    stage.done
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
                      : 'border-slate-800 bg-[#0b0d14] text-slate-400'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1 font-semibold">
                    <span>{stage.step}</span>
                    {stage.done && <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />}
                  </div>
                </div>
              ))}
            </div>

            {pkg.readiness_score >= 100 &&
              pkg.missing_requirements.length === 0 &&
              (pkg.status === 'draft' || pkg.status === 'ready_for_review') && (
                <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                  <div>
                    <p className="text-sm font-bold text-emerald-300">READY FOR HUMAN APPROVAL</p>
                    <p className="text-xs text-emerald-200/80">
                      100/100 checklist complete: audio/video masters, 1280×720 thumbnail, metadata, and AI disclosure verified.
                    </p>
                  </div>
                  <button
                    onClick={() => setShowApprovalModal(true)}
                    disabled={busy || approving}
                    className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50 shrink-0"
                  >
                    <ShieldCheck className="h-4 w-4" />
                    Approve Release Package
                  </button>
                </div>
              )}

            {pkg.status === 'approved' && (
              <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div>
                  <p className="text-sm font-bold text-emerald-300">APPROVED</p>
                  <p className="text-xs text-emerald-200/90">
                    Approved by <span className="font-semibold">{pkg.approved_by || 'operator'}</span>
                    {pkg.approved_at ? ` at ${new Date(pkg.approved_at).toLocaleString()}` : ''}. Publish authorization remains separate; no automatic upload or scheduling occurs.
                  </p>
                </div>
                <button
                  onClick={handleAuthorizePublish}
                  disabled={busy || approving || pkg.missing_requirements.length > 0}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 hover:bg-purple-500 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50 shrink-0"
                >
                  <UploadCloud className="h-4 w-4" />
                  Authorize Publish
                </button>
              </div>
            )}

            {releaseDisplay &&
              (pkg.status === 'publish_authorized' ||
                pkg.status === 'uploading' ||
                pkg.status === 'published' ||
                pkg.status === 'publication_unknown') && (
                <div className={`rounded-lg border px-4 py-3 space-y-1 ${releaseDisplay.badgeClass}`}>
                  <p className="text-sm font-bold">{releaseDisplay.label}</p>
                  <p className="text-xs opacity-90">
                    {releaseDisplay.verifiedExternally && pkg.publication_evidence
                      ? `YouTube Video ID: ${pkg.publication_evidence.youtube_video_id} · Published at ${new Date(
                          pkg.publication_evidence.published_at || ''
                        ).toLocaleString()}`
                      : pkg.published_authorized_by
                      ? `Authorized by ${pkg.published_authorized_by}${
                          pkg.published_authorized_at
                            ? ` at ${new Date(pkg.published_authorized_at).toLocaleString()}`
                            : ''
                        }. No external YouTube upload has been executed or verified.`
                      : 'External publication evidence could not be verified.'}
                  </p>
                </div>
              )}
          </div>

          {/* Overview + Readiness */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="lg:col-span-2 rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2.5">
                    <h2 className="text-lg font-semibold text-white">
                      #{pkg.project_summary.id} · {pkg.project_summary.title}
                    </h2>
                    {releaseDisplay && (
                      <span
                        className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${releaseDisplay.badgeClass}`}
                      >
                        {releaseDisplay.label}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-slate-400 mt-1">
                    {pkg.project_summary.target_genre} · {pkg.project_summary.language} · Revision v
                    {pkg.version_number}
                  </p>
                </div>

                <button
                  onClick={handleGenerateCreative}
                  disabled={busy}
                  className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:from-purple-500 hover:to-blue-500 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50"
                >
                  <Sparkles className="h-4 w-4" />
                  Generate AI Creative Package
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2">
                <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-4 space-y-1.5">
                  <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-purple-400">
                    <Disc3 className="h-4 w-4" />
                    Audio Master
                  </div>
                  {pkg.audio_master ? (
                    <>
                      <p className="text-sm font-medium text-white">
                        MusicGeneration #{pkg.audio_master.id} (v{pkg.audio_master.version_number})
                      </p>
                      <p className="text-xs text-slate-400">
                        Approved: {pkg.audio_master.is_approved ? 'Yes' : 'No'} · AudioValidation{' '}
                        {pkg.audio_master.validation_id ? `#${pkg.audio_master.validation_id}` : 'None'} (
                        {pkg.audio_master.validation_passed ? 'Passed' : 'Not Passed'})
                      </p>
                    </>
                  ) : (
                    <p className="text-xs text-amber-300">No approved audio master resolved.</p>
                  )}
                </div>

                <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-4 space-y-1.5">
                  <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-blue-400">
                    <Film className="h-4 w-4" />
                    Video Master
                  </div>
                  {pkg.video_master_path ? (
                    <>
                      <p className="text-sm font-medium text-white">{pkg.video_master_label || 'Video Master'}</p>
                      <p className="text-xs text-slate-400 truncate" title={pkg.video_master_path}>
                        {pkg.video_master_path}
                      </p>
                      <p className="text-xs text-slate-500">
                        Storyboard #{pkg.storyboard ?? '—'} · Resolution:{' '}
                        {String(pkg.video_master_metrics?.resolution ?? '—')} · Duration:{' '}
                        {String(pkg.video_master_metrics?.duration_seconds ?? '—')}s
                      </p>
                    </>
                  ) : (
                    <p className="text-xs text-amber-300">No validated video master resolved yet.</p>
                  )}
                </div>
              </div>
            </div>

            {/* Readiness Score & Missing Warnings */}
            <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold text-white">Release Readiness</span>
                <span className="text-2xl font-bold text-purple-400">{Math.round(pkg.readiness_score)}%</span>
              </div>
              <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-purple-500 to-emerald-500 transition-all"
                  style={{ width: `${Math.min(100, Math.max(0, pkg.readiness_score))}%` }}
                />
              </div>

              <div className="space-y-1.5">
                {pkg.checklist.map((item) => (
                  <div key={item.key} className="flex items-center gap-2 text-xs">
                    {item.passed ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                    )}
                    <span className={item.passed ? 'text-slate-300' : 'text-amber-200'}>{item.label}</span>
                  </div>
                ))}
              </div>

              {pkg.missing_requirements.length > 0 && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 space-y-1">
                  <p className="font-semibold">Missing Requirements ({pkg.missing_requirements.length})</p>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {pkg.missing_requirements.map((m) => (
                      <li key={m}>{m}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </div>

          {/* Metadata + Shorts/Community */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-semibold text-white">YouTube Metadata</h3>
                <button
                  onClick={handleSaveMetadata}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  Save Revision
                </button>
              </div>

              {pkg.title_options.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium text-slate-400">Creative Director Title Options</p>
                  <div className="space-y-1.5">
                    {pkg.title_options.map((opt, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setYoutubeTitle(opt.title)}
                        className={`w-full text-left rounded-lg border px-3 py-2 text-xs transition ${
                          youtubeTitle === opt.title
                            ? 'border-purple-500/60 bg-purple-500/15 text-white'
                            : 'border-slate-800 bg-[#0b0d14] text-slate-300 hover:border-slate-700'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium">{opt.title}</span>
                          {opt.recommended && (
                            <span className="rounded bg-purple-500/20 px-1.5 py-0.5 text-[10px] text-purple-300">
                              Recommended
                            </span>
                          )}
                        </div>
                        <span className="text-[11px] text-slate-500">
                          {opt.angle} · Score {opt.score}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">
                  YouTube Title ({youtubeTitle.length}/100)
                </label>
                <input
                  value={youtubeTitle}
                  maxLength={100}
                  onChange={(e) => setYoutubeTitle(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Description</label>
                <textarea
                  rows={6}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1">
                    Tags (comma-separated)
                  </label>
                  <input
                    value={tagsText}
                    onChange={(e) => setTagsText(e.target.value)}
                    className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1">
                    Hashtags (space-separated)
                  </label>
                  <input
                    value={hashtagsText}
                    onChange={(e) => setHashtagsText(e.target.value)}
                    className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Pinned Comment</label>
                <textarea
                  rows={2}
                  value={pinnedComment}
                  onChange={(e) => setPinnedComment(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>
            </div>

            {/* Shorts, Community & AI Disclosure */}
            <div className="space-y-5">
              <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-3">
                <h3 className="text-base font-semibold text-white">Shorts & Community Content</h3>
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1">Shorts Title</label>
                  <input
                    value={shortsTitle}
                    maxLength={100}
                    onChange={(e) => setShortsTitle(e.target.value)}
                    className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1">Shorts Description</label>
                  <textarea
                    rows={2}
                    value={shortsDescription}
                    onChange={(e) => setShortsDescription(e.target.value)}
                    className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-400 mb-1">
                    Community Teaser Post
                  </label>
                  <textarea
                    rows={3}
                    value={communityPost}
                    onChange={(e) => setCommunityPost(e.target.value)}
                    className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-base font-semibold text-white">AI-Content Disclosure</h3>
                  <span
                    className={`text-xs font-semibold ${
                      pkg.ai_disclosure_confirmed ? 'text-emerald-400' : 'text-amber-300'
                    }`}
                  >
                    {pkg.ai_disclosure_confirmed ? 'Confirmed' : 'Pending Confirmation'}
                  </span>
                </div>
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={disclosureRequired}
                    onChange={(e) => setDisclosureRequired(e.target.checked)}
                    className="rounded border-slate-600"
                  />
                  Altered or synthetic AI content disclosure required
                </label>
                <textarea
                  rows={2}
                  value={disclosureText}
                  onChange={(e) => setDisclosureText(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-slate-200"
                />
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <button
                    onClick={() => handleConfirmDisclosure(true)}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Confirm AI Disclosure
                  </button>
                  {pkg.ai_disclosure_confirmed_by && (
                    <span className="text-[11px] text-slate-400">
                      Confirmed by {pkg.ai_disclosure_confirmed_by}
                    </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Thumbnail Studio */}
          <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-white flex items-center gap-2">
                  <ImageIcon className="h-4 w-4 text-purple-400" />
                  Thumbnail Studio (1280×720 · 16:9)
                </h3>
                <p className="text-xs text-slate-400">
                  Reuses GeminiImageProvider & ThumbnailValidationAgent with readability & contrast checks.
                </p>
              </div>
              <button
                onClick={handleGenerateThumbnail}
                disabled={busy}
                className="inline-flex items-center gap-2 rounded-lg bg-purple-600 hover:bg-purple-500 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Generate 1280×720 Thumbnail
              </button>
            </div>

            {pkg.thumbnail_concepts.length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {pkg.thumbnail_concepts.map((c, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => {
                      setThumbConceptName(c.concept_name);
                      setThumbOverlayText(c.overlay_text);
                      setThumbnailPrompt(c.prompt);
                    }}
                    className="text-left rounded-lg border border-slate-800 bg-[#0b0d14] p-3 hover:border-purple-500/50 transition"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-white">{c.concept_name}</span>
                      {c.recommended && (
                        <span className="rounded bg-purple-500/20 px-1.5 py-0.5 text-[10px] text-purple-300">
                          Recommended
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-slate-400 mt-1 line-clamp-2">{c.prompt}</p>
                  </button>
                ))}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Concept Name</label>
                <input
                  value={thumbConceptName}
                  onChange={(e) => setThumbConceptName(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Overlay Text</label>
                <input
                  value={thumbOverlayText}
                  onChange={(e) => setThumbOverlayText(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-white"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Thumbnail Prompt</label>
              <textarea
                rows={2}
                value={thumbnailPrompt}
                onChange={(e) => setThumbnailPrompt(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-white"
              />
            </div>

            {pkg.available_thumbnails.length > 0 ? (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2">
                {pkg.available_thumbnails.map((th) => {
                  const isSelected = pkg.selected_thumbnail === th.id;
                  return (
                    <div
                      key={th.id}
                      className={`rounded-lg border overflow-hidden bg-[#0b0d14] ${
                        isSelected ? 'border-purple-500' : 'border-slate-800'
                      }`}
                    >
                      <div className="aspect-video bg-slate-900 relative">
                        <img
                          src={th.media_url}
                          alt={th.concept_name}
                          className="w-full h-full object-cover"
                        />
                      </div>
                      <div className="p-3 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold text-white">
                            v{th.version_number} · {th.width}×{th.height}
                          </span>
                          <span
                            className={
                              th.validation_passed ? 'text-emerald-400 font-medium' : 'text-amber-300'
                            }
                          >
                            {th.validation_passed ? 'Validated' : 'Unvalidated'}
                          </span>
                        </div>
                        <button
                          onClick={() => handleSelectThumbnail(th.id)}
                          disabled={busy || isSelected}
                          className="w-full rounded-md bg-slate-800 hover:bg-slate-700 disabled:opacity-50 py-1.5 text-xs font-medium text-white"
                        >
                          {isSelected ? 'Selected Thumbnail' : 'Select Thumbnail'}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="text-xs text-slate-500">No thumbnails generated for this project yet.</p>
            )}
          </div>

          {/* Approval & History */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
              <h3 className="text-base font-semibold text-white flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-purple-400" />
                Approval & Publication Gate
              </h3>
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Approval Notes</label>
                <textarea
                  rows={2}
                  value={approvalNotes}
                  onChange={(e) => setApprovalNotes(e.target.value)}
                  placeholder="Optional reviewer notes..."
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-xs text-white"
                />
              </div>

              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => handleTransitionStatus('ready_for_review')}
                  disabled={busy}
                  className="rounded-lg bg-amber-600/80 hover:bg-amber-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                >
                  Mark Ready for Review
                </button>
                <button
                  onClick={() => handleTransitionStatus('draft')}
                  disabled={busy}
                  className="rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-2 text-xs font-semibold text-slate-200 disabled:opacity-50"
                >
                  Return to Draft
                </button>
                <button
                  onClick={() => setShowApprovalModal(true)}
                  disabled={
                    busy ||
                    approving ||
                    pkg.missing_requirements.length > 0 ||
                    pkg.status === 'approved' ||
                    pkg.status === 'publish_authorized' ||
                    pkg.status === 'uploading' ||
                    pkg.status === 'published'
                  }
                  className="rounded-lg bg-emerald-600 hover:bg-emerald-500 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                >
                  {approving ? 'Approving...' : 'Approve Release Package'}
                </button>
                <button
                  onClick={handleAuthorizePublish}
                  disabled={busy || pkg.status !== 'approved' || pkg.missing_requirements.length > 0}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 hover:bg-purple-500 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                >
                  <UploadCloud className="h-3.5 w-3.5" />
                  Authorize Publish
                </button>
              </div>

              <div className="text-xs text-slate-400 space-y-1 pt-1">
                {pkg.approved_by && (
                  <p>
                    Approved by <span className="text-emerald-300 font-medium">{pkg.approved_by}</span> at{' '}
                    {pkg.approved_at ? new Date(pkg.approved_at).toLocaleString() : '—'}
                  </p>
                )}
                {pkg.published_authorized_by && (
                  <p>
                    Publish authorized by{' '}
                    <span className="text-purple-300 font-medium">{pkg.published_authorized_by}</span> at{' '}
                    {pkg.published_authorized_at
                      ? new Date(pkg.published_authorized_at).toLocaleString()
                      : '—'}
                  </p>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-semibold text-white flex items-center gap-2">
                  <History className="h-4 w-4 text-purple-400" />
                  Revision & Approval History
                </h3>
                <div className="flex gap-1 rounded-lg bg-[#0b0d14] p-1 border border-slate-800">
                  <button
                    onClick={() => setActiveHistoryTab('versions')}
                    className={`rounded px-2.5 py-1 text-xs font-medium ${
                      activeHistoryTab === 'versions' ? 'bg-purple-600 text-white' : 'text-slate-400'
                    }`}
                  >
                    Versions ({pkg.versions.length})
                  </button>
                  <button
                    onClick={() => setActiveHistoryTab('audit')}
                    className={`rounded px-2.5 py-1 text-xs font-medium ${
                      activeHistoryTab === 'audit' ? 'bg-purple-600 text-white' : 'text-slate-400'
                    }`}
                  >
                    Audit Trail ({pkg.audit_logs.length})
                  </button>
                </div>
              </div>

              <div className="max-h-56 overflow-y-auto space-y-2 pr-1">
                {activeHistoryTab === 'versions'
                  ? pkg.versions.map((v) => (
                      <div key={v.id} className="rounded-lg border border-slate-800 bg-[#0b0d14] p-2.5 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-white">
                            v{v.version_number} · {v.source}
                          </span>
                          <span className="text-slate-500 flex items-center gap-1">
                            <Clock className="h-3 w-3" />
                            {new Date(v.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="text-slate-400 mt-0.5">
                          {v.change_note || 'Snapshot recorded'} · by {v.created_by || 'system'}
                        </p>
                      </div>
                    ))
                  : pkg.audit_logs.map((a) => (
                      <div key={a.id} className="rounded-lg border border-slate-800 bg-[#0b0d14] p-2.5 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-purple-300">{a.action}</span>
                          <span className="text-slate-500">{new Date(a.created_at).toLocaleString()}</span>
                        </div>
                        <p className="text-slate-400 mt-0.5">Actor: {a.actor || 'system'}</p>
                      </div>
                    ))}
              </div>
            </div>
          </div>
        </>
      )}

      <YouTubeChannelConnectionsSection />

      {showApprovalModal && pkg && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="approve-dialog-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
        >
          <div className="w-full max-w-md rounded-xl border border-slate-700 bg-[#111420] p-6 space-y-4 shadow-2xl">
            <h2 id="approve-dialog-title" className="text-lg font-bold text-white">
              Confirm Human Release Approval
            </h2>
            <p className="text-sm text-slate-300">
              Approving <span className="font-semibold text-white">#{pkg.project_summary.id} · {pkg.project_summary.title}</span> changes
              the release package status to <span className="font-semibold text-emerald-300">approved</span> and records your operator
              identity and timestamp.
            </p>
            <p className="text-xs text-slate-400">
              This does not upload, schedule, or publish anything to YouTube. Publish authorization remains a separate explicit action.
            </p>
            <div className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setShowApprovalModal(false)}
                disabled={approving}
                className="rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 px-4 py-2 text-xs font-semibold text-slate-200 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmApproval}
                disabled={approving}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
              >
                <ShieldCheck className="h-4 w-4" />
                {approving ? 'Approving...' : 'Confirm Approval'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
