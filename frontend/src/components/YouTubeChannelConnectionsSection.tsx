import React, { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, KeyRound, Link2, ShieldAlert } from 'lucide-react';
import { studioApi } from '../api/client';
import type { YouTubeChannelsResponse } from '../types/studio';

export const YouTubeChannelConnectionsSection: React.FC = () => {
  const [data, setData] = useState<YouTubeChannelsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    studioApi
      .getYouTubeChannels()
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load YouTube channels');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const channels = data?.channels ?? [];
  const connectedCount = channels.filter((c) => c.status === 'connected' && !c.token_expired).length;

  return (
    <section className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-white flex items-center gap-2">
            <Link2 className="h-4 w-4 text-purple-400" />
            YouTube Channel Connections
          </h3>
          <p className="text-xs text-slate-400">
            Channel-specific encrypted OAuth 2.0 foundation · External publishing disabled in Phase E.7.54
          </p>
        </div>

        <button
          type="button"
          disabled
          title="OAuth connection activation is scheduled for a future phase"
          className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/60 px-3.5 py-2 text-xs font-semibold text-slate-400 cursor-not-allowed"
        >
          <KeyRound className="h-3.5 w-3.5" />
          Connect YouTube Channel (OAuth Pending)
        </button>
      </div>

      {loading ? (
        <p className="text-xs text-slate-400">Checking channel connections...</p>
      ) : error ? (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      ) : (
        <>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3">
              <p className="text-slate-400">Connection State</p>
              <p className={`font-semibold mt-1 ${connectedCount > 0 ? 'text-emerald-400' : 'text-amber-300'}`}>
                {connectedCount > 0 ? `Connected (${connectedCount})` : 'Disconnected — No Verified Channel'}
              </p>
            </div>
            <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3">
              <p className="text-slate-400">OAuth Client Configuration</p>
              <p className={`font-semibold mt-1 ${data?.oauth_configured ? 'text-emerald-400' : 'text-slate-300'}`}>
                {data?.oauth_configured ? 'Client Secrets Configured' : 'Not Configured in Staging'}
              </p>
            </div>
            <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3">
              <p className="text-slate-400">Required Permissions</p>
              <p className="text-slate-300 mt-1 truncate" title={(data?.required_scopes ?? []).join(', ')}>
                {(data?.required_scopes ?? []).map((s) => s.split('/').pop()).join(', ') || 'youtube.upload'}
              </p>
            </div>
          </div>

          {channels.length === 0 ? (
            <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-4 text-xs text-slate-400 flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-amber-400 shrink-0" />
              No YouTube channels are connected. OAuth authorization will remain disabled until explicitly enabled.
            </div>
          ) : (
            <div className="space-y-2.5">
              {channels.map((ch) => {
                const healthy = ch.status === 'connected' && !ch.token_expired;
                return (
                  <div
                    key={ch.id}
                    className="rounded-lg border border-slate-800 bg-[#0b0d14] p-3.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs"
                  >
                    <div className="space-y-0.5">
                      <p className="font-semibold text-white">
                        {ch.channel_title || ch.channel_id}{' '}
                        <span className="text-slate-500 font-mono">({ch.channel_id})</span>
                      </p>
                      <p className="text-slate-400">
                        Token:{' '}
                        {ch.token_expired
                          ? 'Expired'
                          : ch.token_expires_at
                          ? `Valid until ${new Date(ch.token_expires_at).toLocaleString()}`
                          : 'No expiry recorded'}{' '}
                        · Last verified:{' '}
                        {ch.last_verified_at ? new Date(ch.last_verified_at).toLocaleString() : 'Never'}
                      </p>
                    </div>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                        healthy
                          ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                          : 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                      }`}
                    >
                      {healthy ? <CheckCircle2 className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}
                      {ch.token_expired && ch.status === 'connected' ? 'Token Expired' : ch.status}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}
    </section>
  );
};
