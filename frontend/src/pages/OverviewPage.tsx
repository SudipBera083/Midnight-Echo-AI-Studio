import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  Disc3,
  FolderKanban,
  HardDrive,
  HeartPulse,
  Plus,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  UserCheck,
} from 'lucide-react';
import { studioApi } from '../api/client';
import { ExpandableProjectCard } from '../components/ExpandableProjectCard';
import { MediaLibrarySection } from '../components/MediaLibrarySection';
import { MediaPreviewModal, type MediaPreviewTarget } from '../components/MediaPreviewModal';
import type {
  CommandCenterActivityItem,
  CommandCenterApprovals,
  CommandCenterProjectItem,
  CommandCenterSummary,
  DesktopAgentStatus,
  ProvidersHealthSummary,
  SystemHealth,
} from '../types/studio';

type HealthBadgeStatus = 'Healthy' | 'Degraded' | 'Offline' | 'Not configured';

const HEALTH_STYLE: Record<HealthBadgeStatus, string> = {
  Healthy: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  Degraded: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  Offline: 'border-red-500/40 bg-red-500/15 text-red-300',
  'Not configured': 'border-slate-700 bg-slate-800/80 text-slate-400',
};

const PIPELINE_STAGE_DEFS = [
  { key: 'IDEA_RESEARCH', label: 'IDEA & RESEARCH', states: ['IDEA_RESEARCH'] },
  { key: 'LYRICS_GENERATION', label: 'LYRICS', states: ['LYRICS_GENERATION', 'LYRICS_VALIDATION'] },
  { key: 'MUSIC_GENERATION', label: 'MUSIC GENERATION', states: ['MUSIC_GENERATION'] },
  { key: 'AUDIO_VALIDATION', label: 'AUDIO VALIDATION', states: ['AUDIO_VALIDATION'] },
  { key: 'VIDEO_STORYBOARD', label: 'VIDEO STORYBOARD', states: ['VIDEO_STORYBOARD'] },
  { key: 'VIDEO_GENERATION', label: 'VIDEO PRODUCTION', states: ['VIDEO_GENERATION', 'VIDEO_VALIDATION'] },
  {
    key: 'RELEASE_PREPARATION',
    label: 'RELEASE PREPARATION',
    states: ['THUMBNAIL_GENERATION', 'SEO_GENERATION'],
  },
  { key: 'HUMAN_APPROVAL', label: 'HUMAN APPROVAL', states: ['WAITING_FOR_USER', 'FINAL_APPROVAL'] },
  {
    key: 'PUBLISHING',
    label: 'PUBLISHING',
    states: ['PUBLISHING_SCHEDULED', 'PUBLISHED', 'ANALYTICS_MONITORING'],
  },
];

function formatStageLabel(state: string): string {
  return state
    .toLowerCase()
    .split('_')
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

export const OverviewPage: React.FC = () => {
  const [summary, setSummary] = useState<CommandCenterSummary | null>(null);
  const [projects, setProjects] = useState<CommandCenterProjectItem[]>([]);
  const [projectsTotal, setProjectsTotal] = useState(0);
  const [approvals, setApprovals] = useState<CommandCenterApprovals | null>(null);
  const [activity, setActivity] = useState<CommandCenterActivityItem[]>([]);
  const [sysHealth, setSysHealth] = useState<SystemHealth | null>(null);
  const [providersHealth, setProvidersHealth] = useState<ProvidersHealthSummary | null>(null);
  const [desktopAgent, setDesktopAgent] = useState<DesktopAgentStatus | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string>('');

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('-created_at');
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState('');
  const [language, setLanguage] = useState('English');
  const [genre, setGenre] = useState('Ambient Lo-Fi');
  const [brief, setBrief] = useState('');
  const [creating, setCreating] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<MediaPreviewTarget | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [sum, projs, app, act] = await Promise.all([
        studioApi.getCommandCenterSummary(),
        studioApi.getCommandCenterProjects({
          search: search || undefined,
          status: statusFilter || undefined,
          sort: sortBy,
          page,
        }),
        studioApi.getCommandCenterApprovals(),
        studioApi.getCommandCenterActivity(),
      ]);
      setSummary(sum);
      setProjects(projs.results);
      setProjectsTotal(projs.total);
      setApprovals(app);
      setActivity(act);
      setLastUpdated(new Date().toLocaleTimeString());

      // Load secondary health telemetry non-blockingly
      const [sh, ph, da] = await Promise.allSettled([
        studioApi.getHealth(),
        studioApi.getProvidersHealth(),
        studioApi.getDesktopAgentStatus(),
      ]);
      if (sh.status === 'fulfilled') setSysHealth(sh.value);
      if (ph.status === 'fulfilled') setProvidersHealth(ph.value);
      if (da.status === 'fulfilled') setDesktopAgent(da.value);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Command Center');
    } finally {
      setLoading(false);
    }
  }, [page, search, sortBy, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || creating) return;
    setCreating(true);
    setError('');
    try {
      await studioApi.createProject({
        title: title.trim(),
        language,
        target_genre: genre,
        creative_brief: brief,
      });
      setShowCreate(false);
      setTitle('');
      setBrief('');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create project');
    } finally {
      setCreating(false);
    }
  };

  const humanActions = useMemo(() => {
    if (!approvals) return [];
    const items: {
      id: string;
      projectTitle: string;
      action: string;
      reason: string;
      to: string;
      priority: 'high' | 'normal';
    }[] = [];

    for (const r of approvals.releases_awaiting_approval ?? []) {
      items.push({
        id: `rel-${r.id}`,
        projectTitle: r.project_title,
        action: 'Approve YouTube Release Package',
        reason: `Readiness ${Math.round(r.readiness_score)}% — awaiting human release sign-off.`,
        to: '/release-studio',
        priority: 'high',
      });
    }
    for (const w of approvals.projects_waiting_for_user ?? []) {
      items.push({
        id: `wait-${w.id}`,
        projectTitle: w.title,
        action: 'Resolve Human Checkpoint',
        reason: w.reason || `Paused at ${formatStageLabel(w.previous_state || 'pipeline')}.`,
        to: '/command-center',
        priority: 'high',
      });
    }
    for (const lv of approvals.lyrics_awaiting_approval ?? []) {
      items.push({
        id: `lyr-${lv.id}`,
        projectTitle: lv.project_title,
        action: `Approve Lyrics v${lv.version}`,
        reason: 'Lyrics draft ready for creative review.',
        to: '/lyrics',
        priority: 'normal',
      });
    }
    for (const mg of approvals.music_awaiting_approval ?? []) {
      items.push({
        id: `mus-${mg.id}`,
        projectTitle: mg.project_title,
        action: `Review Music Track v${mg.version}`,
        reason: 'Completed audio generation awaiting approval.',
        to: '/music',
        priority: 'normal',
      });
    }
    for (const vg of approvals.video_awaiting_approval ?? []) {
      items.push({
        id: `vid-${vg.id}`,
        projectTitle: vg.project_title,
        action: `Approve Video Master v${vg.version}`,
        reason: 'Assembled video awaiting visual verification.',
        to: '/video',
        priority: 'normal',
      });
    }
    return items.slice(0, 8);
  }, [approvals]);

  const healthItems = useMemo(() => {
    const backendStatus: HealthBadgeStatus = sysHealth
      ? 'Healthy'
      : error
      ? 'Offline'
      : 'Degraded';
    const dbStatus: HealthBadgeStatus =
      sysHealth?.database?.status === 'ok' ? 'Healthy' : sysHealth ? 'Offline' : 'Degraded';
    const redisStatus: HealthBadgeStatus =
      sysHealth?.redis?.status === 'ok' ? 'Healthy' : sysHealth ? 'Offline' : 'Degraded';
    const workerStatus: HealthBadgeStatus =
      (sysHealth?.celery?.workers?.length ?? 0) > 0
        ? 'Healthy'
        : sysHealth?.celery?.status === 'ok'
        ? 'Healthy'
        : sysHealth
        ? 'Offline'
        : 'Degraded';

    let aiStatus: HealthBadgeStatus = 'Not configured';
    if (providersHealth?.summary) {
      const ps = providersHealth.summary;
      if (ps.healthy > 0) aiStatus = 'Healthy';
      else if (ps.degraded > 0) aiStatus = 'Degraded';
      else if (ps.unavailable > 0) aiStatus = 'Offline';
      else aiStatus = 'Not configured';
    } else if (summary?.provider_health) {
      const ph = summary.provider_health;
      if (ph.healthy > 0) aiStatus = 'Healthy';
      else if (ph.degraded > 0) aiStatus = 'Degraded';
      else if (ph.unavailable > 0) aiStatus = 'Offline';
      else aiStatus = 'Not configured';
    }

    const agentStatus: HealthBadgeStatus = desktopAgent
      ? desktopAgent.browser_connected
        ? 'Healthy'
        : 'Offline'
      : 'Not configured';

    const storageStatus: HealthBadgeStatus = sysHealth ? 'Healthy' : 'Degraded';

    return [
      { label: 'Backend API', status: backendStatus, icon: Server },
      { label: 'PostgreSQL DB', status: dbStatus, icon: Database },
      { label: 'Redis Broker', status: redisStatus, icon: Activity },
      { label: 'Celery Workers', status: workerStatus, icon: Cpu },
      { label: 'AI Providers', status: aiStatus, icon: Sparkles },
      { label: 'Desktop Agent', status: agentStatus, icon: Disc3 },
      { label: 'Media Storage', status: storageStatus, icon: HardDrive },
    ];
  }, [desktopAgent, error, providersHealth, summary, sysHealth]);

  const exec = summary?.executive;
  const kpiCards = [
    {
      label: 'Total Projects',
      value: exec?.total_projects ?? projectsTotal,
      hint: 'All music & video productions',
      icon: FolderKanban,
      to: '/#projects',
      accent: 'text-slate-200',
    },
    {
      label: 'Active Projects',
      value: exec?.active_projects ?? 0,
      hint: 'Currently progressing in pipeline',
      icon: Activity,
      to: '/command-center',
      accent: 'text-blue-400',
    },
    {
      label: 'Completed Productions',
      value: exec?.completed_projects ?? 0,
      hint: 'Published or monitoring',
      icon: CheckCircle2,
      to: '/analytics',
      accent: 'text-emerald-400',
    },
    {
      label: 'Pending Human Reviews',
      value: approvals?.total_pending ?? exec?.waiting_for_user_projects ?? 0,
      hint: 'Awaiting operator sign-off',
      icon: UserCheck,
      to: '/release-studio',
      accent: 'text-amber-400',
    },
    {
      label: 'Approved Releases',
      value: exec?.approved_releases ?? summary?.publishing?.approved_videos ?? 0,
      hint: 'Ready for publish gate',
      icon: UploadCloud,
      to: '/release-studio',
      accent: 'text-purple-400',
    },
    {
      label: 'Failed / Blocked Jobs',
      value: exec?.failed_blocked_jobs ?? exec?.failed_projects ?? 0,
      hint: 'Requires operator inspection',
      icon: ShieldAlert,
      to: '/monitoring',
      accent: 'text-rose-400',
    },
  ];

  const overallHealthy = healthItems.filter((h) => h.status === 'Healthy').length;

  return (
    <div className="space-y-6">
      {/* Welcome & System Overview */}
      <section className="rounded-2xl border border-slate-800/80 bg-gradient-to-br from-[#111420] via-[#121626] to-[#0f1320] p-6">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-purple-500/30 bg-purple-500/10 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-purple-300">
                Midnight Echo AI Studio
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
                <HeartPulse className="h-3 w-3" />
                {overallHealthy}/{healthItems.length} Subsystems Healthy
              </span>
            </div>
            <h1 className="text-2xl md:text-3xl font-bold tracking-tight text-white">
              Production Command Center
            </h1>
            <p className="text-sm text-slate-400 max-w-2xl">
              Manage end-to-end music creation, technical validation, video assembly, and human-gated YouTube release packages.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {lastUpdated && (
              <span className="text-xs text-slate-400 flex items-center gap-1.5">
                <Clock className="h-3.5 w-3.5 text-slate-500" />
                Updated {lastUpdated}
              </span>
            )}
            <button
              onClick={() => void load()}
              disabled={loading}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-700 px-3.5 py-2 text-xs font-semibold text-slate-200 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
            <button
              onClick={() => setShowCreate(true)}
              className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:from-purple-500 hover:to-blue-500 px-4 py-2 text-xs font-semibold text-white"
            >
              <Plus className="h-3.5 w-3.5" />
              New Project
            </button>
          </div>
        </div>
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-300 flex items-center justify-between gap-3"
        >
          <span>{error}</span>
          <button
            onClick={() => void load()}
            className="rounded-md bg-red-500/20 px-3 py-1 text-xs font-semibold text-red-200 hover:bg-red-500/30"
          >
            Retry
          </button>
        </div>
      )}

      {/* KPI Overview */}
      <section aria-label="Key Performance Indicators" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
        {kpiCards.map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.label}
              to={card.to}
              className="group rounded-xl border border-slate-800/80 bg-[#111420] hover:border-purple-500/40 p-4 transition-colors flex flex-col justify-between"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-400">{card.label}</span>
                <Icon className={`h-4 w-4 ${card.accent}`} />
              </div>
              <div className="mt-3">
                <p className="text-2xl font-bold text-white">{card.value}</p>
                <p className="text-[11px] text-slate-500 mt-1">{card.hint}</p>
              </div>
            </Link>
          );
        })}
      </section>

      {/* Production Pipeline */}
      <section className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold text-white">Production Pipeline</h2>
            <p className="text-xs text-slate-400">
              Live project distribution across stages — human-gated checkpoints highlighted.
            </p>
          </div>
          <Link to="/command-center" className="text-xs font-medium text-purple-400 hover:text-purple-300 inline-flex items-center gap-1">
            Full Pipeline <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-9 gap-2.5">
          {PIPELINE_STAGE_DEFS.map((stage) => {
            const count = projects.filter((p) => stage.states.includes(p.current_state)).length;
            const isHumanGate = stage.key === 'HUMAN_APPROVAL';
            const hasPendingRelease = isHumanGate && (approvals?.releases_awaiting_approval?.length ?? 0) > 0;
            const active = count > 0 || hasPendingRelease;
            return (
              <div
                key={stage.key}
                className={`rounded-lg border p-3 space-y-1.5 ${
                  hasPendingRelease || (isHumanGate && count > 0)
                    ? 'border-amber-500/50 bg-amber-500/10'
                    : active
                    ? 'border-purple-500/40 bg-purple-500/10'
                    : 'border-slate-800 bg-[#0b0d14]'
                }`}
              >
                <p className="text-[10px] font-bold tracking-wider text-slate-300 leading-tight">
                  {stage.label}
                </p>
                <p className="text-xl font-bold text-white">{count}</p>
                <p className="text-[10px] text-slate-400">
                  {hasPendingRelease
                    ? 'Awaiting Human Approval'
                    : active
                    ? 'In Progress'
                    : 'Idle'}
                </p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Human Action Center (Prioritized) */}
      <section className="rounded-xl border border-amber-500/30 bg-[#111420] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-400" />
            <h2 className="text-base font-semibold text-white">Human Action Center</h2>
            <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-semibold text-amber-300">
              {humanActions.length}
            </span>
          </div>
          <p className="text-xs text-slate-400">Approval Center</p>
        </div>

        {humanActions.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-4 text-xs text-slate-400 flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
            No pending human approvals or blocked checkpoints right now.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {humanActions.map((item) => (
              <div
                key={item.id}
                className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3.5 flex items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <p className="text-xs font-semibold text-purple-300 truncate">{item.projectTitle}</p>
                  <p className="text-sm font-medium text-white">{item.action}</p>
                  <p className="text-xs text-slate-400 mt-0.5 line-clamp-1">{item.reason}</p>
                </div>
                <Link
                  to={item.to}
                  className="shrink-0 rounded-lg bg-purple-600/20 hover:bg-purple-600/30 border border-purple-500/30 px-3 py-1.5 text-xs font-semibold text-purple-200"
                >
                  Review
                </Link>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Active Projects */}
      <section id="projects" className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white">Active Projects ({projectsTotal})</h2>
            <p className="text-xs text-slate-400">Filter, inspect stage progress, and jump directly to Release Studio.</p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                aria-label="Search projects"
                value={search}
                onChange={(e) => {
                  setPage(1);
                  setSearch(e.target.value);
                }}
                placeholder="Search projects..."
                className="rounded-lg bg-[#0b0d14] border border-slate-700 pl-8 pr-3 py-1.5 text-xs text-white"
              />
            </div>

            <select
              aria-label="Filter by stage"
              value={statusFilter}
              onChange={(e) => {
                setPage(1);
                setStatusFilter(e.target.value);
              }}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="">All Stages</option>
              <option value="IDEA_RESEARCH">Idea & Research</option>
              <option value="LYRICS_GENERATION">Lyrics</option>
              <option value="MUSIC_GENERATION">Music</option>
              <option value="VIDEO_STORYBOARD">Storyboard</option>
              <option value="VIDEO_GENERATION">Video</option>
              <option value="WAITING_FOR_USER">Waiting for User</option>
              <option value="PUBLISHED">Published</option>
            </select>

            <select
              aria-label="Sort projects"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="-created_at">Newest First</option>
              <option value="-updated_at">Recently Updated</option>
              <option value="title">Title A–Z</option>
            </select>
          </div>
        </div>

        {projects.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-6 text-center text-sm text-slate-400">
            No production projects match the current filter.
          </div>
        ) : (
          <div className="space-y-3">
            {projects.map((p) => (
              <ExpandableProjectCard
                key={p.id}
                project={p}
                onExpandMedia={setPreviewTarget}
              />
            ))}
          </div>
        )}
      </section>

      {/* Media Library */}
      <MediaLibrarySection onExpandMedia={setPreviewTarget} />

      {/* Recent Activity + Compact System Health */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <section className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">Recent Activity</h2>
            <Link to="/agents" className="text-xs text-purple-400 hover:text-purple-300">
              View Agents
            </Link>
          </div>
          {activity.length === 0 ? (
            <p className="text-xs text-slate-500">No recent production events recorded.</p>
          ) : (
            <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
              {activity.slice(0, 8).map((ev, i) => (
                <div key={i} className="rounded-lg border border-slate-800 bg-[#0b0d14] p-2.5 text-xs flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-medium text-white truncate">{ev.title}</p>
                    <p className="text-[11px] text-slate-400">
                      {ev.project_title ? `${ev.project_title} · ` : ''}{ev.status}
                    </p>
                  </div>
                  <span className="text-[11px] text-slate-500 shrink-0">
                    {new Date(ev.timestamp).toLocaleTimeString()}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">System & Provider Health</h2>
            <Link to="/provider-health" className="text-xs text-purple-400 hover:text-purple-300">
              Open Health Center
            </Link>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {healthItems.map((item) => {
              const Icon = item.icon;
              return (
                <div
                  key={item.label}
                  className="rounded-lg border border-slate-800 bg-[#0b0d14] px-3 py-2.5 flex items-center justify-between gap-2"
                >
                  <div className="flex items-center gap-2 text-xs text-slate-200">
                    <Icon className="h-3.5 w-3.5 text-slate-400" />
                    <span>{item.label}</span>
                  </div>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                      HEALTH_STYLE[item.status]
                    }`}
                  >
                    {item.status}
                  </span>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {/* Create Project Modal */}
      {showCreate && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Create New Project"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
        >
          <form
            onSubmit={handleCreateProject}
            className="w-full max-w-md rounded-xl border border-slate-700 bg-[#111420] p-6 space-y-4 shadow-2xl"
          >
            <h2 className="text-lg font-bold text-white">Create Production Project</h2>
            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Project Title</label>
              <input
                required
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g., Midnight Rain"
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Language</label>
                <input
                  value={language}
                  onChange={(e) => setLanguage(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1">Genre</label>
                <input
                  value={genre}
                  onChange={(e) => setGenre(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Creative Brief</label>
              <textarea
                rows={3}
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-200"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={creating}
                className="rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
              >
                {creating ? 'Creating...' : 'Create Project'}
              </button>
            </div>
          </form>
        </div>
      )}
      <MediaPreviewModal target={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
};
