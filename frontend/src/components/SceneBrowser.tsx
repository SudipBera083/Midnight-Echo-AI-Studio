import React, { useState } from 'react';
import { Camera, Clock, Compass, Film } from 'lucide-react';
import type { ProjectWorkspaceScene } from '../types/studio';
import { formatMediaTime } from './AudioPlayer';

export interface SceneBrowserProps {
  scenes: ProjectWorkspaceScene[];
  onJumpToTimeline: (timeSeconds: number) => void;
}

export const SceneBrowser: React.FC<SceneBrowserProps> = ({ scenes, onJumpToTimeline }) => {
  const [expandedId, setExpandedId] = useState<number | null>(scenes[0]?.id ?? null);

  if (scenes.length === 0) {
    return (
      <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-4 text-xs text-slate-400">
        No storyboard scenes recorded for this project.
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
      {scenes.map((sc) => {
        const isOpen = expandedId === sc.id;
        return (
          <div
            key={sc.id}
            className={`rounded-xl border transition ${
              isOpen ? 'border-purple-500/60 bg-[#111420]' : 'border-slate-800 bg-[#0b0d14]'
            } p-3.5 space-y-2.5`}
          >
            <button
              type="button"
              onClick={() => setExpandedId(isOpen ? null : sc.id)}
              aria-expanded={isOpen}
              className="w-full text-left space-y-1"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-bold text-purple-300">Scene {sc.scene_number}</span>
                <span className="text-[11px] tabular-nums text-slate-400 inline-flex items-center gap-1">
                  <Clock className="h-3 w-3" />
                  {formatMediaTime(sc.start_time_seconds)}–{formatMediaTime(sc.end_time_seconds)}
                </span>
              </div>
              <p className="text-sm font-semibold text-white">{sc.scene_title}</p>
              <div className="flex flex-wrap gap-1.5 text-[10px] text-slate-400">
                {sc.narrative_purpose && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5">{sc.narrative_purpose}</span>
                )}
                {sc.camera_movement && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 inline-flex items-center gap-1">
                    <Camera className="h-2.5 w-2.5" />
                    {sc.camera_movement}
                  </span>
                )}
                <span className="rounded bg-slate-900 border border-slate-800 px-1.5 py-0.5">
                  {sc.preview_source === 'storyboard' ? 'Storyboard Asset' : 'No Storyboard Image'}
                </span>
              </div>
            </button>

            {isOpen && (
              <div className="border-t border-slate-800 pt-2.5 space-y-2 text-xs">
                <p className="text-slate-300 leading-relaxed">{sc.visual_description}</p>
                {sc.emotional_intensity && (
                  <p className="text-[11px] text-slate-400 inline-flex items-center gap-1">
                    <Compass className="h-3 w-3 text-amber-300" />
                    Mood/Intensity: {sc.emotional_intensity}
                  </p>
                )}
                <div>
                  <button
                    type="button"
                    onClick={() => onJumpToTimeline(sc.start_time_seconds)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600/20 hover:bg-purple-600/30 border border-purple-500/30 px-3 py-1.5 text-xs font-semibold text-purple-200"
                  >
                    <Film className="h-3.5 w-3.5" />
                    Jump to {formatMediaTime(sc.start_time_seconds)} in Video
                  </button>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};
