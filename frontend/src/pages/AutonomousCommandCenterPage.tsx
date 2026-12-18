import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  Copy,
  Disc3,
  FileAudio,
  Globe,
  Loader2,
  PauseCircle,
  PlayCircle,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Upload,
  Wifi,
  WifiOff,
  XCircle,
} from 'lucide-react';
import { studioApi } from '../api/client';
import type {
  DesktopAgentStatus,
  DesktopAutomationJob,
  DesktopJobApproveResponse,
  DesktopJobAudioInfo,
  ProductionProject,
} from '../types/studio';

const EXECUTION_STEPS = [
  'CHECKING_SESSION',
  'OPEN_CHATGPT',
  'SUBMIT_IDEA',
  'EXTRACT_RESPONSE',
  'OPEN_GEMINI',
  'SUBMIT_PROMPT',
  'WAIT_GENERATION',
  'DOWNLOAD_AUDIO',
  'UPLOAD_ASSET',
  'WAIT_USER_APPROVAL',
] as const;

const FEEDBACK_TARGET_AREAS = [
  'Lyrics',
  'Vocal performance',
  'Melody',
  'Arrangement',
  'Instrumentation',
  'Production quality',
  'Overall emotional impact',
] as const;

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return '0:00';
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

export const AutonomousCommandCenterPage: React.FC = () => {
  const [projects, setProjects] = useState<ProductionProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | 'new'>('new');
  const [jobs, setJobs] = useState<DesktopAutomationJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<number | null>(null);
  const [agentStatus, setAgentStatus] = useState<DesktopAgentStatus | null>(null);
  const [audioInfo, setAudioInfo] = useState<DesktopJobAudioInfo | null>(null);
  const [approvalResult, setApprovalResult] = useState<DesktopJobApproveResponse | null>(null);

  // Song Idea Submission form
  const [songTitle, setSongTitle] = useState('');
  const [songIdea, setSongIdea] = useState('');
  const [language, setLanguage] = useState('Hindi');
  const [genre, setGenre] = useState('Cinematic Devotional');
  const [emotionalIdentity, setEmotionalIdentity] = useState('Soulful, uplifting, reverent');
  const [creativeInstructions, setCreativeInstructions] = useState('');
  const [chatgptUrl, setChatgptUrl] = useState('');
  const [geminiUrl, setGeminiUrl] = useState('');

  // Feedback loop state
  const [feedbackText, setFeedbackText] = useState('');
  const [selectedTargets, setSelectedTargets] = useState<string[]>(['Melody', 'Production quality']);
  const [approvalNotes, setApprovalNotes] = useState('');
  const [fallbackFile, setFallbackFile] = useState<File | null>(null);

  // UI state
  const [loading, setLoading] = useState(true);
  const [submittingJob, setSubmittingJob] = useState(false);
  const [submittingAction, setSubmittingAction] = useState(false);
  const [copiedField, setCopiedField] = useState<'lyrics' | 'prompt' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const activeJob = useMemo(() => {
    if (!jobs.length) return null;
    if (selectedJobId !== null) {
      return jobs.find((j) => j.id === selectedJobId) ?? jobs[0];
    }
    return jobs[0];
  }, [jobs, selectedJobId]);

  const loadAgentStatus = useCallback(async () => {
    try {
      const status = await studioApi.getDesktopAgentStatus();
      setAgentStatus(status);
    } catch {
      // Non-fatal during polling
    }
  }, []);

  const loadProjectJobs = useCallback(async (projectId: number) => {
    const list = await studioApi.listProjectDesktopJobs(projectId);
    setJobs(list);
    if (list.length > 0) {
      setSelectedJobId((prev) => (prev && list.some((j) => j.id === prev) ? prev : list[0].id));
    } else {
      setSelectedJobId(null);
    }
  }, []);

  const loadInitial = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [projList] = await Promise.all([studioApi.listProjects(), loadAgentStatus()]);
      setProjects(projList);
      if (projList.length > 0) {
        setSelectedProjectId(projList[0].id);
        await loadProjectJobs(projList[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Command Center data');
    } finally {
      setLoading(false);
    }
  }, [loadAgentStatus, loadProjectJobs]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  useEffect(() => {
    if (typeof selectedProjectId === 'number') {
      void loadProjectJobs(selectedProjectId).catch((err) =>
        setError(err instanceof Error ? err.message : 'Failed to load desktop jobs')
      );
    } else {
      setJobs([]);
      setSelectedJobId(null);
    }
  }, [selectedProjectId, loadProjectJobs]);

  useEffect(() => {
    if (!activeJob?.id || !activeJob.downloaded_file_path) {
      setAudioInfo(null);
      return;
    }
    void studioApi
      .getDesktopJobAudioInfo(activeJob.id)
      .then(setAudioInfo)
      .catch(() => setAudioInfo(null));
  }, [activeJob?.id, activeJob?.downloaded_file_path, activeJob?.imported_asset_id]);

  // Poll agent status & active project jobs every 5s when an active job is running/queued
  useEffect(() => {
    const timer = window.setInterval(() => {
      void loadAgentStatus();
      if (typeof selectedProjectId === 'number') {
        void loadProjectJobs(selectedProjectId);
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [loadAgentStatus, loadProjectJobs, selectedProjectId]);

  const handleCreateFullSongJob = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submittingJob) return;
    if (!songTitle.trim() || !songIdea.trim()) {
      setError('Song title and song idea/concept are required.');
      return;
    }
    setSubmittingJob(true);
    setError(null);
    setNotice(null);
    setApprovalResult(null);

    try {
      let targetProjectId: number;
      if (selectedProjectId === 'new') {
        const created = await studioApi.createProject({
          title: songTitle.trim(),
          language: language.trim() || 'English',
          target_genre: genre.trim() || 'Ambient',
          creative_brief: `${emotionalIdentity.trim()}. ${songIdea.trim()}`.trim(),
        });
        setProjects((prev) => [created, ...prev]);
        targetProjectId = created.id;
        setSelectedProjectId(created.id);
      } else {
        targetProjectId = selectedProjectId;
      }

      const job = await studioApi.createDesktopJob(targetProjectId, {
        job_type: 'FULL_SONG_LOOP',
        input_payload: {
          song_title: songTitle.trim(),
          song_idea: songIdea.trim(),
          language: language.trim(),
          genre: genre.trim(),
          emotional_identity: emotionalIdentity.trim(),
          creative_instructions: creativeInstructions.trim(),
        },
        chatgpt_project_url: chatgptUrl.trim(),
        gemini_url: geminiUrl.trim(),
      });

      setJobs((prev) => [job, ...prev]);
      setSelectedJobId(job.id);
      setNotice(`Queued FULL_SONG_LOOP job #${job.id} for "${songTitle.trim()}".`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create FULL_SONG_LOOP job');
    } finally {
      setSubmittingJob(false);
    }
  };

  const handleCopy = async (field: 'lyrics' | 'prompt', text: string) => {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedField(field);
      window.setTimeout(() => setCopiedField(null), 1800);
    } catch {
      setError('Clipboard copy failed. Please select and copy manually.');
    }
  };

  const handleResumeFromLogin = async () => {
    if (!activeJob || submittingAction) return;
    setSubmittingAction(true);
    setError(null);
    try {
      const updated = await studioApi.resumeDesktopJobFromLogin(activeJob.id, activeJob.project);
      setJobs((prev) => prev.map((j) => (j.id === updated.id ? updated : j)));
      setNotice(`Resumed job #${updated.id} after operator login.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to resume job');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handlePauseForHuman = async () => {
    if (!activeJob || submittingAction) return;
    setSubmittingAction(true);
    setError(null);
    try {
      const updated = await studioApi.pauseDesktopJobForHuman(activeJob.id, {
        project_id: activeJob.project,
        status: 'WAITING_FOR_HUMAN_FEEDBACK',
        reason: 'Paused by operator from Command Center.',
      });
      setJobs((prev) => prev.map((j) => (j.id === updated.id ? updated : j)));
      setNotice(`Paused job #${updated.id} for human review.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to pause job');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleCancelJob = async () => {
    if (!activeJob || submittingAction) return;
    setSubmittingAction(true);
    setError(null);
    try {
      const res = await studioApi.submitDesktopJobFeedback(activeJob.id, {
        action: 'cancel',
        project_id: activeJob.project,
        feedback: 'Cancelled by operator in Command Center.',
      });
      setJobs((prev) => prev.map((j) => (j.id === res.job.id ? res.job : j)));
      setNotice(`Cancelled job #${res.job.id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel job');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleApproveTrack = async () => {
    if (!activeJob || submittingAction) return;
    if (!audioInfo?.exists || !audioInfo?.valid) {
      setError('Cannot approve track without an actual validated audio file.');
      return;
    }
    setSubmittingAction(true);
    setError(null);
    setNotice(null);
    try {
      const res = await studioApi.approveDesktopJobTrack(activeJob.id, {
        approval_notes: approvalNotes.trim(),
      });
      setApprovalResult(res);
      setJobs((prev) => prev.map((j) => (j.id === res.job.id ? res.job : j)));
      setNotice(
        `Track explicitly approved (MusicGeneration #${res.music_generation_id}). Ready for video production.`
      );
      const refreshedInfo = await studioApi.getDesktopJobAudioInfo(activeJob.id);
      setAudioInfo(refreshedInfo);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Explicit track approval failed');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleSubmitRevision = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeJob || submittingAction) return;
    if (!feedbackText.trim()) {
      setError('Please enter revision feedback before submitting.');
      return;
    }
    setSubmittingAction(true);
    setError(null);
    setNotice(null);
    try {
      const res = await studioApi.submitDesktopJobFeedback(activeJob.id, {
        action: 'revise',
        project_id: activeJob.project,
        feedback: feedbackText.trim(),
        target_areas: selectedTargets,
      });
      if (res.revision_job) {
        setJobs((prev) => [
          res.revision_job!,
          ...prev.map((j) => (j.id === res.job.id ? res.job : j)),
        ]);
        setSelectedJobId(res.revision_job.id);
        setFeedbackText('');
        setNotice(`Queued CHATGPT_REVISION job #${res.revision_job.id}. Prior revisions preserved.`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to submit revision feedback');
    } finally {
      setSubmittingAction(false);
    }
  };

  const handleManualFallbackUpload = async () => {
    if (!activeJob || !fallbackFile || submittingAction) return;
    setSubmittingAction(true);
    setError(null);
    try {
      const res = await studioApi.uploadDesktopJobFallbackAudio(
        activeJob.id,
        activeJob.project,
        fallbackFile
      );
      setJobs((prev) => prev.map((j) => (j.id === res.job.id ? res.job : j)));
      setFallbackFile(null);
      setNotice(
        `Manual fallback audio uploaded and imported for review (not yet approved).`
      );
      const refreshedInfo = await studioApi.getDesktopJobAudioInfo(activeJob.id);
      setAudioInfo(refreshedInfo);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Manual fallback audio upload failed');
    } finally {
      setSubmittingAction(false);
    }
  };

  const toggleTargetArea = (area: string) => {
    setSelectedTargets((prev) =>
      prev.includes(area) ? prev.filter((item) => item !== area) : [...prev, area]
    );
  };

  const activeStepIndex = useMemo(() => {
    if (!activeJob) return -1;
    return EXECUTION_STEPS.indexOf(activeJob.current_step as (typeof EXECUTION_STEPS)[number]);
  }, [activeJob]);

  const hasActiveRevisionQueued = useMemo(
    () =>
      jobs.some(
        (j) =>
          j.job_type === 'CHATGPT_REVISION' && (j.status === 'QUEUED' || j.status === 'RUNNING')
      ),
    [jobs]
  );

  const manualFallbackRequired = useMemo(() => {
    if (!activeJob) return false;
    if (activeJob.status === 'WAITING_FOR_LOGIN') return true;
    const step = (activeJob.current_step || '').toLowerCase();
    const err = (activeJob.error_message || '').toLowerCase();
    const logsText = (activeJob.action_log || [])
      .map((l) => `${l.step} ${l.message}`.toLowerCase())
      .join(' ');
    return (
      step.includes('fallback') ||
      err.includes('quota') ||
      err.includes('fallback') ||
      logsText.includes('manual fallback') ||
      logsText.includes('quota')
    );
  }, [activeJob]);

  const chatgptStatus = useMemo(() => {
    if (!activeJob) return 'Idle';
    if (activeJob.retrieved_lyrics || activeJob.retrieved_prompt) return 'Extracted & Persisted';
    if (activeJob.status === 'FAILED') return 'Failed';
    if (['OPEN_CHATGPT', 'SUBMIT_IDEA', 'EXTRACT_RESPONSE'].includes(activeJob.current_step)) {
      return `Running (${activeJob.current_step})`;
    }
    return activeJob.status;
  }, [activeJob]);

  const revisionNumber = useMemo(() => {
    if (!activeJob) return 0;
    const payload = activeJob.input_payload || {};
    if (typeof payload.revision_number === 'number') return payload.revision_number;
    return activeJob.job_type === 'CHATGPT_REVISION' ? 1 : 0;
  }, [activeJob]);

  const validatedAudioReady = Boolean(
    audioInfo?.exists && audioInfo?.valid && audioInfo?.validation_passed
  );

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20 text-slate-400">
        <Loader2 className="h-6 w-6 animate-spin mr-2 text-purple-400" />
        Loading Autonomous Creative Workflow Command Center...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header + Agent Status Bar */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2">
            <Sparkles className="h-6 w-6 text-purple-400" />
            Autonomous Creative Workflow Command Center
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            End-to-end ChatGPT lyrics &amp; prompt orchestration, Gemini music generation, audio review, and explicit human approval.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div
            className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold border ${
              agentStatus?.online
                ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
                : 'bg-rose-500/10 text-rose-300 border-rose-500/30'
            }`}
          >
            {agentStatus?.online ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
            Agent: {agentStatus?.online ? 'Online' : 'Offline'}
          </div>

          <div
            className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold border ${
              agentStatus?.browser_connected
                ? 'bg-blue-500/10 text-blue-300 border-blue-500/30'
                : 'bg-amber-500/10 text-amber-300 border-amber-500/30'
            }`}
          >
            <Globe className="h-3.5 w-3.5" />
            Browser: {agentStatus?.browser_connected ? 'Connected' : 'Disconnected'}
          </div>

          <button
            type="button"
            onClick={() => {
              void loadAgentStatus();
              if (typeof selectedProjectId === 'number') void loadProjectJobs(selectedProjectId);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/70 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {notice && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          <span>{notice}</span>
        </div>
      )}

      {/* Top Grid: 1. Song Idea Submission & 2. Automation Dashboard */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* 1. SONG IDEA SUBMISSION */}
        <section className="xl:col-span-5 rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Send className="h-4 w-4 text-purple-400" />
              1. Song Idea Submission
            </h2>
            <span className="text-[11px] font-medium text-slate-400">FULL_SONG_LOOP</span>
          </div>

          <form onSubmit={handleCreateFullSongJob} className="space-y-3">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-project-select">
                Target Project
              </label>
              <select
                id="cc-project-select"
                value={selectedProjectId}
                onChange={(e) =>
                  setSelectedProjectId(e.target.value === 'new' ? 'new' : Number(e.target.value))
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
              >
                <option value="new">+ Create New Project</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    #{p.id} — {p.title} ({p.language})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-song-title">
                Song Title
              </label>
              <input
                id="cc-song-title"
                type="text"
                value={songTitle}
                onChange={(e) => setSongTitle(e.target.value)}
                placeholder="e.g. Echoes of Dawn"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
                required
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-song-idea">
                Song Idea / Concept
              </label>
              <textarea
                id="cc-song-idea"
                rows={3}
                value={songIdea}
                onChange={(e) => setSongIdea(e.target.value)}
                placeholder="Describe the story, imagery, and central theme..."
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
                required
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-language">
                  Language
                </label>
                <input
                  id="cc-language"
                  type="text"
                  value={language}
                  onChange={(e) => setLanguage(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-genre">
                  Genre
                </label>
                <input
                  id="cc-genre"
                  type="text"
                  value={genre}
                  onChange={(e) => setGenre(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-emotional-identity">
                Emotional Identity
              </label>
              <input
                id="cc-emotional-identity"
                type="text"
                value={emotionalIdentity}
                onChange={(e) => setEmotionalIdentity(e.target.value)}
                placeholder="e.g. Serene, devotional, transcendent"
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-instructions">
                Optional Creative Instructions
              </label>
              <textarea
                id="cc-instructions"
                rows={2}
                value={creativeInstructions}
                onChange={(e) => setCreativeInstructions(e.target.value)}
                placeholder="Tempo, instruments, vocal texture, structure notes..."
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1" htmlFor="cc-chatgpt-url">
                  ChatGPT URL (optional)
                </label>
                <input
                  id="cc-chatgpt-url"
                  type="url"
                  value={chatgptUrl}
                  onChange={(e) => setChatgptUrl(e.target.value)}
                  placeholder="https://chatgpt.com/..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-400 mb-1" htmlFor="cc-gemini-url">
                  Gemini URL (optional)
                </label>
                <input
                  id="cc-gemini-url"
                  type="url"
                  value={geminiUrl}
                  onChange={(e) => setGeminiUrl(e.target.value)}
                  placeholder="https://gemini.google.com/..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={submittingJob}
              className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-purple-600 to-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:from-purple-500 hover:to-blue-500 disabled:opacity-50"
            >
              {submittingJob ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" /> Submitting Job...
                </>
              ) : (
                <>
                  <Send className="h-4 w-4" /> Launch Full Song Automation
                </>
              )}
            </button>
          </form>
        </section>

        {/* 2. AUTOMATION DASHBOARD */}
        <section className="xl:col-span-7 rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Bot className="h-4 w-4 text-blue-400" />
              2. Automation Dashboard
            </h2>

            {jobs.length > 0 && (
              <select
                aria-label="Select job revision"
                value={activeJob?.id ?? ''}
                onChange={(e) => setSelectedJobId(Number(e.target.value))}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200"
              >
                {jobs.map((j) => (
                  <option key={j.id} value={j.id}>
                    Job #{j.id} · {j.job_type} · {j.status}
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-[11px] text-slate-400">Current Job</p>
              <p className="text-sm font-semibold text-white mt-0.5">
                {activeJob ? `#${activeJob.id} (${activeJob.job_type})` : 'None'}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-[11px] text-slate-400">Status</p>
              <p className="text-sm font-semibold text-purple-300 mt-0.5">
                {activeJob ? activeJob.status : 'IDLE'}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-[11px] text-slate-400">Execution Stage</p>
              <p className="text-sm font-semibold text-blue-300 mt-0.5 truncate">
                {activeJob?.current_step || '—'}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-[11px] text-slate-400">Last Heartbeat</p>
              <p className="text-xs font-medium text-slate-200 mt-1 truncate">
                {activeJob?.heartbeat_at
                  ? new Date(activeJob.heartbeat_at).toLocaleTimeString()
                  : agentStatus?.last_heartbeat
                  ? new Date(agentStatus.last_heartbeat).toLocaleTimeString()
                  : 'No heartbeat yet'}
              </p>
            </div>
          </div>

          {/* 10-step Progress Track */}
          <div>
            <div className="flex items-center justify-between text-xs text-slate-400 mb-2">
              <span>Pipeline Progress</span>
              <span>
                {activeStepIndex >= 0
                  ? `Step ${activeStepIndex + 1} of ${EXECUTION_STEPS.length}`
                  : activeJob?.status === 'COMPLETED'
                  ? 'Completed'
                  : 'Waiting'}
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-1.5">
              {EXECUTION_STEPS.map((step, idx) => {
                const isDone =
                  activeJob?.status === 'COMPLETED' ||
                  (activeStepIndex >= 0 && idx < activeStepIndex);
                const isCurrent =
                  activeJob?.status !== 'COMPLETED' && idx === activeStepIndex;
                return (
                  <div
                    key={step}
                    className={`rounded-lg px-2 py-1.5 text-[10px] font-medium border truncate ${
                      isCurrent
                        ? 'border-purple-500 bg-purple-500/20 text-purple-200'
                        : isDone
                        ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                        : 'border-slate-800 bg-slate-900/50 text-slate-500'
                    }`}
                    title={step}
                  >
                    {idx + 1}. {step}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Human Intervention / Error Banners */}
          {activeJob?.status === 'WAITING_FOR_LOGIN' && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="text-xs text-amber-200">
                <p className="font-semibold">Human Intervention Required: Browser Login</p>
                <p className="text-amber-300/80">
                  Sign in to ChatGPT/Gemini in the dedicated Chrome window, then click Resume.
                </p>
              </div>
              <button
                type="button"
                disabled={submittingAction}
                onClick={() => void handleResumeFromLogin()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400"
              >
                <PlayCircle className="h-3.5 w-3.5" /> Resume After Login
              </button>
            </div>
          )}

          {activeJob?.status === 'WAITING_FOR_HUMAN_FEEDBACK' && (
            <div className="rounded-xl border border-purple-500/40 bg-purple-500/10 p-3 text-xs text-purple-200 flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-purple-400 shrink-0" />
              <span>
                Human Intervention Required: Review the generated track below and explicitly Approve or Request Revision.
              </span>
            </div>
          )}

          {activeJob?.error_message && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
              <p className="font-semibold">Current Error</p>
              <p className="mt-0.5 font-mono">{activeJob.error_message}</p>
            </div>
          )}

          {/* Controls */}
          {activeJob && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {activeJob.status === 'RUNNING' && (
                <button
                  type="button"
                  disabled={submittingAction}
                  onClick={() => void handlePauseForHuman()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20"
                >
                  <PauseCircle className="h-3.5 w-3.5" /> Pause for Review
                </button>
              )}
              {(activeJob.status === 'QUEUED' ||
                activeJob.status === 'RUNNING' ||
                activeJob.status === 'WAITING_FOR_LOGIN' ||
                activeJob.status === 'WAITING_FOR_HUMAN_FEEDBACK') && (
                <button
                  type="button"
                  disabled={submittingAction}
                  onClick={() => void handleCancelJob()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
                >
                  <XCircle className="h-3.5 w-3.5" /> Cancel Job
                </button>
              )}
            </div>
          )}
        </section>
      </div>

      {/* Middle Grid: 3. ChatGPT Output Panel & 4. Gemini Generation Panel */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* 3. CHATGPT OUTPUT PANEL */}
        <section className="rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">3. ChatGPT Output Panel</h2>
            <div className="flex items-center gap-2 text-xs">
              <span className="rounded-full bg-slate-800 px-2.5 py-0.5 text-slate-300">
                Revision #{revisionNumber}
              </span>
              <span className="rounded-full bg-purple-500/15 px-2.5 py-0.5 text-purple-300 border border-purple-500/30">
                {chatgptStatus}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-300">Generated Lyrics</span>
              <button
                type="button"
                disabled={!activeJob?.retrieved_lyrics}
                onClick={() => void handleCopy('lyrics', activeJob?.retrieved_lyrics || '')}
                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                {copiedField === 'lyrics' ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                {copiedField === 'lyrics' ? 'Copied' : 'Copy Lyrics'}
              </button>
            </div>
            <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-200 font-sans">
              {activeJob?.retrieved_lyrics || 'No lyrics extracted yet.'}
            </pre>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-300">Extracted Gemini Prompt</span>
              <button
                type="button"
                disabled={!activeJob?.retrieved_prompt}
                onClick={() => void handleCopy('prompt', activeJob?.retrieved_prompt || '')}
                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                {copiedField === 'prompt' ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                {copiedField === 'prompt' ? 'Copied' : 'Copy Prompt'}
              </button>
            </div>
            <pre className="max-h-36 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-300 font-mono">
              {activeJob?.retrieved_prompt || 'No Gemini prompt extracted yet.'}
            </pre>
          </div>
        </section>

        {/* 4. GEMINI GENERATION PANEL */}
        <section className="rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <Disc3 className="h-4 w-4 text-blue-400" />
              4. Gemini Generation Panel
            </h2>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium border ${
                validatedAudioReady
                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                  : 'bg-slate-800 text-slate-300 border-slate-700'
              }`}
            >
              {validatedAudioReady ? 'Validated Audio Ready' : 'Awaiting Validated Audio'}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-slate-400">Prompt Submission</p>
              <p className="font-semibold text-slate-100 mt-0.5">
                {activeJob?.retrieved_prompt ? 'Prompt Ready' : 'Pending ChatGPT'}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <p className="text-slate-400">Download Status</p>
              <p className="font-semibold text-slate-100 mt-0.5">
                {validatedAudioReady
                  ? 'Downloaded & Validated'
                  : activeJob?.downloaded_file_path
                  ? 'File Unvalidated'
                  : 'Not Downloaded'}
              </p>
            </div>
          </div>

          {manualFallbackRequired && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 space-y-2 text-xs text-amber-200">
              <p className="font-semibold">Manual Fallback Required</p>
              <p>
                Copy the Gemini prompt from the left panel, generate the track manually in Gemini, and upload the downloaded audio file here.
              </p>
              {activeJob && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <input
                    type="file"
                    accept=".wav,.mp3,.flac,.ogg,.m4a,.aac"
                    onChange={(e) => setFallbackFile(e.target.files?.[0] || null)}
                    className="text-xs text-slate-300"
                  />
                  <button
                    type="button"
                    disabled={!fallbackFile || submittingAction}
                    onClick={() => void handleManualFallbackUpload()}
                    className="inline-flex items-center gap-1 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                  >
                    <Upload className="h-3.5 w-3.5" /> Upload Fallback Audio
                  </button>
                </div>
              )}
            </div>
          )}

          <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs space-y-1">
            <p className="font-medium text-slate-300">Downloaded File Details</p>
            {audioInfo?.exists ? (
              <div className="grid grid-cols-2 gap-1 text-slate-400">
                <span>File: {audioInfo.filename}</span>
                <span>Size: {formatBytes(audioInfo.size_bytes)}</span>
                <span>Format: {audioInfo.mime_type}</span>
                <span>Duration: {formatDuration(audioInfo.duration_seconds)}</span>
              </div>
            ) : (
              <p className="text-slate-500">
                {audioInfo?.error || 'No validated audio file downloaded yet.'}
              </p>
            )}
          </div>
        </section>
      </div>

      {/* Bottom Grid: 5. Audio Review Panel & 6. Feedback Loop */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* 5. AUDIO REVIEW PANEL & 7. HUMAN APPROVAL */}
        <section className="rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <FileAudio className="h-4 w-4 text-emerald-400" />
              5. Audio Review &amp; Explicit Approval
            </h2>
            {audioInfo?.is_approved && (
              <span className="rounded-full bg-emerald-500/20 border border-emerald-500/40 px-2.5 py-0.5 text-xs font-semibold text-emerald-300">
                Explicitly Approved
              </span>
            )}
          </div>

          {activeJob && audioInfo?.exists && audioInfo.valid ? (
            <>
              <audio
                controls
                className="w-full"
                src={studioApi.getDesktopJobAudioPreviewUrl(activeJob.id)}
              />
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div className="rounded-lg bg-slate-900/80 p-2.5 border border-slate-800">
                  <p className="text-slate-400">Duration</p>
                  <p className="font-semibold text-white">{formatDuration(audioInfo.duration_seconds)}</p>
                </div>
                <div className="rounded-lg bg-slate-900/80 p-2.5 border border-slate-800">
                  <p className="text-slate-400">Size</p>
                  <p className="font-semibold text-white">{formatBytes(audioInfo.size_bytes)}</p>
                </div>
                <div className="rounded-lg bg-slate-900/80 p-2.5 border border-slate-800">
                  <p className="text-slate-400">Sample Rate</p>
                  <p className="font-semibold text-white">
                    {audioInfo.sample_rate ? `${audioInfo.sample_rate} Hz` : 'N/A'}
                  </p>
                </div>
                <div className="rounded-lg bg-slate-900/80 p-2.5 border border-slate-800">
                  <p className="text-slate-400">Validation</p>
                  <p
                    className={`font-semibold ${
                      audioInfo.validation_passed ? 'text-emerald-400' : 'text-rose-400'
                    }`}
                  >
                    {audioInfo.validation_passed ? 'PASSED' : 'FAILED'}
                  </p>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-approval-notes">
                  Approval Notes (optional)
                </label>
                <input
                  id="cc-approval-notes"
                  type="text"
                  value={approvalNotes}
                  onChange={(e) => setApprovalNotes(e.target.value)}
                  placeholder="Optional operator sign-off note..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100"
                />
              </div>

              <button
                type="button"
                disabled={submittingAction || !validatedAudioReady || Boolean(audioInfo.is_approved)}
                onClick={() => void handleApproveTrack()}
                className="w-full inline-flex items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                <CheckCircle2 className="h-4 w-4" />
                {audioInfo.is_approved ? 'Track Approved & Registered' : 'Approve Track'}
              </button>
            </>
          ) : (
            <p className="text-xs text-slate-400 py-6 text-center border border-dashed border-slate-800 rounded-xl">
              No validated audio track is available for playback yet.
            </p>
          )}

          {approvalResult && (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-200 space-y-1">
              <p className="font-semibold">
                Registered MusicGeneration #{approvalResult.music_generation_id}
                {approvalResult.lyrics_version_id
                  ? ` & LyricsVersion #${approvalResult.lyrics_version_id}`
                  : ''}
              </p>
              <p>
                Existing project records preserved. Ready for downstream video production (not auto-started).
              </p>
              <Link
                to="/video"
                className="inline-block text-emerald-300 underline hover:text-emerald-200 mt-1"
              >
                Open Video Production Studio →
              </Link>
            </div>
          )}
        </section>

        {/* 6. FEEDBACK LOOP */}
        <section className="rounded-2xl border border-slate-800 bg-[#111420] p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">6. Revision Feedback Loop</h2>
            <span className="text-[11px] text-slate-400">Creates CHATGPT_REVISION</span>
          </div>

          <form onSubmit={handleSubmitRevision} className="space-y-3">
            <div>
              <p className="text-xs font-medium text-slate-300 mb-2">Target Areas</p>
              <div className="flex flex-wrap gap-2">
                {FEEDBACK_TARGET_AREAS.map((area) => {
                  const active = selectedTargets.includes(area);
                  return (
                    <button
                      key={area}
                      type="button"
                      onClick={() => toggleTargetArea(area)}
                      className={`rounded-full px-3 py-1 text-xs font-medium border transition-colors ${
                        active
                          ? 'border-purple-500 bg-purple-500/20 text-purple-200'
                          : 'border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      {area}
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1" htmlFor="cc-revision-feedback">
                Revision Instructions
              </label>
              <textarea
                id="cc-revision-feedback"
                rows={4}
                value={feedbackText}
                onChange={(e) => setFeedbackText(e.target.value)}
                placeholder="Describe what to refine in lyrics, vocals, melody, arrangement, instrumentation, or mix..."
                className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100"
              />
            </div>

            <button
              type="submit"
              disabled={
                submittingAction ||
                hasActiveRevisionQueued ||
                !activeJob ||
                activeJob.status !== 'WAITING_FOR_HUMAN_FEEDBACK'
              }
              className="w-full inline-flex items-center justify-center gap-2 rounded-xl border border-purple-500/40 bg-purple-600/20 px-4 py-2.5 text-sm font-semibold text-purple-200 hover:bg-purple-600/30 disabled:opacity-50"
            >
              <RefreshCw className="h-4 w-4" />
              {hasActiveRevisionQueued ? 'Revision Already Queued' : 'Request Revision'}
            </button>
          </form>
        </section>
      </div>
    </div>
  );
};
