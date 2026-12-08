import React, { useCallback, useEffect, useState } from 'react';
import { Check, RefreshCw, Save, ShieldCheck, Sparkles } from 'lucide-react';
import { studioApi } from '../api/client';
import type { ProductionProject, SEOData } from '../types/studio';

export const SEOStudioPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | ''>('');
  const [seoList, setSeoList] = useState<SEOData[]>([]);
  const [activeSeo, setActiveSeo] = useState<SEOData | null>(null);

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [tagsText, setTagsText] = useState('');
  const [hashtagsText, setHashtagsText] = useState('');
  const [pinnedComment, setPinnedComment] = useState('');
  const [communityPost, setCommunityPost] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const syncForm = (seo: SEOData | null) => {
    setActiveSeo(seo);
    if (!seo) {
      setTitle('');
      setDescription('');
      setTagsText('');
      setHashtagsText('');
      setPinnedComment('');
      setCommunityPost('');
      return;
    }
    setTitle(seo.youtube_title);
    setDescription(seo.description);
    setTagsText((seo.tags ?? []).join(', '));
    setHashtagsText((seo.hashtags ?? []).join(' '));
    setPinnedComment(seo.pinned_comment);
    setCommunityPost(seo.community_post);
  };

  const loadData = useCallback(async (projId?: number) => {
    setError('');
    try {
      const projs = await studioApi.listProjects();
      setProjects(projs);
      const activeId = projId ?? (projs.length > 0 ? projs[0].id : undefined);
      if (!projId && activeId && selectedProjectId === '') {
        setSelectedProjectId(activeId);
      }
      if (!activeId) return;
      const list = await studioApi.getSEOList(activeId);
      setSeoList(list);
      syncForm(list[0] ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load SEO metadata');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadData(selectedProjectId ? Number(selectedProjectId) : undefined);
  }, [loadData, selectedProjectId]);

  const handleGenerate = async () => {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    try {
      const res = await studioApi.generateSEO(Number(selectedProjectId));
      if (!res.success && res.error_message) setError(res.error_message);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'SEO generation failed');
    } finally {
      setBusy(false);
    }
  };

  const handleSave = async () => {
    if (!activeSeo) return;
    setBusy(true);
    setError('');
    try {
      const updated = await studioApi.updateSEO(activeSeo.id, {
        youtube_title: title,
        description,
        tags: tagsText.split(',').map((t) => t.trim()).filter(Boolean),
        hashtags: hashtagsText.split(/\s+/).map((h) => h.trim()).filter(Boolean),
        pinned_comment: pinnedComment,
        community_post: communityPost,
      });
      syncForm(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save SEO');
    } finally {
      setBusy(false);
    }
  };

  const handleValidate = async () => {
    if (!activeSeo) return;
    setBusy(true);
    try {
      await studioApi.validateSEO(activeSeo.id);
      await loadData(Number(selectedProjectId));
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!activeSeo) return;
    setBusy(true);
    setError('');
    try {
      await studioApi.approveSEO(activeSeo.id);
      await loadData(Number(selectedProjectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'SEO approval failed');
    } finally {
      setBusy(false);
    }
  };

  const valErrors = ((activeSeo?.validation_report?.errors as string[]) ?? []);
  const valWarnings = ((activeSeo?.validation_report?.warnings as string[]) ?? []);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">SEO Studio</h1>
          <p className="text-sm text-slate-400">
            Gemini-powered YouTube title, description, tags, hashtags, and compliance validation
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <select
            value={selectedProjectId}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : '')}
            className="rounded-lg bg-[#131726] border border-slate-700 px-3 py-2 text-xs text-white"
          >
            <option value="">Select project...</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
          <button
            disabled={!selectedProjectId || busy}
            onClick={() => void handleGenerate()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-white"
          >
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            Generate SEO
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-700/60 px-4 py-3 text-sm text-rose-200">
          {error}
        </div>
      )}

      {activeSeo ? (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-white">SEO Metadata #{activeSeo.id}</span>
              {activeSeo.validation_passed && (
                <span className="rounded-full bg-blue-500/15 px-2.5 py-0.5 text-[10px] text-blue-300">
                  Validated
                </span>
              )}
              {activeSeo.is_approved && (
                <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[10px] text-emerald-300">
                  Approved
                </span>
              )}
            </div>
            <div className="flex gap-2">
              <button
                disabled={busy}
                onClick={() => void handleSave()}
                className="inline-flex items-center gap-1 rounded-lg bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs text-slate-200"
              >
                <Save className="h-3.5 w-3.5" /> Save
              </button>
              <button
                disabled={busy}
                onClick={() => void handleValidate()}
                className="inline-flex items-center gap-1 rounded-lg bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 px-3 py-1.5 text-xs text-blue-300"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> Validate
              </button>
              <button
                disabled={busy || activeSeo.is_approved}
                onClick={() => void handleApprove()}
                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/30 disabled:opacity-40 px-3 py-1.5 text-xs text-emerald-300"
              >
                <Check className="h-3.5 w-3.5" /> Approve SEO
              </button>
            </div>
          </div>

          {valErrors.length > 0 && (
            <div className="rounded-lg bg-rose-950/40 border border-rose-800/50 p-3 text-xs text-rose-300">
              {valErrors.join('; ')}
            </div>
          )}
          {valWarnings.length > 0 && (
            <div className="rounded-lg bg-amber-950/40 border border-amber-800/50 p-3 text-xs text-amber-300">
              {valWarnings.join('; ')}
            </div>
          )}

          <div className="space-y-3 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Primary Title ({title.length}/100)</label>
              <input
                type="text"
                maxLength={100}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
              />
            </div>

            {activeSeo.alternative_titles.length > 0 && (
              <div className="text-slate-400">
                <span className="font-medium">Alternative Titles:</span>{' '}
                {activeSeo.alternative_titles.join(' · ')}
              </div>
            )}

            <div>
              <label className="block text-slate-400 mb-1">Description</label>
              <textarea
                rows={6}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 p-3 text-white"
              />
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="block text-slate-400 mb-1">Tags (comma-separated)</label>
                <input
                  type="text"
                  value={tagsText}
                  onChange={(e) => setTagsText(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Hashtags</label>
                <input
                  type="text"
                  value={hashtagsText}
                  onChange={(e) => setHashtagsText(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-white"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="block text-slate-400 mb-1">Pinned Comment</label>
                <textarea
                  rows={2}
                  value={pinnedComment}
                  onChange={(e) => setPinnedComment(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 p-2 text-white"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Community Post</label>
                <textarea
                  rows={2}
                  value={communityPost}
                  onChange={(e) => setCommunityPost(e.target.value)}
                  className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 p-2 text-white"
                />
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="rounded-xl bg-[#131726] border border-slate-800 p-8 text-center text-sm text-slate-400">
          {seoList.length === 0 ? 'No SEO metadata generated yet. Click "Generate SEO".' : 'Select SEO.'}
        </div>
      )}
    </div>
  );
};
