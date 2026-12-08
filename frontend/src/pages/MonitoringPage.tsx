import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Wrench,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  MonitoringExecutionItem,
  MonitoringIncident,
  MonitoringReliability,
  MonitoringSummary,
} from '../types/studio';

const SEVERITY_BADGE: Record<string, string> = {
  CRITICAL: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  ERROR: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  WARNING: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  INFO: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
};

const STATUS_BADGE: Record<string, string> = {
  OPEN: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  ACKNOWLEDGED: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  RESOLVED: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  SUPPRESSED: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
};

export function MonitoringPage() {
  const [summary, setSummary] = useState<MonitoringSummary | null>(null);
  const [reliability, setReliability] = useState<MonitoringReliability | null>(null);
  const [incidents, setIncidents] = useState<MonitoringIncident[]>([]);
  const [executions, setExecutions] = useState<MonitoringExecutionItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [runningCycle, setRunningCycle] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    setError(null);
    try {
      const [sumData, relData, incData, execData] = await Promise.all([
        studioApi.getMonitoringSummary(),
        studioApi.getMonitoringReliability(),
        studioApi.getMonitoringIncidents(statusFilter ? { status: statusFilter } : undefined),
        studioApi.getMonitoringExecutions(),
      ]);
      setSummary(sumData);
      setReliability(relData);
      setIncidents(incData.results);
      setExecutions(execData.results);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load monitoring data.');
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleRunMonitoring = async () => {
    setRunningCycle(true);
    setActionMsg(null);
    try {
      await studioApi.runMonitoringNow();
      setActionMsg({ type: 'ok', text: 'Monitoring cycle completed.' });
      await loadAll();
    } catch (err) {
      setActionMsg({
        type: 'err',
        text: err instanceof Error ? err.message : 'Monitoring run failed.',
      });
    } finally {
      setRunningCycle(false);
    }
  };

  const handleAcknowledge = async (inc: MonitoringIncident) => {
    if (!window.confirm(`Acknowledge incident "${inc.title}"?`)) return;
    setActionMsg(null);
    try {
      await studioApi.acknowledgeIncident(inc.incident_id, 'Acknowledged from Monitoring Center');
      setActionMsg({ type: 'ok', text: `Incident acknowledged: ${inc.title}` });
      await loadAll();
    } catch (err) {
      setActionMsg({
        type: 'err',
        text: err instanceof Error ? err.message : 'Failed to acknowledge incident.',
      });
    }
  };

  const handleResolve = async (inc: MonitoringIncident) => {
    const notes = window.prompt('Resolution notes (optional):', 'Verified and resolved');
    if (notes === null) return;
    setActionMsg(null);
    try {
      await studioApi.resolveIncident(inc.incident_id, notes);
      setActionMsg({ type: 'ok', text: `Incident resolved: ${inc.title}` });
      await loadAll();
    } catch (err) {
      setActionMsg({
        type: 'err',
        text: err instanceof Error ? err.message : 'Failed to resolve incident.',
      });
    }
  };

  const handleRetryProject = async (projectId: number, projectTitle: string | null) => {
    if (
      !window.confirm(
        `Request safe retry via ProductionOrchestrator for "${projectTitle || `Project #${projectId}`}"? Prerequisite & retry limits will be enforced.`
      )
    ) {
      return;
    }
    setActionMsg(null);
    try {
      const res = await studioApi.retryProjectMonitoring(projectId);
      if (res.success) {
        setActionMsg({ type: 'ok', text: `Retry succeeded for ${projectTitle || `#${projectId}`}.` });
      } else {
        setActionMsg({
          type: 'err',
          text: res.error || 'Retry did not complete; check project state and logs.',
        });
      }
      await loadAll();
    } catch (err) {
      setActionMsg({
        type: 'err',
        text: err instanceof Error ? err.message : 'Retry request rejected by backend.',
      });
    }
  };

  const fmtMetric = (val: number | null | undefined, suffix = '') =>
    val === null || val === undefined ? '—' : `${val}${suffix}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2">
            <ShieldAlert className="h-6 w-6 text-purple-400" />
            Monitoring &amp; Reliability Center
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Pipeline observability, stuck-stage detection, deduplicated incidents, and safe orchestrator recovery.
          </p>
        </div>
        <button
          onClick={handleRunMonitoring}
          disabled={runningCycle}
          className="inline-flex items-center gap-2 rounded-lg bg-purple-600 hover:bg-purple-500 disabled:opacity-60 px-4 py-2 text-sm font-medium text-white transition"
        >
          <RefreshCw className={`h-4 w-4 ${runningCycle ? 'animate-spin' : ''}`} />
          Run Monitoring Cycle
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-300">
          {error}
        </div>
      )}

      {actionMsg && (
        <div
          className={`rounded-xl border p-4 text-sm ${
            actionMsg.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
          }`}
        >
          {actionMsg.text}
        </div>
      )}

      {/* A. System Overview */}
      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-3">
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Overall Status</p>
          <p className="text-lg font-bold text-white mt-1">{summary?.overall_status ?? (loading ? '...' : '—')}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Open Incidents</p>
          <p className="text-lg font-bold text-amber-300 mt-1">{summary?.incidents.open ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Critical</p>
          <p className="text-lg font-bold text-rose-400 mt-1">{summary?.incidents.critical ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Active Execs</p>
          <p className="text-lg font-bold text-sky-300 mt-1">{summary?.executions.active ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Stuck Stages</p>
          <p className="text-lg font-bold text-orange-300 mt-1">{summary?.executions.stuck_stages ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Failed Execs</p>
          <p className="text-lg font-bold text-rose-300 mt-1">{summary?.executions.failed ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Retry Exhausted</p>
          <p className="text-lg font-bold text-rose-300 mt-1">{summary?.executions.retry_exhausted ?? 0}</p>
        </div>
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
          <p className="text-xs text-slate-400">Worker Status</p>
          <p className="text-sm font-semibold text-slate-200 mt-1.5">
            {summary?.system.worker_status ?? 'UNKNOWN'}
          </p>
        </div>
      </div>

      {/* B. Reliability Metrics */}
      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <Activity className="h-4 w-4 text-purple-400" /> Reliability Metrics
          </h2>
          <span className="text-xs text-slate-400">
            Derived strictly from persisted executions (unavailable = —)
          </span>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Success Rate</p>
            <p className="text-base font-semibold text-emerald-400 mt-1">
              {fmtMetric(reliability?.success_rate_percent, '%')}
            </p>
          </div>
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Failure Rate</p>
            <p className="text-base font-semibold text-rose-400 mt-1">
              {fmtMetric(reliability?.stage_failure_rate_percent, '%')}
            </p>
          </div>
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Retry Rate</p>
            <p className="text-base font-semibold text-amber-300 mt-1">
              {fmtMetric(reliability?.retry_rate_percent, '%')}
            </p>
          </div>
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Avg Duration</p>
            <p className="text-base font-semibold text-white mt-1">
              {fmtMetric(reliability?.average_execution_duration_seconds, 's')}
            </p>
          </div>
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Pending Approvals</p>
            <p className="text-base font-semibold text-sky-300 mt-1">
              {reliability?.pending_approval_count ?? 0}
            </p>
          </div>
          <div className="rounded-lg bg-[#0b0d14] border border-slate-800 p-3">
            <p className="text-slate-400">Dispatch Failures</p>
            <p className="text-base font-semibold text-orange-300 mt-1">
              {reliability?.task_dispatch_failure_count ?? 0}
            </p>
          </div>
        </div>
      </div>

      {/* C. Incident Center */}
      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-amber-400" /> Incident Center
          </h2>
          <select
            aria-label="Filter incidents by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-1.5 text-xs text-slate-200"
          >
            <option value="">All Statuses</option>
            <option value="OPEN">OPEN</option>
            <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
            <option value="RESOLVED">RESOLVED</option>
          </select>
        </div>

        {loading ? (
          <p className="text-sm text-slate-400">Loading incidents...</p>
        ) : incidents.length === 0 ? (
          <p className="text-sm text-slate-400">No operational incidents recorded for the selected filter.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Severity</th>
                  <th className="py-2 pr-3">Type / Title</th>
                  <th className="py-2 pr-3">Project / Stage</th>
                  <th className="py-2 pr-3">Occurrences</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Last Seen</th>
                  <th className="py-2 text-right">Recovery Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {incidents.map((inc) => (
                  <tr key={inc.incident_id} className="align-top">
                    <td className="py-3 pr-3">
                      <span
                        className={`inline-block rounded border px-2 py-0.5 text-[11px] font-medium ${
                          SEVERITY_BADGE[inc.severity] || SEVERITY_BADGE.INFO
                        }`}
                      >
                        {inc.severity}
                      </span>
                    </td>
                    <td className="py-3 pr-3">
                      <p className="font-medium text-white">{inc.title}</p>
                      <p className="text-slate-400 mt-0.5">{inc.incident_type}</p>
                      {inc.sanitized_error && (
                        <p className="text-rose-300/90 mt-1 break-all">{inc.sanitized_error}</p>
                      )}
                    </td>
                    <td className="py-3 pr-3 text-slate-300">
                      <p>{inc.project_title || 'System'}</p>
                      <p className="text-slate-500">{inc.stage || '—'}</p>
                    </td>
                    <td className="py-3 pr-3 text-slate-200">{inc.occurrence_count}</td>
                    <td className="py-3 pr-3">
                      <span
                        className={`inline-block rounded border px-2 py-0.5 text-[11px] ${
                          STATUS_BADGE[inc.status] || STATUS_BADGE.OPEN
                        }`}
                      >
                        {inc.status}
                      </span>
                    </td>
                    <td className="py-3 pr-3 text-slate-400">
                      {new Date(inc.last_occurred_at).toLocaleString()}
                    </td>
                    <td className="py-3 text-right space-x-2 whitespace-nowrap">
                      {inc.status === 'OPEN' && (
                        <button
                          onClick={() => handleAcknowledge(inc)}
                          className="rounded bg-amber-600/20 border border-amber-500/40 px-2.5 py-1 text-amber-200 hover:bg-amber-600/30"
                        >
                          Acknowledge
                        </button>
                      )}
                      {inc.status !== 'RESOLVED' && (
                        <button
                          onClick={() => handleResolve(inc)}
                          className="rounded bg-emerald-600/20 border border-emerald-500/40 px-2.5 py-1 text-emerald-200 hover:bg-emerald-600/30"
                        >
                          Resolve
                        </button>
                      )}
                      {inc.project && inc.status !== 'RESOLVED' && (
                        <button
                          onClick={() => handleRetryProject(inc.project!, inc.project_title)}
                          className="inline-flex items-center gap-1 rounded bg-purple-600/20 border border-purple-500/40 px-2.5 py-1 text-purple-200 hover:bg-purple-600/30"
                        >
                          <RotateCcw className="h-3 w-3" /> Retry Stage
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* D. Execution Monitor */}
      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
        <h2 className="text-sm font-semibold text-white flex items-center gap-2">
          <Wrench className="h-4 w-4 text-sky-400" /> Execution Monitor
        </h2>
        {executions.length === 0 ? (
          <p className="text-sm text-slate-400">No agent executions recorded yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-3">Project</th>
                  <th className="py-2 pr-3">Stage / Agent</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Duration</th>
                  <th className="py-2 pr-3">Retries</th>
                  <th className="py-2 pr-3">Category / Error</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {executions.map((ex) => (
                  <tr key={ex.id}>
                    <td className="py-2.5 pr-3 text-slate-200">{ex.project_title || 'System'}</td>
                    <td className="py-2.5 pr-3">
                      <span className="text-white font-medium">{ex.stage}</span>
                      <span className="text-slate-400 block">{ex.agent_name}</span>
                    </td>
                    <td className="py-2.5 pr-3">
                      <span
                        className={`inline-flex items-center gap-1 ${
                          ex.status === 'COMPLETED'
                            ? 'text-emerald-400'
                            : ex.status === 'FAILED'
                            ? 'text-rose-400'
                            : 'text-sky-300'
                        }`}
                      >
                        {ex.status === 'COMPLETED' && <CheckCircle2 className="h-3 w-3" />}
                        {ex.status === 'RUNNING' && <Clock className="h-3 w-3" />}
                        {ex.status}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 text-slate-300">
                      {ex.duration_seconds !== null ? `${ex.duration_seconds}s` : '—'}
                    </td>
                    <td className="py-2.5 pr-3 text-slate-300">{ex.retry_count}</td>
                    <td className="py-2.5 pr-3 text-slate-400">
                      {ex.failure_category && <span className="text-amber-300 mr-2">[{ex.failure_category}]</span>}
                      {ex.error_summary || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* F. Recent Alert Log */}
      <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-3">
        <h2 className="text-sm font-semibold text-white">Alert &amp; Notification Log</h2>
        {!summary?.recent_alerts?.length ? (
          <p className="text-xs text-slate-400">No monitoring alerts emitted yet.</p>
        ) : (
          <ul className="space-y-2 text-xs">
            {summary.recent_alerts.map((al) => (
              <li
                key={al.id}
                className="flex items-center justify-between rounded-lg bg-[#0b0d14] border border-slate-800 px-3 py-2"
              >
                <div>
                  <span className="font-medium text-white">{al.title}</span>
                  <span className="ml-2 text-slate-400">({al.channel} · {al.status})</span>
                </div>
                <span className="text-slate-500">{new Date(al.created_at).toLocaleString()}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
