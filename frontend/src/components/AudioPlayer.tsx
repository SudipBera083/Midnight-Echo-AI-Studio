import React, { useEffect, useRef, useState } from 'react';
import {
  Download,
  Maximize2,
  Pause,
  Play,
  Volume2,
  VolumeX,
} from 'lucide-react';

export function formatMediaTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export interface AudioPlayerProps {
  src: string;
  title: string;
  projectTitle: string;
  versionLabel: string;
  isApproved?: boolean;
  fileAvailable?: boolean;
  durationHint?: number;
  initialTime?: number;
  downloadUrl?: string;
  onExpand?: (currentTime: number) => void;
  compact?: boolean;
}

export const AudioPlayer: React.FC<AudioPlayerProps> = ({
  src,
  title,
  projectTitle,
  versionLabel,
  isApproved = false,
  fileAvailable = true,
  durationHint = 0,
  initialTime = 0,
  downloadUrl,
  onExpand,
  compact = false,
}) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(initialTime);
  const [duration, setDuration] = useState(durationHint);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;
    el.volume = volume;
    el.muted = muted;
  }, [volume, muted]);

  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
  }, [playbackRate]);

  const togglePlay = async () => {
    const el = audioRef.current;
    if (!el || !fileAvailable) return;
    setError('');
    if (el.paused) {
      try {
        await el.play();
        setPlaying(true);
      } catch {
        setError('Playback failed or requires an active authenticated session.');
        setPlaying(false);
      }
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  const handleSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const next = Number(e.target.value);
    setCurrentTime(next);
    if (audioRef.current) {
      audioRef.current.currentTime = next;
    }
  };

  const handleLoadedMetadata = () => {
    const el = audioRef.current;
    if (!el) return;
    if (Number.isFinite(el.duration) && el.duration > 0) {
      setDuration(el.duration);
    }
    if (initialTime > 0 && initialTime < (el.duration || durationHint || 9999)) {
      el.currentTime = initialTime;
      setCurrentTime(initialTime);
    }
    setLoading(false);
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0b0d14] p-3.5 space-y-2.5">
      <audio
        ref={audioRef}
        src={fileAvailable ? src : undefined}
        preload="metadata"
        onLoadStart={() => setLoading(true)}
        onLoadedMetadata={handleLoadedMetadata}
        onCanPlay={() => setLoading(false)}
        onTimeUpdate={() => setCurrentTime(audioRef.current?.currentTime ?? 0)}
        onEnded={() => setPlaying(false)}
        onError={() => {
          setLoading(false);
          setPlaying(false);
          setError('Unable to load audio stream. Verify session or file availability.');
        }}
      />

      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-white truncate">{title}</span>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
              {versionLabel}
            </span>
            {isApproved && (
              <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                Approved
              </span>
            )}
          </div>
          <p className="text-[11px] text-slate-400 truncate">{projectTitle}</p>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {downloadUrl && fileAvailable && (
            <a
              href={downloadUrl}
              download
              title="Download audio file"
              aria-label={`Download ${title}`}
              className="rounded-md border border-slate-700 bg-slate-800/70 hover:bg-slate-700 p-1.5 text-slate-300"
            >
              <Download className="h-3.5 w-3.5" />
            </a>
          )}
          {onExpand && (
            <button
              type="button"
              onClick={() => onExpand(currentTime)}
              title="Expand audio player"
              aria-label={`Expand ${title}`}
              className="rounded-md border border-slate-700 bg-slate-800/70 hover:bg-slate-700 p-1.5 text-slate-300"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {!fileAvailable ? (
        <p className="text-xs text-amber-300">Audio file is missing on disk.</p>
      ) : error ? (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      ) : (
        <>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => void togglePlay()}
              aria-label={playing ? `Pause ${title}` : `Play ${title}`}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-purple-600 hover:bg-purple-500 text-white"
            >
              {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5 ml-0.5" />}
            </button>

            <span className="text-[11px] tabular-nums text-slate-400 w-9 text-right">
              {formatMediaTime(currentTime)}
            </span>
            <input
              type="range"
              aria-label={`Seek ${title}`}
              min={0}
              max={duration || 100}
              step={0.1}
              value={Math.min(currentTime, duration || 100)}
              onChange={handleSeek}
              className="flex-1 accent-purple-500 cursor-pointer h-1.5"
            />
            <span className="text-[11px] tabular-nums text-slate-400 w-9">
              {formatMediaTime(duration)}
            </span>
          </div>

          {!compact && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px] text-slate-400">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setMuted((m) => !m)}
                  aria-label={muted ? 'Unmute audio' : 'Mute audio'}
                  className="text-slate-300 hover:text-white"
                >
                  {muted || volume === 0 ? (
                    <VolumeX className="h-3.5 w-3.5" />
                  ) : (
                    <Volume2 className="h-3.5 w-3.5" />
                  )}
                </button>
                <input
                  type="range"
                  aria-label="Audio volume"
                  min={0}
                  max={1}
                  step={0.05}
                  value={muted ? 0 : volume}
                  onChange={(e) => {
                    setMuted(false);
                    setVolume(Number(e.target.value));
                  }}
                  className="w-20 accent-purple-500 h-1"
                />
              </div>

              <div className="flex items-center gap-2">
                {loading && <span className="text-slate-500">Loading...</span>}
                <select
                  aria-label="Audio playback speed"
                  value={playbackRate}
                  onChange={(e) => setPlaybackRate(Number(e.target.value))}
                  className="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 text-[11px] text-slate-200"
                >
                  <option value={0.75}>0.75x</option>
                  <option value={1}>1x</option>
                  <option value={1.25}>1.25x</option>
                  <option value={1.5}>1.5x</option>
                </select>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
