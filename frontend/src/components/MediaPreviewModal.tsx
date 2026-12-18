import React, { useEffect } from 'react';
import { X } from 'lucide-react';
import { AudioPlayer } from './AudioPlayer';
import { VideoPlayer } from './VideoPlayer';

export interface MediaPreviewTarget {
  type: 'audio' | 'video';
  src: string;
  title: string;
  projectTitle: string;
  versionLabel: string;
  resolution?: string;
  isApproved?: boolean;
  isActive?: boolean;
  fileAvailable?: boolean;
  durationHint?: number;
  initialTime?: number;
  downloadUrl?: string;
}

interface MediaPreviewModalProps {
  target: MediaPreviewTarget | null;
  onClose: () => void;
}

export const MediaPreviewModal: React.FC<MediaPreviewModalProps> = ({ target, onClose }) => {
  useEffect(() => {
    if (!target) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [target, onClose]);

  if (!target) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Media preview: ${target.title}`}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-3 sm:p-6"
      onClick={onClose}
    >
      <div
        className="w-full max-w-5xl max-h-[92vh] overflow-y-auto rounded-2xl border border-slate-700 bg-[#111420] p-4 sm:p-6 space-y-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-purple-400">
              {target.type === 'video' ? 'Video Master Preview' : 'Audio Master Preview'}
            </p>
            <h2 className="text-base sm:text-lg font-bold text-white truncate">
              {target.projectTitle} · {target.title}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close media preview"
            className="rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 p-2 text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {target.type === 'video' ? (
          <VideoPlayer
            src={target.src}
            title={target.title}
            projectTitle={target.projectTitle}
            versionLabel={target.versionLabel}
            resolution={target.resolution}
            isActive={target.isActive}
            fileAvailable={target.fileAvailable}
            durationHint={target.durationHint}
            initialTime={target.initialTime}
            downloadUrl={target.downloadUrl}
          />
        ) : (
          <AudioPlayer
            src={target.src}
            title={target.title}
            projectTitle={target.projectTitle}
            versionLabel={target.versionLabel}
            isApproved={target.isApproved}
            fileAvailable={target.fileAvailable}
            durationHint={target.durationHint}
            initialTime={target.initialTime}
            downloadUrl={target.downloadUrl}
          />
        )}
      </div>
    </div>
  );
};
