import React, { useEffect, useState } from 'react';
import { studioApi } from '../api/client';

interface StageWorkspacePageProps {
  title: string;
  description: string;
  endpoint: string;
  targetPhase: number;
}

export const StageWorkspacePage: React.FC<StageWorkspacePageProps> = ({
  title,
  description,
  endpoint,
  targetPhase,
}) => {
  const [items, setItems] = useState<Record<string, unknown>[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setLoading(true);
    setError('');
    studioApi
      .getStageItems(endpoint)
      .then(setItems)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load stage records'))
      .finally(() => setLoading(false));
  }, [endpoint]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">{title}</h1>
          <p className="text-sm text-slate-400">{description}</p>
        </div>
        <span className="rounded-full bg-purple-500/15 border border-purple-500/30 px-3 py-1 text-xs font-medium text-purple-300">
          Integration Target: Phase {targetPhase}
        </span>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      <div className="rounded-xl bg-[#131726] border border-slate-800 p-6">
        {loading ? (
          <p className="text-sm text-slate-400">Loading records from `/api/v1/{endpoint}/`...</p>
        ) : items.length > 0 ? (
          <pre className="text-xs text-slate-300 overflow-x-auto">
            {JSON.stringify(items, null, 2)}
          </pre>
        ) : (
          <p className="text-sm text-slate-400">
            No records in `{endpoint}` yet. Database model and REST endpoint are active and ready for Phase {targetPhase} automation.
          </p>
        )}
      </div>
    </div>
  );
};
