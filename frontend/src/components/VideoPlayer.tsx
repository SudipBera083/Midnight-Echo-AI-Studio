import React, { useEffect, useRef, useState } from 'react';
import {
  Download,
  Fullscreen,
  Maximize2,
  Pause,
  Play,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { formatMediaTime } from './AudioPlayer';

export interface VideoPlayerProps {
  src: string;
  title: string;
  projectTitle: string;
  versionLabel: string;
  resolution?: string;
  isActive?: boolean;
  fileAvailable?: boolean;
  durationHint?: number;
  initialTime?: number;
  seekRequest?: { time: number; seq: number } | null;
  onTimeChange?: (time: number) => void;
  onPlayStart?: () => void;
  externalPauseToken?: number;
  downloadUrl?: string;
  onExpand?: (currentTime: number) => void;
}

export const VideoPlayer: React.FC<VideoPlayerProps> = ({
  src,
  title,
  projectTitle,
  versionLabel,
  resolution = '',
  isActive = false,
  fileAvailable = true,
  durationHint = 0,
  initialTime = 0,
  seekRequest = null,
  onTimeChange,
  onPlayStart,
  externalPauseToken = 0,
  downloadUrl,
  onExpand,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(initialTime);
  const [duration, setDuration] = useState(durationHint);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.volume = volume;
    el.muted = muted;
  }, [volume, muted]);

  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
  }, [playbackRate]);

  useEffect(() => {
    if (seekRequest && videoRef.current) {
      videoRef.current.currentTime = seekRequest.time;
      setCurrentTime(seekRequest.time);
      onTimeChange?.(seekRequest.time);
    }
  }, [seekRequest, onTimeChange]);

  useEffect(() => {
    if (externalPauseToken > 0 && videoRef.current && !videoRef.current.paused) {
      videoRef.current.pause();
      setPlaying(false);
    }
  }, [externalPauseToken]);

  const togglePlay = async () => {
    const el = videoRef.current;
    if (!el || !fileAvailable) return;
    setError('');
    if (el.paused) {
      onPlayStart?.();
      try {
        await el.play();
        setPlaying(true);
      } catch {
        setError('Video playback failed or requires an active authenticated session.');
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
    if (videoRef.current) {
      videoRef.current.currentTime = next;
    }
  };

  const handleFullscreen = () => {
    const el = videoRef.current;
    if (el && typeof el.requestFullscreen === 'function') {
      void el.requestFullscreen();
    }
  };

  const handleLoadedMetadata = () => {
    const el = videoRef.current;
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
    <div className="rounded-xl border border-slate-800 bg-[#0b0d14] overflow-hidden">
      <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-slate-800/80">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-white truncate">{title}</span>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
              {versionLabel}
            </span>
            {resolution && (
              <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-[10px] font-medium text-blue-300">
                {resolution}
              </span>
            )}
            {isActive && (
              <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                Active Master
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
              title="Download video master"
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
              title="Expand video preview"
              aria-label={`Expand ${title}`}
              className="rounded-md border border-slate-700 bg-slate-800/70 hover:bg-slate-700 p-1.5 text-slate-300"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {!fileAvailable ? (
        <div className="p-4 text-xs text-amber-300">Video master file is missing on disk.</div>
      ) : (
        <>
          <div className="aspect-video bg-black relative">
            <video
              ref={videoRef}
              src={src}
              preload="metadata"
              playsInline
              onLoadStart={() => setLoading(true)}
              onLoadedMetadata={handleLoadedMetadata}
              onCanPlay={() => setLoading(false)}
              onTimeUpdate={() => {
                const t = videoRef.current?.currentTime ?? 0;
                setCurrentTime(t);
                onTimeChange?.(t);
              }}
              onEnded={() => setPlaying(false)}
              onError={() => {
                setLoading(false);
                setPlaying(false);
                setError('Unable to load video stream (H.264/AAC). Verify session or file.');
              }}
              className="w-full h-full object-contain"
            />
          </div>

          {error ? (
            <p role="alert" className="p-3 text-xs text-red-300">
              {error}
            </p>
          ) : (
            <div className="p-3 space-y-2">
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

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setMuted((m) => !m)}
                    aria-label={muted ? 'Unmute video' : 'Mute video'}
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
                    aria-label="Video volume"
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
                    aria-label="Video playback speed"
                    value={playbackRate}
                    onChange={(e) => setPlaybackRate(Number(e.target.value))}
                    className="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 text-[11px] text-slate-200"
                  >
                    <option value={0.75}>0.75x</option>
                    <option value={1}>1x</option>
                    <option value={1.25}>1.25x</option>
                    <option value={1.5}>1.5x</option>
                    <option value={2}>2x</option>
                  </select>
                  <button
                    type="button"
                    onClick={handleFullscreen}
                    aria-label="Fullscreen video"
                    title="Fullscreen video"
                    className="rounded border border-slate-700 bg-slate-800 hover:bg-slate-700 p-1 text-slate-200"
                  >
                    <Fullscreen className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
};
