import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  PauseCircle,
  RefreshCw,
  ShieldAlert,
  UploadCloud,
  XCircle,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  PublishingMonitorJob,
  PublishingReconciliationStatusResponse,
  PublishingSimulationStatusResponse,
} from '../types/studio';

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

function getStatusBadge(job: PublishingMonitorJob): {
  label: string;
  classes: string;
  icon: React.ReactNode;
} {
  if (job.publishing_status === 'simulated_complete') {
    return {
      label: 'Simulation Complete — Not Published to YouTube',
      classes: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
      icon: <CheckCircle2 className="h-3.5 w-3.5" />,
    };
  }

  switch (job.publishing_status) {
    case 'PENDING_CONFIRMATION':
      return {
        label: 'Pending Confirmation',
        classes: 'bg-slate-500/20 text-slate-300 border-slate-500/40',
        icon: <Clock className="h-3.5 w-3.5" />,
      };
    case 'QUEUED':
      return {
        label: 'Queued',
        classes: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
        icon: <Clock className="h-3.5 w-3.5" />,
      };
    case 'UPLOADING':
      return {
        label: 'Uploading',
        classes: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
        icon: <UploadCloud className="h-3.5 w-3.5" />,
      };
    case 'UPLOAD_PAUSED':
      return {
        label: 'Paused',
        classes: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
        icon: <PauseCircle className="h-3.5 w-3.5" />,
      };
    case 'PROCESSING':
      return {
        label: 'Processing',
        classes: 'bg-purple-500/20 text-purple-300 border-purple-500/40',
        icon: <Activity className="h-3.5 w-3.5" />,
      };
    case 'FAILED':
      return {
        label: 'Failed',
        classes: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
        icon: <XCircle className="h-3.5 w-3.5" />,
      };
    case 'PUBLICATION_UNKNOWN':
      return {
        label: 'Publication Status Unknown',
        classes: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/40',
        icon: <AlertTriangle className="h-3.5 w-3.5" />,
      };
    case 'PUBLISHED':
      if (job.verified_externally && !job.is_simulated) {
        return {
          label: 'Published Externally — Verified',
          classes: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
          icon: <CheckCircle2 className="h-3.5 w-3.5" />,
        };
      }
      return {
        label: 'Publication Status Unknown',
        classes: 'bg-yellow-500/20 text-yellow-300 border-yellow-500/40',
        icon: <AlertTriangle className="h-3.5 w-3.5" />,
      };
    default:
      return {
        label: job.publishing_status,
        classes: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
        icon: <Clock className="h-3.5 w-3.5" />,
      };
  }
}

export const PublishingMonitorPage: React.FC = () => {
  const [jobs, setJobs] = useState<PublishingMonitorJob[]>([]);
  const [selectedJob, setSelectedJob] = useState<PublishingMonitorJob | null>(null);
  const [simStatus, setSimStatus] = useState<PublishingSimulationStatusResponse | null>(null);
  const [reconStatus, setReconStatus] = useState<PublishingReconciliationStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const loadMonitorData = useCallback(async () => {
    try {
      setError(null);
      setPermissionDenied(false);
      const [jobsRes, simRes, reconRes] = await Promise.all([
        studioApi.getPublishingMonitorJobs(),
        studioApi.getPublishingSimulationStatus(),
        studioApi.getPublishingReconciliationStatus(),
      ]);
      setJobs(jobsRes.jobs);
      setSimStatus(simRes);
      setReconStatus(reconRes);
      setSelectedJob((prev) => {
        if (!prev) return jobsRes.jobs[0] || null;
        return jobsRes.jobs.find((j) => j.id === prev.id) || jobsRes.jobs[0] || null;
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to load publishing monitor.';
      if (msg.toLowerCase().includes('403') || msg.toLowerCase().includes('permission') || msg.toLowerCase().includes('authenticated')) {
        setPermissionDenied(true);
      } else {
        setError(msg);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadMonitorData();
  }, [loadMonitorData]);

  useEffect(() => {
    if (!autoRefresh) return undefined;
    const timer = window.setInterval(() => {
      void loadMonitorData();
    }, 10000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, loadMonitorData]);

  if (loading) {
    return (
      <div className="p-6 text-slate-300" data-testid="publishing-monitor-loading">
        Loading Publishing Monitor...
      </div>
    );
  }

  if (permissionDenied) {
    return (
      <div className="p-6" data-testid="publishing-monitor-permission-denied">
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-6 text-rose-200">
          <div className="flex items-center gap-2 font-semibold">
            <ShieldAlert className="h-5 w-5" />
            Permission Denied
          </div>
          <p className="mt-2 text-sm text-rose-300/90">
            You do not have permission to view publishing jobs. Sign in as an authorized owner or studio operator.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-white">Publishing Monitor</h1>
            <span
              data-testid="simulation-mode-badge"
              className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/40 bg-indigo-500/20 px-3 py-1 text-xs font-medium text-indigo-200"
            >
              SIMULATION — NO YOUTUBE UPLOAD ({simStatus?.upload_provider || 'simulation'})
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            Read-only upload lifecycle, chunk progress, reconciliation status, and event audit trail.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <Link
            to="/publishing-console"
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
          >
            Open Publishing Console
          </Link>
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
              className="rounded border-slate-600 bg-slate-800"
            />
            Auto-refresh (10s)
          </label>
          <button
            type="button"
            onClick={() => void loadMonitorData()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div
          data-testid="publishing-monitor-error"
          className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-4 text-sm text-rose-200"
        >
          {error}
        </div>
      )}

      {reconStatus && (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="text-xs text-slate-400">Active Jobs</div>
            <div className="mt-1 text-xl font-semibold text-white">{reconStatus.active_jobs_count}</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="text-xs text-slate-400">Simulated Complete</div>
            <div className="mt-1 text-xl font-semibold text-indigo-300">
              {reconStatus.simulated_complete_count ?? 0}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="text-xs text-slate-400">Paused Jobs</div>
            <div className="mt-1 text-xl font-semibold text-orange-300">{reconStatus.paused_jobs_count}</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="text-xs text-slate-400">Publication Unknown</div>
            <div className="mt-1 text-xl font-semibold text-yellow-300">{reconStatus.publication_unknown_count}</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="text-xs text-slate-400">Stale Jobs</div>
            <div className="mt-1 text-xl font-semibold text-rose-300">{reconStatus.stale_jobs_count}</div>
          </div>
        </div>
      )}

      {jobs.length === 0 ? (
        <div
          data-testid="publishing-monitor-empty"
          className="rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-center text-sm text-slate-400"
        >
          No publishing jobs found. Simulated or authorized publishing jobs will appear here once created.
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="space-y-3 lg:col-span-2">
            {jobs.map((job) => {
              const badge = getStatusBadge(job);
              const isSelected = selectedJob?.id === job.id;
              return (
                <button
                  key={job.id}
                  type="button"
                  onClick={() => setSelectedJob(job)}
                  className={`w-full rounded-xl border p-4 text-left transition ${
                    isSelected
                      ? 'border-indigo-500/60 bg-slate-900'
                      : 'border-slate-800 bg-slate-900/60 hover:border-slate-700'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-white">{job.project_name}</span>
                        <span className="text-xs text-slate-400">
                          {job.release_version ? `v${job.release_version}` : 'No release version'}
                        </span>
                      </div>
                      <div className="mt-0.5 text-xs text-slate-400">
                        Channel:{' '}
                        <span className={job.channel_status === 'connected' ? 'text-emerald-300' : 'text-slate-400'}>
                          {job.channel_name} ({job.channel_status})
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {job.is_simulated && (
                        <span className="rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2 py-0.5 text-[11px] font-medium text-indigo-300">
                          SIMULATED
                        </span>
                      )}
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.classes}`}
                      >
                        {badge.icon}
                        {badge.label}
                      </span>
                    </div>
                  </div>

                  <div className="mt-3">
                    <div className="mb-1 flex items-center justify-between text-xs text-slate-400">
                      <span>Stage: {job.current_stage || '—'}</span>
                      <span>
                        {job.upload_progress}% ({formatBytes(job.bytes_uploaded)} / {formatBytes(job.total_bytes)})
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className="h-full bg-indigo-500 transition-all"
                        style={{ width: `${Math.min(100, Math.max(0, job.upload_progress))}%` }}
                      />
                    </div>
                  </div>

                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
                    <span>Retries: {job.retry_count}</span>
                    <span>Updated: {new Date(job.updated_at).toLocaleString()}</span>
                  </div>

                  {job.last_error && (
                    <div className="mt-2 rounded border border-rose-500/30 bg-rose-950/30 px-2.5 py-1.5 text-xs text-rose-200">
                      {job.last_error}
                    </div>
                  )}
                </button>
              );
            })}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <h2 className="text-sm font-semibold text-white">Read-Only Job Details</h2>
            {selectedJob ? (
              <div className="mt-3 space-y-4 text-xs">
                <dl className="space-y-2 text-slate-300">
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Job ID</dt>
                    <dd>#{selectedJob.id}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Project</dt>
                    <dd>{selectedJob.project_name}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Release</dt>
                    <dd>
                      {selectedJob.release_title || '—'} {selectedJob.release_version ? `(v${selectedJob.release_version})` : ''}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Channel</dt>
                    <dd>{selectedJob.channel_name}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Privacy (Simulated)</dt>
                    <dd className="capitalize">{selectedJob.visibility}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Schedule (Simulated)</dt>
                    <dd>
                      {selectedJob.scheduled_for
                        ? `${new Date(selectedJob.scheduled_for).toLocaleString()} (${selectedJob.publication_timezone || 'UTC'})`
                        : 'Immediate'}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Confirmed By</dt>
                    <dd>{selectedJob.final_confirmation_operator || 'Pending'}</dd>
                  </div>
                  {selectedJob.final_confirmed_at && (
                    <div className="flex justify-between">
                      <dt className="text-slate-400">Confirmed At</dt>
                      <dd>{new Date(selectedJob.final_confirmed_at).toLocaleString()}</dd>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Stage</dt>
                    <dd>{selectedJob.current_stage || '—'}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Bytes Uploaded</dt>
                    <dd>
                      {selectedJob.bytes_uploaded.toLocaleString()} / {selectedJob.total_bytes.toLocaleString()}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Retry Count</dt>
                    <dd>{selectedJob.retry_count}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Provider Mode</dt>
                    <dd>{selectedJob.provider_mode}</dd>
                  </div>
                </dl>

                {selectedJob.last_error && (
                  <div className="rounded border border-rose-500/30 bg-rose-950/30 p-2.5 text-rose-200">
                    <div className="font-medium">Last Error</div>
                    <div className="mt-1">{selectedJob.last_error}</div>
                  </div>
                )}

                <div>
                  <h3 className="font-semibold text-slate-200">Event History</h3>
                  {selectedJob.events.length === 0 ? (
                    <p className="mt-2 text-slate-400">No events recorded yet.</p>
                  ) : (
                    <ul className="mt-2 space-y-2 max-h-80 overflow-y-auto">
                      {selectedJob.events.map((ev) => (
                        <li
                          key={ev.id}
                          className="rounded border border-slate-800 bg-slate-950/60 p-2 text-slate-300"
                        >
                          <div className="flex items-center justify-between font-medium text-slate-200">
                            <span>{ev.event_type}</span>
                            <span className="text-[11px] text-slate-400">{ev.actor}</span>
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-400">
                            {ev.previous_status ? `${ev.previous_status} → ` : ''}
                            {ev.new_status}
                          </div>
                          <div className="mt-0.5 text-[10px] text-slate-500">
                            {new Date(ev.created_at).toLocaleString()}
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            ) : (
              <p className="mt-3 text-xs text-slate-400">Select a job to inspect its details.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
