import React from 'react';
import type { ProjectWorkspaceScene } from '../types/studio';
import { formatMediaTime } from './AudioPlayer';

export interface VideoTimelineProps {
  duration: number;
  currentTime: number;
  activeMasterLabel: string;
  scenes: ProjectWorkspaceScene[];
  onSeek: (timeSeconds: number) => void;
}

export const VideoTimeline: React.FC<VideoTimelineProps> = ({
  duration,
  currentTime,
  activeMasterLabel,
  scenes,
  onSeek,
}) => {
  const safeDuration = duration > 0 ? duration : scenes[scenes.length - 1]?.end_time_seconds || 1;
  const progressPct = Math.min(100, Math.max(0, (currentTime / safeDuration) * 100));

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0b0d14] p-3.5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-white">Video Timeline</span>
          <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
            {activeMasterLabel}
          </span>
        </div>
        <span className="tabular-nums text-slate-400">
          {formatMediaTime(currentTime)} / {formatMediaTime(safeDuration)} ({scenes.length} scenes)
        </span>
      </div>

      {/* Progress & Scene Boundaries */}
      <div className="relative h-8 rounded-lg bg-slate-900 border border-slate-800 overflow-hidden">
        <div
          className="absolute inset-y-0 left-0 bg-purple-600/25 pointer-events-none"
          style={{ width: `${progressPct}%` }}
        />
        <div
          className="absolute inset-y-0 w-0.5 bg-amber-300 z-20 pointer-events-none"
          style={{ left: `${progressPct}%` }}
        />

        {scenes.map((sc) => {
          const leftPct = (sc.start_time_seconds / safeDuration) * 100;
          const widthPct = Math.max(
            2,
            ((sc.end_time_seconds - sc.start_time_seconds) / safeDuration) * 100
          );
          const isCurrent =
            currentTime >= sc.start_time_seconds && currentTime < sc.end_time_seconds;
          return (
            <button
              key={sc.id}
              type="button"
              onClick={() => onSeek(sc.start_time_seconds)}
              title={`Scene ${sc.scene_number}: ${sc.scene_title} (${formatMediaTime(
                sc.start_time_seconds
              )}–${formatMediaTime(sc.end_time_seconds)})`}
              aria-label={`Seek to Scene ${sc.scene_number}: ${sc.scene_title}`}
              style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
              className={`absolute inset-y-0 border-r border-slate-800/90 text-[10px] font-semibold flex items-center justify-center transition ${
                isCurrent
                  ? 'bg-purple-500/35 text-white'
                  : 'hover:bg-slate-800/80 text-slate-400'
              }`}
            >
              S{sc.scene_number}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
        {scenes.map((sc) => (
          <button
            key={sc.id}
            type="button"
            onClick={() => onSeek(sc.start_time_seconds)}
            className="rounded-md border border-slate-800 bg-[#111420] hover:border-purple-500/50 px-2 py-1 text-[10px] text-slate-300"
          >
            <span className="font-semibold text-purple-300">S{sc.scene_number}</span>{' '}
            {formatMediaTime(sc.start_time_seconds)} · {sc.scene_title}
          </button>
        ))}
      </div>
    </div>
  );
};
