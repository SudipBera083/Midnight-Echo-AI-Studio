import React, { useCallback, useEffect, useState } from 'react';
import {
  Disc3,
  Download,
  Film,
  Maximize2,
  Play,
  Search,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type { MediaLibraryItem } from '../types/studio';
import { formatMediaTime } from './AudioPlayer';
import type { MediaPreviewTarget } from './MediaPreviewModal';

function formatBytes(bytes: number): string {
  if (!bytes) return '0 B';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

interface MediaLibrarySectionProps {
  onExpandMedia: (target: MediaPreviewTarget) => void;
}

export const MediaLibrarySection: React.FC<MediaLibrarySectionProps> = ({ onExpandMedia }) => {
  const [items, setItems] = useState<MediaLibraryItem[]>([]);
  const [search, setSearch] = useState('');
  const [assetType, setAssetType] = useState('');
  const [versionFilter, setVersionFilter] = useState('');
  const [approvedOnly, setApprovedOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await studioApi.getMediaLibrary({
        search: search || undefined,
        asset_type: assetType || undefined,
        version: versionFilter || undefined,
        approved_only: approvedOnly,
      });
      setItems(Array.isArray(res?.items) ? res.items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Media Library');
    } finally {
      setLoading(false);
    }
  }, [approvedOnly, assetType, search, versionFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const toPreviewTarget = (item: MediaLibraryItem): MediaPreviewTarget => ({
    type: item.asset_type,
    src: item.stream_url,
    title: item.title,
    projectTitle: item.project_title,
    versionLabel: item.version_label,
    resolution: item.resolution,
    isApproved: item.is_approved,
    isActive: item.is_selected,
    fileAvailable: item.file_available,
    durationHint: item.duration_seconds,
    downloadUrl: item.download_url,
  });

  return (
    <section className="rounded-xl border border-slate-800/80 bg-[#111420] p-5 space-y-4">
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-white">Media Library</h2>
          <p className="text-xs text-slate-400">
            Browse, preview, expand, and download real generated audio & video masters.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="h-3.5 w-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              aria-label="Search media by project title"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search project..."
              className="rounded-lg bg-[#0b0d14] border border-slate-700 pl-8 pr-3 py-1.5 text-xs text-white"
            />
          </div>

          <select
            aria-label="Filter media type"
            value={assetType}
            onChange={(e) => setAssetType(e.target.value)}
            className="rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="">All Media</option>
            <option value="audio">Audio Only</option>
            <option value="video">Video Only</option>
          </select>

          <input
            aria-label="Filter by version"
            value={versionFilter}
            onChange={(e) => setVersionFilter(e.target.value)}
            placeholder="Version (e.g. v3)"
            className="w-28 rounded-lg bg-[#0b0d14] border border-slate-700 px-2.5 py-1.5 text-xs text-white"
          />

          <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 px-2">
            <input
              type="checkbox"
              checked={approvedOnly}
              onChange={(e) => setApprovedOnly(e.target.checked)}
              className="rounded border-slate-600"
            />
            Approved/Selected
          </label>
        </div>
      </div>

      {error && (
        <p role="alert" className="text-xs text-red-300">
          {error}
        </p>
      )}

      {loading ? (
        <p className="text-xs text-slate-400">Loading media assets...</p>
      ) : items.length === 0 ? (
        <div className="rounded-lg border border-slate-800 bg-[#0b0d14] p-6 text-center text-xs text-slate-400">
          No media assets match the current filters.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {items.map((item) => (
            <div
              key={item.asset_key}
              className="rounded-xl border border-slate-800 bg-[#0b0d14] p-4 flex flex-col justify-between gap-3"
            >
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-purple-300">
                    {item.asset_type === 'audio' ? (
                      <Disc3 className="h-3.5 w-3.5" />
                    ) : (
                      <Film className="h-3.5 w-3.5 text-blue-400" />
                    )}
                    {item.asset_type} · {item.version_label}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      item.is_selected || item.is_approved
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : 'bg-slate-800 text-slate-400'
                    }`}
                  >
                    {item.is_selected ? 'Selected' : item.is_approved ? 'Approved' : 'Draft'}
                  </span>
                </div>

                <p className="text-sm font-semibold text-white truncate">{item.title}</p>
                <p className="text-xs text-slate-400 truncate">
                  #{item.project_id} · {item.project_title}
                </p>

                <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-500 pt-1">
                  <span>{formatMediaTime(item.duration_seconds)}</span>
                  <span>{formatBytes(item.file_size_bytes)}</span>
                  {item.resolution && <span>{item.resolution}</span>}
                  <span>Validation: {item.validation_status}</span>
                  <span>{new Date(item.created_at).toLocaleDateString()}</span>
                </div>
              </div>

              <div className="flex items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={!item.file_available}
                  onClick={() => onExpandMedia(toPreviewTarget(item))}
                  className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-purple-600/20 hover:bg-purple-600/30 border border-purple-500/30 py-1.5 text-xs font-semibold text-purple-200 disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                  Preview
                </button>
                <button
                  type="button"
                  disabled={!item.file_available}
                  onClick={() => onExpandMedia(toPreviewTarget(item))}
                  aria-label={`Expand ${item.title}`}
                  title="Expand media preview"
                  className="rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-700 p-1.5 text-slate-200 disabled:opacity-40"
                >
                  <Maximize2 className="h-3.5 w-3.5" />
                </button>
                {item.file_available && (
                  <a
                    href={item.download_url}
                    download
                    aria-label={`Download ${item.title}`}
                    title="Download asset"
                    className="rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-700 p-1.5 text-slate-200"
                  >
                    <Download className="h-3.5 w-3.5" />
                  </a>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
};
