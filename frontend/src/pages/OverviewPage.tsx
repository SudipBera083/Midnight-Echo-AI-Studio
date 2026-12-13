import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, ArrowRight, HeartPulse, Plus, RefreshCw, Search } from 'lucide-react';
import { studioApi } from '../api/client';
import { PipelineCard } from '../components/PipelineCard';
import type {
  CommandCenterActivityItem,
  CommandCenterApprovals,
  CommandCenterAssets,
  CommandCenterProjectItem,
  CommandCenterSummary,
  GeminiWorkspaceState,
} from '../types/studio';

export const OverviewPage: React.FC = () => {
  const [summary, setSummary] = useState<CommandCenterSummary | null>(null);
  const [projects, setProjects] = useState<CommandCenterProjectItem[]>([]);
  const [projectsTotal, setProjectsTotal] = useState(0);
  const [approvals, setApprovals] = useState<CommandCenterApprovals | null>(null);
  const [assets, setAssets] = useState<CommandCenterAssets | null>(null);
  const [activity, setActivity] = useState<CommandCenterActivityItem[]>([]);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('-created_at');
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState<number | null>(null);

  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState('');
  const [language, setLanguage] = useState('English');
  const [genre, setGenre] = useState('Ambient Lo-Fi');
  const [brief, setBrief] = useState('');

  const [geminiProjectId, setGeminiProjectId] = useState<number | null>(null);
  const [geminiWs, setGeminiWs] = useState<GeminiWorkspaceState | null>(null);
  const [promptType, setPromptType] = useState('lyrics');
  const [promptExtra, setPromptExtra] = useState('');
  const [copiedPromptId, setCopiedPromptId] = useState<string | null>(null);
  const [importType, setImportType] = useState('audio');
  const [importText, setImportText] = useState('');
  const [importFile, setImportFile] = useState<File | null>(null);
  const [geminiBusy, setGeminiBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [sum, projs, app, ast, act] = await Promise.all([
        studioApi.getCommandCenterSummary(),
        studioApi.getCommandCenterProjects({
          search: search || undefined,
          status: statusFilter || undefined,
          sort: sortBy,
          page,
        }),
        studioApi.getCommandCenterApprovals(),
        studioApi.getCommandCenterAssets(),
        studioApi.getCommandCenterActivity(),
      ]);
      setSummary(sum);
      setProjects(projs.results);
      setProjectsTotal(projs.total);
      setApprovals(app);
      setAssets(ast);
      setActivity(act);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load command center');
    } finally {
      setLoading(false);
    }
  }, [page, search, sortBy, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!geminiProjectId && projects.length > 0) {
      setGeminiProjectId(projects[0].id);
    }
  }, [geminiProjectId, projects]);

  const loadGeminiWorkspace = useCallback(async (pid: number) => {
    try {
      const ws = await studioApi.getGeminiWorkspace(pid);
      setGeminiWs(ws);
    } catch {
      setGeminiWs(null);
    }
  }, []);

  useEffect(() => {
    if (geminiProjectId) {
      void loadGeminiWorkspace(geminiProjectId);
    }
  }, [geminiProjectId, loadGeminiWorkspace]);

  const handleGeneratePrompt = async () => {
    if (!geminiProjectId) return;
    setGeminiBusy(true);
    setError('');
    try {
      await studioApi.generateGeminiPrompt(geminiProjectId, {
        prompt_type: promptType,
        extra_instructions: promptExtra,
      });
      setPromptExtra('');
      await loadGeminiWorkspace(geminiProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to generate Gemini prompt');
    } finally {
      setGeminiBusy(false);
    }
  };

  const handleCopyPrompt = async (promptId: string, promptText: string) => {
    if (!geminiProjectId) return;
    try {
      await navigator.clipboard.writeText(promptText);
      setCopiedPromptId(promptId);
      await studioApi.markGeminiPromptCopied(geminiProjectId, promptId);
      await loadGeminiWorkspace(geminiProjectId);
    } catch {
      setCopiedPromptId(promptId);
    }
  };

  const handleImportGeminiAsset = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!geminiProjectId) return;
    setGeminiBusy(true);
    setError('');
    try {
      const fd = new FormData();
      fd.append('asset_type', importType);
      if (importFile) fd.append('file', importFile);
      if (importText.trim()) fd.append('text_content', importText.trim());
      await studioApi.importGeminiAsset(geminiProjectId, fd);
      setImportText('');
      setImportFile(null);
      await loadGeminiWorkspace(geminiProjectId);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to import Gemini asset');
    } finally {
      setGeminiBusy(false);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    try {
      await studioApi.createProject({
        title: title.trim(),
        language,
        target_genre: genre,
        creative_brief: brief,
      });
      setTitle('');
      setBrief('');
      setShowCreate(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create project');
    }
  };

  const handleAction = async (
    id: number,
    action: 'pause' | 'resume' | 'retry' | 'cancel' | 'approve'
  ) => {
    setBusyId(id);
    setError('');
    try {
      await studioApi.projectAction(id, action);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusyId(null);
    }
  };

  const exec = summary?.executive;
  const statCards = [
    { label: 'Total Projects', value: exec?.total_projects ?? 0, accent: 'text-white' },
    { label: 'Active', value: exec?.active_projects ?? 0, accent: 'text-purple-400' },
    { label: 'Completed', value: exec?.completed_projects ?? 0, accent: 'text-emerald-400' },
    { label: 'Failed', value: exec?.failed_projects ?? 0, accent: 'text-rose-400' },
    { label: 'Waiting Approval', value: exec?.waiting_for_user_projects ?? 0, accent: 'text-amber-400' },
    { label: 'Paused', value: exec?.paused_projects ?? 0, accent: 'text-slate-300' },
    { label: 'Songs Generated', value: exec?.songs_generated ?? 0, accent: 'text-blue-400' },
    { label: 'Audio Validated', value: exec?.audio_validations_completed ?? 0, accent: 'text-cyan-400' },
    { label: 'Videos Generated', value: exec?.videos_generated ?? 0, accent: 'text-indigo-400' },
    { label: 'Thumbnails', value: exec?.thumbnails_generated ?? 0, accent: 'text-fuchsia-400' },
    { label: 'Scheduled Uploads', value: exec?.scheduled_uploads ?? 0, accent: 'text-sky-400' },
    { label: 'Published Videos', value: exec?.published_videos ?? 0, accent: 'text-emerald-300' },
  ];

  const fmtNullable = (v: number | null | undefined, suffix = '') =>
    v === null || v === undefined ? '—' : `${v.toLocaleString()}${suffix}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">
            Production Command Center
          </h1>
          <p className="text-sm text-slate-400">
            Executive visibility across projects, approvals, assets, publishing, analytics, and provider health
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={() => void load()}
            className="inline-flex items-center gap-2 rounded-lg bg-slate-800 hover:bg-slate-700 px-3.5 py-2 text-xs font-medium text-slate-200 transition"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            onClick={() => setShowCreate((s) => !s)}
            className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:opacity-90 px-4 py-2 text-xs font-semibold text-white shadow-lg shadow-purple-900/30 transition"
          >
            <Plus className="h-4 w-4" />
            New Production
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="rounded-xl bg-[#131726] border border-purple-500/30 p-5 space-y-4"
        >
          <h2 className="text-base font-semibold text-white">Start New Production</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <input
              type="text"
              required
              placeholder="Production title (e.g. Neon Monsoon)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
            />
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
            >
              <option value="English">English</option>
              <option value="Hindi">Hindi</option>
              <option value="Bengali">Bengali</option>
              <option value="Sanskrit">Sanskrit</option>
            </select>
            <input
              type="text"
              placeholder="Target genre (e.g. Ambient Lo-Fi)"
              value={genre}
              onChange={(e) => setGenre(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
            />
          </div>
          <textarea
            rows={2}
            placeholder="Creative brief / mood / theme..."
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
            className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-300"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg bg-purple-600 hover:bg-purple-500 px-4 py-2 text-xs font-semibold text-white"
            >
              Create Production
            </button>
          </div>
        </form>
      )}

      {/* Executive Overview */}
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-3">
        {statCards.map((card) => (
          <div key={card.label} className="rounded-xl bg-[#131726] border border-slate-800 p-3.5">
            <p className="text-[11px] text-slate-400">{card.label}</p>
            <p className={`mt-1.5 text-xl font-bold ${card.accent}`}>{card.value}</p>
          </div>
        ))}
      </div>

      {/* System Health + Approval Center */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <HeartPulse className="h-4 w-4 text-purple-400" /> System &amp; Provider Health
            </h2>
            <Link
              to="/provider-health"
              className="inline-flex items-center gap-1 text-xs text-purple-300 hover:text-purple-200"
            >
              Open Health Center <ArrowRight className="h-3 w-3" />
            </Link>
          </div>
          {summary?.provider_health ? (
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs">
              <div className="rounded bg-[#0b0d14] border border-slate-800 p-2.5">
                <p className="text-slate-400">Overall</p>
                <p className="font-semibold text-white mt-0.5">{summary.provider_health.overall_status}</p>
              </div>
              <div className="rounded bg-[#0b0d14] border border-slate-800 p-2.5">
                <p className="text-slate-400">Healthy</p>
                <p className="font-semibold text-emerald-400 mt-0.5">{summary.provider_health.healthy}</p>
              </div>
              <div className="rounded bg-[#0b0d14] border border-slate-800 p-2.5">
                <p className="text-slate-400">Degraded</p>
                <p className="font-semibold text-amber-400 mt-0.5">{summary.provider_health.degraded}</p>
              </div>
              <div className="rounded bg-[#0b0d14] border border-slate-800 p-2.5">
                <p className="text-slate-400">Unavailable</p>
                <p className="font-semibold text-rose-400 mt-0.5">{summary.provider_health.unavailable}</p>
              </div>
              <div className="rounded bg-[#0b0d14] border border-slate-800 p-2.5">
                <p className="text-slate-400">Unconfigured</p>
                <p className="font-semibold text-slate-300 mt-0.5">{summary.provider_health.not_configured}</p>
              </div>
            </div>
          ) : (
            <p className="text-xs text-slate-500">No provider health snapshots recorded yet.</p>
          )}
        </div>

        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <AlertCircle className="h-4 w-4 text-amber-400" /> Approval Center
            </h2>
            <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs text-amber-300">
              {approvals?.total_pending ?? 0} Pending
            </span>
          </div>
          {approvals && approvals.total_pending > 0 ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
              <Link to="/lyrics" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                Lyrics: {approvals.lyrics_awaiting_approval.length}
              </Link>
              <Link to="/audio-validation" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                Audio: {approvals.music_awaiting_approval.length}
              </Link>
              <Link to="/video-validation" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                Video: {approvals.video_awaiting_approval.length}
              </Link>
              <Link to="/thumbnails" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                Thumbnails: {approvals.thumbnails_awaiting_selection.length}
              </Link>
              <Link to="/seo" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                SEO: {approvals.seo_awaiting_approval.length}
              </Link>
              <Link to="/publishing" className="rounded bg-[#0b0d14] border border-slate-800 p-2 hover:border-purple-500/40">
                Publishing: {approvals.publishing_awaiting_approval.length}
              </Link>
            </div>
          ) : (
            <p className="text-xs text-slate-500">No pending user approvals.</p>
          )}
        </div>
      </div>

      {/* Project Management & Live 18-Stage Pipelines */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold text-white">
            Production Projects ({projectsTotal})
          </h2>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-500 absolute left-2.5 top-2" />
              <input
                type="text"
                placeholder="Search title, genre, language..."
                value={search}
                onChange={(e) => {
                  setPage(1);
                  setSearch(e.target.value);
                }}
                className="rounded-lg bg-[#131726] border border-slate-700 pl-8 pr-3 py-1.5 text-white"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => {
                setPage(1);
                setStatusFilter(e.target.value);
              }}
              className="rounded-lg bg-[#131726] border border-slate-700 px-2.5 py-1.5 text-white"
            >
              <option value="">All States</option>
              {(summary?.pipeline_stages ?? []).map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
              <option value="PAUSED">PAUSED</option>
              <option value="FAILED">FAILED</option>
              <option value="WAITING_FOR_USER">WAITING_FOR_USER</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="rounded-lg bg-[#131726] border border-slate-700 px-2.5 py-1.5 text-white"
            >
              <option value="-created_at">Newest First</option>
              <option value="created_at">Oldest First</option>
              <option value="title">Title A–Z</option>
            </select>
          </div>
        </div>

        {projects.length > 0 ? (
          <div className="space-y-4">
            {projects.map((project) => (
              <PipelineCard
                key={project.id}
                project={project}
                stages={summary?.pipeline_stages ?? []}
                onAction={handleAction}
                busy={busyId === project.id}
              />
            ))}
          </div>
        ) : (
          <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
            No production projects match the current filter. Click &ldquo;New Production&rdquo; to start one.
          </div>
        )}
      </section>

      {/* Publishing, Analytics & Asset Overview */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">YouTube Publishing</h3>
            <Link to="/publishing" className="text-purple-300 hover:underline">
              Calendar
            </Link>
          </div>
          <div className="space-y-1 text-slate-300">
            <p>OAuth Status: <span className="font-medium text-white">{summary?.youtube_readiness?.oauth_status ?? 'UNKNOWN'}</span></p>
            <p>Upload Capable: {summary?.youtube_readiness?.upload_capable ? 'Yes' : 'No'}</p>
            <p>Draft Videos: {summary?.publishing.draft_videos ?? 0}</p>
            <p>Approved Videos: {summary?.publishing.approved_videos ?? 0}</p>
            <p>Scheduled: {summary?.publishing.scheduled_videos ?? 0}</p>
            <p>Published: {summary?.publishing.published_videos ?? 0}</p>
            <p className="text-rose-300">Failed Jobs: {summary?.publishing.failed_publishing_jobs ?? 0}</p>
            {summary?.ai_usage && (
              <p className="text-slate-400 pt-1 border-t border-slate-800">
                AI Usage Today: {summary.ai_usage.total_usage_today} · Est. Cost: ${summary.ai_usage.total_estimated_cost_usd.toFixed(4)}
              </p>
            )}
          </div>
        </div>

        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Analytics Summary</h3>
            <Link to="/analytics" className="text-purple-300 hover:underline">
              Details
            </Link>
          </div>
          <div className="space-y-1 text-slate-300">
            <p>Views: {fmtNullable(summary?.analytics.metrics.views)}</p>
            <p>Watch Time: {fmtNullable(summary?.analytics.metrics.watch_time_minutes, ' min')}</p>
            <p>Subscribers Gained: {fmtNullable(summary?.analytics.metrics.subscribers_gained)}</p>
            <p>Likes / Comments: {fmtNullable(summary?.analytics.metrics.likes)} / {fmtNullable(summary?.analytics.metrics.comments)}</p>
            <p className="text-slate-500">
              Last Sync:{' '}
              {summary?.analytics.last_successful_sync_at
                ? new Date(summary.analytics.last_successful_sync_at).toLocaleString()
                : 'Never'}
            </p>
          </div>
        </div>

        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-2 text-xs">
          <h3 className="text-sm font-semibold text-white">Asset Inventory</h3>
          {assets ? (
            <div className="grid grid-cols-2 gap-1 text-slate-300">
              <span>Lyrics: {assets.counts.lyrics_versions}</span>
              <span>Audio: {assets.counts.audio_files}</span>
              <span>Storyboards: {assets.counts.storyboards}</span>
              <span>Scenes: {assets.counts.video_scenes}</span>
              <span>Final Videos: {assets.counts.final_videos}</span>
              <span>Thumbnails: {assets.counts.thumbnails}</span>
              <span>SEO Entries: {assets.counts.seo_entries}</span>
            </div>
          ) : (
            <p className="text-slate-500">No asset data.</p>
          )}
        </div>
      </div>

      {/* Gemini Creative Workspace (Google AI Pro Manual Workflow) */}
      <section className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-white">Gemini Creative Workspace (Google AI Pro)</h2>
            <p className="text-xs text-slate-400">
              Generate self-contained prompts for Gemini, copy &amp; run in Google AI Pro, then import generated assets for explicit operator approval.
            </p>
          </div>
          <select
            value={geminiProjectId ?? ''}
            onChange={(e) => setGeminiProjectId(e.target.value ? Number(e.target.value) : null)}
            className="rounded-lg bg-slate-900 border border-slate-700 px-3 py-1.5 text-xs text-white"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title} ({p.language})
              </option>
            ))}
          </select>
        </div>

        {geminiProjectId && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
            <div className="space-y-3 rounded-lg bg-slate-900/60 border border-slate-800 p-4">
              <div className="flex flex-wrap gap-2">
                <select
                  value={promptType}
                  onChange={(e) => setPromptType(e.target.value)}
                  className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white"
                >
                  {(geminiWs?.prompt_types ?? []).map((pt) => (
                    <option key={pt.id} value={pt.id}>
                      {pt.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={geminiBusy}
                  onClick={() => void handleGeneratePrompt()}
                  className="rounded-lg bg-purple-600 hover:bg-purple-500 disabled:opacity-50 px-3 py-1.5 font-medium text-white"
                >
                  Generate Prompt
                </button>
              </div>
              <input
                value={promptExtra}
                onChange={(e) => setPromptExtra(e.target.value)}
                placeholder="Optional extra direction (mood, tempo, vocal style)..."
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
              />
              <div className="space-y-2 max-h-56 overflow-y-auto">
                {(geminiWs?.prompts ?? []).map((pr) => {
                  const genStatus = pr.generation_status ?? 'idle';
                  const statusClass =
                    genStatus === 'completed'
                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                      : genStatus === 'pending'
                        ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                        : genStatus === 'failed' || genStatus === 'timed_out'
                          ? 'bg-rose-500/20 text-rose-300 border-rose-500/40'
                          : genStatus === 'cancelled'
                            ? 'bg-slate-600/30 text-slate-300 border-slate-500/40'
                            : 'bg-slate-800/80 text-slate-400 border-slate-700';
                  return (
                  <div key={pr.id} className="rounded-lg bg-slate-950 border border-slate-800 p-2.5 space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-semibold text-purple-300 truncate">{pr.prompt_type} · {pr.language}</span>
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase ${statusClass}`}>
                          {genStatus}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleCopyPrompt(pr.id, pr.prompt_text)}
                        className="rounded bg-slate-800 hover:bg-slate-700 px-2 py-0.5 text-white shrink-0"
                      >
                        {copiedPromptId === pr.id ? 'Copied' : `Copy (${pr.copied_count})`}
                      </button>
                    </div>
                    {pr.status_note && (
                      <p className="text-[10px] text-slate-400 italic">Note: {pr.status_note}</p>
                    )}
                    <pre className="whitespace-pre-wrap text-[11px] text-slate-300 font-sans max-h-24 overflow-y-auto">
                      {pr.prompt_text}
                    </pre>
                  </div>
                  );
                })}
                {(!geminiWs || geminiWs.prompts.length === 0) && (
                  <p className="text-slate-500">No prompts generated for this project yet.</p>
                )}
              </div>
            </div>

            <form onSubmit={handleImportGeminiAsset} className="space-y-3 rounded-lg bg-slate-900/60 border border-slate-800 p-4">
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={importType}
                  onChange={(e) => setImportType(e.target.value)}
                  className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white"
                >
                  <option value="audio">Audio (.wav/.mp3)</option>
                  <option value="artwork">Artwork / Thumbnail (.png/.jpg)</option>
                  <option value="video">Video (.mp4/.mov)</option>
                  <option value="lyrics">Lyrics (Text)</option>
                  <option value="song_concept">Song Concept (Text)</option>
                  <option value="seo">YouTube SEO (Text/JSON)</option>
                </select>
                <button
                  type="submit"
                  disabled={geminiBusy}
                  className="rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-3 py-1.5 font-medium text-white"
                >
                  Import Gemini Output
                </button>
              </div>
              <input
                type="file"
                onChange={(e) => setImportFile(e.target.files?.[0] ?? null)}
                className="block w-full text-[11px] text-slate-300"
              />
              <textarea
                rows={3}
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
                placeholder="Or paste Gemini text output (lyrics, concept, SEO JSON)..."
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-white"
              />
              <div className="space-y-1 max-h-32 overflow-y-auto">
                {(geminiWs?.imported_assets ?? []).map((imp) => (
                  <div key={imp.id} className="flex items-center justify-between text-[11px] text-slate-300 bg-slate-950 px-2.5 py-1 rounded border border-slate-800">
                    <span>{imp.asset_type} #{imp.object_id ?? '—'} · <span className="text-amber-300">{imp.source}</span></span>
                    <span className="text-slate-500">Approval Required</span>
                  </div>
                ))}
              </div>
            </form>
          </div>
        )}
      </section>

      {/* Recent Production Activity */}
      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-white">Recent Production Activity</h2>
        <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-x-auto">
          {activity.length > 0 ? (
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/70 text-slate-400">
                <tr>
                  <th className="px-4 py-2.5">Event</th>
                  <th className="px-4 py-2.5">Project</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Detail</th>
                  <th className="px-4 py-2.5">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {activity.map((ev, i) => (
                  <tr key={`${ev.timestamp}-${i}`} className="text-slate-300">
                    <td className="px-4 py-2 font-medium">{ev.title}</td>
                    <td className="px-4 py-2">{ev.project_title || 'System'}</td>
                    <td className="px-4 py-2">{ev.status}</td>
                    <td className="px-4 py-2 text-slate-400 truncate max-w-xs">{ev.detail || '—'}</td>
                    <td className="px-4 py-2 text-slate-500">
                      {new Date(ev.timestamp).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-6 text-center text-xs text-slate-500">
              No production activity or provider incidents recorded yet.
            </div>
          )}
        </div>
      </section>
    </div>
  );
};
