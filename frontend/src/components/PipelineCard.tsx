import React from 'react';
import { Check, Pause, Play, RotateCcw, XCircle } from 'lucide-react';
import type { ProductionProject } from '../types/studio';

interface PipelineCardProps {
  project: ProductionProject;
  stages: string[];
  onAction: (id: number, action: 'pause' | 'resume' | 'retry' | 'cancel' | 'approve') => void;
  busy?: boolean;
}

export const PipelineCard: React.FC<PipelineCardProps> = ({
  project,
  stages,
  onAction,
  busy = false,
}) => {
  const activeStage = stages.includes(project.current_state)
    ? project.current_state
    : project.previous_state;
  const activeIndex = stages.indexOf(activeStage);

  return (
    <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h3 className="text-lg font-semibold text-white">{project.title}</h3>
            <span className="rounded-full bg-purple-500/15 border border-purple-500/30 px-2.5 py-0.5 text-xs font-medium text-purple-300">
              {project.current_state}
            </span>
            {project.final_approved && (
              <span className="rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
                Approved
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-slate-400">
            ID: {project.production_id} · {project.language} · {project.target_genre || 'Unspecified genre'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            disabled={busy || project.current_state === 'PAUSED' || project.current_state === 'CANCELLED'}
            onClick={() => onAction(project.id, 'pause')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-slate-200 transition"
          >
            <Pause className="h-3.5 w-3.5" /> Pause
          </button>
          <button
            disabled={busy || project.current_state !== 'PAUSED'}
            onClick={() => onAction(project.id, 'resume')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-blue-300 transition"
          >
            <Play className="h-3.5 w-3.5" /> Resume
          </button>
          <button
            disabled={busy || !['FAILED', 'PAUSED', 'WAITING_FOR_USER'].includes(project.current_state)}
            onClick={() => onAction(project.id, 'retry')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600/20 hover:bg-amber-600/30 border border-amber-500/30 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-amber-300 transition"
          >
            <RotateCcw className="h-3.5 w-3.5" /> Retry
          </button>
          <button
            disabled={busy || project.final_approved}
            onClick={() => onAction(project.id, 'approve')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-emerald-300 transition"
          >
            <Check className="h-3.5 w-3.5" /> Approve
          </button>
          <button
            disabled={busy || project.current_state === 'CANCELLED'}
            onClick={() => onAction(project.id, 'cancel')}
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600/20 hover:bg-rose-600/30 border border-rose-500/30 disabled:opacity-40 px-3 py-1.5 text-xs font-medium text-rose-300 transition"
          >
            <XCircle className="h-3.5 w-3.5" /> Cancel
          </button>
        </div>
      </div>

      {project.error_message && (
        <div className="rounded-lg bg-rose-950/40 border border-rose-800/50 px-3 py-2 text-xs text-rose-300">
          {project.error_message}
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-1.5">
        {stages.map((stage, idx) => {
          const isDone = activeIndex > idx;
          const isCurrent = activeIndex === idx;
          return (
            <div
              key={stage}
              className={`rounded-md px-2 py-1.5 text-[10px] font-medium truncate border ${
                isCurrent
                  ? 'bg-purple-600/25 border-purple-500 text-purple-200'
                  : isDone
                  ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300'
                  : 'bg-slate-900/70 border-slate-800 text-slate-500'
              }`}
              title={stage}
            >
              {idx + 1}. {stage.replace(/_/g, ' ')}
            </div>
          );
        })}
      </div>
    </div>
  );
};
