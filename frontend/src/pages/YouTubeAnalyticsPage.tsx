import React, { useCallback, useEffect, useState } from 'react';
import { BarChart3, Lightbulb, RefreshCw, ShieldAlert } from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  AnalyticsInsight,
  AnalyticsOverviewResponse,
  AnalyticsSyncJob,
  AnalyticsVideoRow,
} from '../types/studio';

export const YouTubeAnalyticsPage: React.FC = () => {
  const [overview, setOverview] = useState<AnalyticsOverviewResponse | null>(null);
  const [videos, setVideos] = useState<AnalyticsVideoRow[]>([]);
  const [insights, setInsights] = useState<AnalyticsInsight[]>([]);
  const [syncHistory, setSyncHistory] = useState<AnalyticsSyncJob[]>([]);
  const [comparison, setComparison] = useState<{
    by_format: Record<string, { video_count: number; total_views: number | null; avg_views: number | null }>;
    by_language: Record<string, { video_count: number; total_views: number | null; avg_views: number | null }>;
  } | null>(null);

  const [formatFilter, setFormatFilter] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [ov, vids, ins, hist, comp] = await Promise.all([
        studioApi.getAnalyticsOverview(startDate || undefined, endDate || undefined),
        studioApi.getAnalyticsVideos(formatFilter || undefined),
        studioApi.getAnalyticsInsights(),
        studioApi.getAnalyticsSyncHistory(),
        studioApi.getAnalyticsComparison(),
      ]);
      setOverview(ov);
      setVideos(vids);
      setInsights(ins);
      setSyncHistory(hist);
      setComparison(
        comp as {
          by_format: Record<string, { video_count: number; total_views: number | null; avg_views: number | null }>;
          by_language: Record<string, { video_count: number; total_views: number | null; avg_views: number | null }>;
        }
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load analytics');
    } finally {
      setLoading(false);
    }
  }, [endDate, formatFilter, startDate]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSync = async () => {
    setBusy(true);
    setError('');
    try {
      await studioApi.syncAnalytics(startDate || undefined, endDate || undefined);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Analytics sync failed');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateInsights = async () => {
    setBusy(true);
    setError('');
    try {
      await studioApi.generateAnalyticsInsights();
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Insight generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleUpgradeScope = async () => {
    setBusy(true);
    try {
      const res = await studioApi.connectYouTube();
      window.open(res.authorization_url, '_blank', 'noopener,noreferrer');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start OAuth re-consent');
    } finally {
      setBusy(false);
    }
  };

  const fmtVal = (v: number | null | undefined, suffix = '') =>
    v === null || v === undefined ? '—' : `${v.toLocaleString()}${suffix}`;

  const metrics = overview?.metrics;
  const integration = overview?.integration;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">YouTube Analytics</h1>
          <p className="text-sm text-slate-400">
            Channel &amp; video performance, Shorts vs long-form intelligence, and advisory recommendations
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            className="rounded-lg bg-[#131726] border border-slate-700 px-2.5 py-1.5 text-xs text-white"
          />
          <input
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="rounded-lg bg-[#131726] border border-slate-700 px-2.5 py-1.5 text-xs text-white"
          />
          <button
            disabled={busy}
            onClick={() => void handleSync()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-3.5 py-2 text-xs font-semibold text-white"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
            Sync Analytics
          </button>
          <button
            disabled={busy}
            onClick={() => void handleGenerateInsights()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3.5 py-2 text-xs font-medium text-slate-200"
          >
            <Lightbulb className="h-3.5 w-3.5 text-amber-400" />
            Generate Insights
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {integration && integration.integration_status !== 'connected' && (
        <div className="rounded-xl bg-amber-950/30 border border-amber-700/50 p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2.5 text-amber-200">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>
              YouTube Analytics Status: <strong>{integration.integration_status}</strong>. Connect or upgrade
              OAuth permissions (`yt-analytics.readonly`) to synchronize live channel data.
            </span>
          </div>
          <button
            disabled={busy}
            onClick={() => void handleUpgradeScope()}
            className="rounded-lg bg-amber-500/20 border border-amber-500/40 px-3 py-1.5 font-medium text-amber-200"
          >
            Authorize Analytics Scope
          </button>
        </div>
      )}

      {loading ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          Loading YouTube Analytics...
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
              <p className="text-xs text-slate-400">Total Views</p>
              <p className="mt-1 text-2xl font-bold text-white">{fmtVal(metrics?.total_views)}</p>
            </div>
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
              <p className="text-xs text-slate-400">Watch Time (min)</p>
              <p className="mt-1 text-2xl font-bold text-purple-400">
                {fmtVal(metrics?.total_watch_time_minutes)}
              </p>
            </div>
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
              <p className="text-xs text-slate-400">Avg View Duration / %</p>
              <p className="mt-1 text-lg font-bold text-blue-400">
                {fmtVal(metrics?.average_view_duration_seconds, 's')} ·{' '}
                {fmtVal(metrics?.average_view_percentage, '%')}
              </p>
            </div>
            <div className="rounded-xl bg-[#131726] border border-slate-800 p-4">
              <p className="text-xs text-slate-400">Subscribers (+ / -)</p>
              <p className="mt-1 text-lg font-bold text-emerald-400">
                +{fmtVal(metrics?.subscribers_gained)} / -{fmtVal(metrics?.subscribers_lost)}
              </p>
            </div>
          </div>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-white flex items-center gap-2">
                <BarChart3 className="h-4 w-4 text-purple-400" /> Video Leaderboard
              </h2>
              <select
                value={formatFilter}
                onChange={(e) => setFormatFilter(e.target.value)}
                className="rounded-lg bg-[#131726] border border-slate-700 px-3 py-1.5 text-xs text-white"
              >
                <option value="">All Formats</option>
                <option value="shorts">Shorts</option>
                <option value="long_form">Long-form</option>
                <option value="other">Other</option>
              </select>
            </div>

            <div className="rounded-xl bg-[#131726] border border-slate-800 overflow-x-auto">
              {videos.length > 0 ? (
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900/70 text-slate-400">
                    <tr>
                      <th className="px-4 py-3">Title</th>
                      <th className="px-4 py-3">Format</th>
                      <th className="px-4 py-3">Language</th>
                      <th className="px-4 py-3">Views</th>
                      <th className="px-4 py-3">Reach / Engagement (Est.)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {videos.map((v) => (
                      <tr key={v.id} className="text-slate-300">
                        <td className="px-4 py-2.5 font-medium">{v.title}</td>
                        <td className="px-4 py-2.5">{v.content_format}</td>
                        <td className="px-4 py-2.5">{v.language}</td>
                        <td className="px-4 py-2.5">{fmtVal(v.latest_snapshot?.views)}</td>
                        <td className="px-4 py-2.5">
                          {fmtVal(v.performance_profile?.reach_score)} /{' '}
                          {fmtVal(v.performance_profile?.engagement_score)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="p-6 text-center text-xs text-slate-500">
                  No published YouTube videos recorded yet.
                </div>
              )}
            </div>
          </section>

          {comparison && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2 text-xs">
                <h3 className="text-sm font-semibold text-white">Shorts vs Long-Form</h3>
                {Object.keys(comparison.by_format).length === 0 ? (
                  <p className="text-slate-500">No format data yet.</p>
                ) : (
                  Object.entries(comparison.by_format).map(([fmt, stats]) => (
                    <div key={fmt} className="flex justify-between text-slate-300">
                      <span>{fmt} ({stats.video_count})</span>
                      <span>Avg views: {fmtVal(stats.avg_views)}</span>
                    </div>
                  ))
                )}
              </div>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2 text-xs">
                <h3 className="text-sm font-semibold text-white">Performance by Language</h3>
                {Object.keys(comparison.by_language).length === 0 ? (
                  <p className="text-slate-500">No language data yet.</p>
                ) : (
                  Object.entries(comparison.by_language).map(([lang, stats]) => (
                    <div key={lang} className="flex justify-between text-slate-300">
                      <span>{lang} ({stats.video_count})</span>
                      <span>Avg views: {fmtVal(stats.avg_views)}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          <section className="space-y-3">
            <h2 className="text-lg font-semibold text-white">Advisory Insights &amp; Recommendations</h2>
            {insights.length === 0 ? (
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-6 text-center text-xs text-slate-500">
                No insights generated yet. Sync analytics and click &ldquo;Generate Insights&rdquo;.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {insights.map((ins) => (
                  <div key={ins.id} className="rounded-xl bg-[#131726] border border-slate-800 p-4 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-white">{ins.title}</h3>
                      <span className="rounded-full bg-purple-500/15 px-2 py-0.5 text-[10px] text-purple-300">
                        {ins.confidence_level} confidence
                      </span>
                    </div>
                    <p className="text-slate-300">{ins.summary}</p>
                    <p className="text-slate-400">
                      <strong>Experiment:</strong> {ins.suggested_experiment}
                    </p>
                    <p className="text-[11px] text-slate-500">{ins.limitations}</p>
                  </div>
                ))}
              </div>
            )}
          </section>

          {syncHistory.length > 0 && (
            <section className="space-y-2">
              <h2 className="text-sm font-semibold text-white">Sync History</h2>
              <div className="rounded-xl bg-[#131726] border border-slate-800 p-3 space-y-1 text-xs">
                {syncHistory.slice(0, 5).map((j) => (
                  <div key={j.id} className="flex justify-between text-slate-400">
                    <span>
                      Job #{j.id} ({j.start_date} → {j.end_date}) · {j.status} [{j.integration_status}]
                    </span>
                    <span>{j.records_synced} records</span>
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
