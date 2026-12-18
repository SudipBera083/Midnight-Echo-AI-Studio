import React, { useEffect, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import { studioApi } from '../api/client';
import { formatMediaTime } from './AudioPlayer';

export interface AudioWaveformProps {
  generationId: number;
  src: string;
  title: string;
  durationHint?: number;
  fileAvailable?: boolean;
  onPlayStart?: () => void;
  externalPauseToken?: number;
}

export const AudioWaveform: React.FC<AudioWaveformProps> = ({
  generationId,
  src,
  title,
  durationHint = 0,
  fileAvailable = true,
  onPlayStart,
  externalPauseToken = 0,
}) => {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [peaks, setPeaks] = useState<number[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(durationHint);

  useEffect(() => {
    if (!fileAvailable) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    studioApi
      .getAudioWaveform(generationId)
      .then((res) => {
        if (cancelled) return;
        setPeaks(Array.isArray(res.peaks) ? res.peaks : []);
        if (res.duration_seconds > 0) setDuration(res.duration_seconds);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Failed to load audio waveform');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [fileAvailable, generationId]);

  useEffect(() => {
    if (externalPauseToken > 0 && audioRef.current && !audioRef.current.paused) {
      audioRef.current.pause();
      setPlaying(false);
    }
  }, [externalPauseToken]);

  const togglePlay = async () => {
    const el = audioRef.current;
    if (!el || !fileAvailable) return;
    if (el.paused) {
      onPlayStart?.();
      try {
        await el.play();
        setPlaying(true);
      } catch {
        setError('Playback failed or requires an authenticated session.');
        setPlaying(false);
      }
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  const handleWaveformClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!duration || !audioRef.current) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / (rect.width || 1)));
    const nextTime = ratio * duration;
    audioRef.current.currentTime = nextTime;
    setCurrentTime(nextTime);
  };

  const progressRatio = duration > 0 ? Math.min(1, currentTime / duration) : 0;

  return (
    <div className="rounded-xl border border-slate-800 bg-[#0b0d14] p-3.5 space-y-2.5">
      <audio
        ref={audioRef}
        src={fileAvailable ? src : undefined}
        preload="metadata"
        onLoadedMetadata={() => {
          const d = audioRef.current?.duration;
          if (d && Number.isFinite(d)) setDuration(d);
        }}
        onTimeUpdate={() => setCurrentTime(audioRef.current?.currentTime ?? 0)}
        onEnded={() => setPlaying(false)}
      />

      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <button
            type="button"
            disabled={!fileAvailable}
            onClick={() => void togglePlay()}
            aria-label={playing ? `Pause waveform ${title}` : `Play waveform ${title}`}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-purple-600 hover:bg-purple-500 text-white disabled:opacity-40"
          >
            {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5 ml-0.5" />}
          </button>
          <div className="min-w-0">
            <p className="text-xs font-semibold text-white truncate">{title} · Waveform</p>
            <p className="text-[11px] text-slate-400">
              {formatMediaTime(currentTime)} / {formatMediaTime(duration)}
            </p>
          </div>
        </div>
        <span className="text-[10px] text-slate-500">Click waveform to seek</span>
      </div>

      {!fileAvailable ? (
        <p className="text-xs text-amber-300">Audio file unavailable for waveform rendering.</p>
      ) : loading ? (
        <div className="h-14 rounded-lg bg-slate-900/80 flex items-center justify-center text-xs text-slate-400">
          Computing waveform peaks...
        </div>
      ) : error ? (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      ) : (
        <div
          role="slider"
          aria-label={`Audio waveform seek for ${title}`}
          aria-valuemin={0}
          aria-valuemax={Math.round(duration)}
          aria-valuenow={Math.round(currentTime)}
          tabIndex={0}
          onClick={handleWaveformClick}
          className="relative h-14 flex items-center gap-[2px] cursor-pointer rounded-lg bg-slate-950/80 px-2 py-1 overflow-hidden"
        >
          {peaks.map((pk, idx) => {
            const barRatio = idx / Math.max(1, peaks.length - 1);
            const active = barRatio <= progressRatio;
            return (
              <div
                key={idx}
                className={`flex-1 rounded-full transition-colors ${
                  active ? 'bg-purple-400' : 'bg-slate-700'
                }`}
                style={{ height: `${Math.round(pk * 100)}%` }}
              />
            );
          })}
          <div
            className="absolute top-0 bottom-0 w-0.5 bg-amber-300 pointer-events-none"
            style={{ left: `${progressRatio * 100}%` }}
          />
        </div>
      )}
    </div>
  );
};
