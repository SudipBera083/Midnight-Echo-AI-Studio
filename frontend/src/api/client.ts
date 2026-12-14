import type {
  AgentExecution,
  AgentInfo,
  AnalyticsInsight,
  AnalyticsOverviewResponse,
  AnalyticsSyncJob,
  AnalyticsVideoRow,
  AudioComparisonEntry,
  AudioValidation,
  AsyncExecutionStatusResponse,
  CommandCenterActivityItem,
  MotionRenderOutput,
  CommandCenterApprovals,
  CommandCenterAssets,
  CommandCenterProjectItem,
  CommandCenterSummary,
  DesktopAgentStatus,
  DesktopAutomationJob,
  DesktopJobApproveResponse,
  DesktopJobAudioInfo,
  DesktopJobFeedbackResponse,
  DesktopJobType,
  GeminiImportedAssetRecord,
  GeminiPromptRecord,
  GeminiWorkspaceState,
  LyricsValidation,
  LyricsVersion,
  MonitoringExecutionItem,
  MonitoringIncident,
  MonitoringReliability,
  MonitoringSummary,
  MusicGeneration,
  OverviewResponse,
  ProductionProject,
  ProviderConfiguration,
  ProviderHealthEntry,
  ProviderHealthHistoryRecord,
  ProvidersHealthSummary,
  PublishingJob,
  PublishingPreview,
  ResearchReport,
  SEOData,
  SceneVisualShotItem,
  SongIdea,
  StoryboardTimelineSummary,
  SystemHealth,
  Thumbnail,
  VideoGeneration,
  VideoStoryboard,
  VideoValidation,
  YouTubeConnectionStatus,
} from '../types/studio';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api/v1').replace(/\/$/, '');

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData;
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) {
      throw new Error(
        body.detail || 'Authentication required (HTTP 401). Please sign in as an authorized operator.'
      );
    }
    if (response.status === 403) {
      throw new Error(
        body.detail || 'Permission denied (HTTP 403). Staff/operator privileges are required.'
      );
    }
    throw new Error(body.detail || `Request failed with status ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const studioApi = {
  getOverview: () => request<OverviewResponse>('/overview/'),
  getAgents: () => request<{ agents: AgentInfo[] }>('/agents/'),
  getHealth: () => request<SystemHealth>('/health/'),
  createProject: (payload: {
    title: string;
    language: string;
    target_genre: string;
    creative_brief: string;
  }) =>
    request<ProductionProject>('/projects/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  projectAction: (
    id: number,
    action: 'pause' | 'resume' | 'retry' | 'cancel' | 'approve' | 'advance'
  ) =>
    request<ProductionProject>(`/projects/${id}/${action}/`, {
      method: 'POST',
    }),
  getExecutions: () =>
    request<{ results: AgentExecution[] }>('/agent-executions/').then((r) => r.results),
  getProviders: () =>
    request<{ results: ProviderConfiguration[] }>('/provider-configs/').then((r) => r.results),
  getStageItems: (endpoint: string) =>
    request<{ results: Record<string, unknown>[] }>(`/${endpoint}/`).then((r) => r.results),
  listProjects: () =>
    request<{ results: ProductionProject[] }>('/projects/').then((r) => r.results),
  startResearch: (projectId: number, keywords?: string[]) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/start-research/`,
      {
        method: 'POST',
        body: JSON.stringify(keywords?.length ? { keywords } : {}),
      }
    ),
  getResearchReports: (projectId?: number) =>
    request<{ results: ResearchReport[] }>(
      `/research-reports/${projectId ? `?project=${projectId}` : ''}`
    ).then((r) => r.results),
  generateIdeas: (projectId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-ideas/`,
      { method: 'POST', body: JSON.stringify({}) }
    ),
  rankIdeas: (projectId: number) =>
    request<SongIdea[]>(`/projects/${projectId}/rank-ideas/`, { method: 'POST' }),
  getSongIdeas: (projectId?: number) =>
    request<{ results: SongIdea[] }>(
      `/song-ideas/${projectId ? `?project=${projectId}` : ''}`
    ).then((r) => r.results),
  selectIdea: (ideaId: number) =>
    request<SongIdea>(`/song-ideas/${ideaId}/select/`, { method: 'POST' }),
  generateLyrics: (projectId: number, withCritic = true, feedback = '') =>
    request<Record<string, unknown>>(`/projects/${projectId}/generate-lyrics/`, {
      method: 'POST',
      body: JSON.stringify({ with_critic: withCritic, feedback }),
    }),
  getLyricsVersions: (projectId?: number) =>
    request<{ results: LyricsVersion[] }>(
      `/lyrics-versions/${projectId ? `?project=${projectId}` : ''}`
    ).then((r) => r.results),
  updateLyricsContent: (lyricsId: number, content: string) =>
    request<LyricsVersion>(`/lyrics-versions/${lyricsId}/`, {
      method: 'PATCH',
      body: JSON.stringify({ content }),
    }),
  validateLyrics: (lyricsId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/lyrics-versions/${lyricsId}/validate/`,
      { method: 'POST' }
    ),
  getLyricsValidations: (lyricsId?: number) =>
    request<{ results: LyricsValidation[] }>(
      `/lyrics-validations/${lyricsId ? `?lyrics_version=${lyricsId}` : ''}`
    ).then((r) => r.results),
  approveLyrics: (lyricsId: number, force = false) =>
    request<LyricsVersion>(`/lyrics-versions/${lyricsId}/approve/`, {
      method: 'POST',
      body: JSON.stringify({ force }),
    }),
  getMusicDirection: (projectId: number, preferences?: Record<string, unknown>) =>
    request<{ lyrics_version_id: number; music_direction: Record<string, unknown> }>(
      `/projects/${projectId}/music-direction/`,
      preferences
        ? { method: 'POST', body: JSON.stringify(preferences) }
        : { method: 'GET' }
    ),
  generateMusic: (projectId: number, payload: Record<string, unknown>) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-music/`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  getMusicGenerations: (projectId: number) =>
    request<MusicGeneration[]>(`/projects/${projectId}/music-generations/`),
  getAudioComparison: (projectId: number) =>
    request<{ project_id: number; versions: AudioComparisonEntry[] }>(
      `/projects/${projectId}/audio-comparison/`
    ),
  regenerateMusic: (generationId: number, payload?: Record<string, unknown>) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/music-generations/${generationId}/regenerate/`,
      { method: 'POST', body: JSON.stringify(payload ?? {}) }
    ),
  validateAudio: (generationId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/music-generations/${generationId}/validate/`,
      { method: 'POST' }
    ),
  getAudioValidations: (generationId: number) =>
    request<AudioValidation[]>(`/music-generations/${generationId}/validation/`),
  approveMusic: (generationId: number, reason = '') =>
    request<MusicGeneration>(`/music-generations/${generationId}/approve/`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  rejectMusic: (generationId: number, reason = '') =>
    request<MusicGeneration>(`/music-generations/${generationId}/reject/`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  selectMusic: (generationId: number) =>
    request<MusicGeneration>(`/music-generations/${generationId}/select/`, {
      method: 'POST',
    }),
  getAudioStreamUrl: (generationId: number) =>
    `${API_BASE}/music-generations/${generationId}/audio/`,
  generateStoryboard: (projectId: number, payload?: Record<string, unknown>) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-storyboard/`,
      { method: 'POST', body: JSON.stringify(payload ?? {}) }
    ),
  getStoryboards: (projectId: number) =>
    request<{ results: VideoStoryboard[] }>(`/video-storyboards/?project=${projectId}`).then(
      (r) => r.results
    ),
  generateScenes: (projectId: number, payload?: Record<string, unknown>) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-scenes/`,
      { method: 'POST', body: JSON.stringify(payload ?? {}) }
    ),
  regenerateScene: (sceneId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/video-scenes/${sceneId}/regenerate/`,
      { method: 'POST', body: JSON.stringify({}) }
    ),
  assembleVideo: (projectId: number, aspectRatio = '16:9') =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/assemble-video/`,
      { method: 'POST', body: JSON.stringify({ aspect_ratio: aspectRatio }) }
    ),
  getVideoGenerations: (projectId: number) =>
    request<{ results: VideoGeneration[] }>(`/video-generations/?project=${projectId}`).then(
      (r) => r.results
    ),
  validateVideo: (videoGenId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/video-generations/${videoGenId}/validate/`,
      { method: 'POST' }
    ),
  getVideoValidations: (videoGenId: number) =>
    request<VideoValidation[]>(`/video-generations/${videoGenId}/validation/`),
  approveVideo: (videoGenId: number, reason = '') =>
    request<VideoGeneration>(`/video-generations/${videoGenId}/approve/`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  rejectVideo: (videoGenId: number, reason = '') =>
    request<VideoGeneration>(`/video-generations/${videoGenId}/reject/`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  getVideoStreamUrl: (videoGenId: number) =>
    `${API_BASE}/video-generations/${videoGenId}/stream/`,
  generateThumbnails: (projectId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-thumbnails/`,
      { method: 'POST', body: JSON.stringify({}) }
    ),
  getThumbnails: (projectId: number) =>
    request<Thumbnail[]>(`/projects/${projectId}/thumbnails/`),
  validateThumbnail: (thumbId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/thumbnails/${thumbId}/validate/`,
      { method: 'POST' }
    ),
  selectThumbnail: (thumbId: number) =>
    request<Thumbnail>(`/thumbnails/${thumbId}/select/`, { method: 'POST' }),
  getThumbnailImageUrl: (thumbId: number) => `${API_BASE}/thumbnails/${thumbId}/image/`,
  generateSEO: (projectId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/generate-seo/`,
      { method: 'POST', body: JSON.stringify({}) }
    ),
  getSEOList: (projectId: number) => request<SEOData[]>(`/projects/${projectId}/seo/`),
  updateSEO: (seoId: number, payload: Partial<SEOData>) =>
    request<SEOData>(`/seo-data/${seoId}/`, { method: 'PATCH', body: JSON.stringify(payload) }),
  validateSEO: (seoId: number) =>
    request<Record<string, unknown>>(`/seo-data/${seoId}/validate/`, { method: 'POST' }),
  approveSEO: (seoId: number) =>
    request<SEOData>(`/seo-data/${seoId}/approve/`, { method: 'POST' }),
  getPublishingPreview: (projectId: number) =>
    request<PublishingPreview>(`/projects/${projectId}/publishing-preview/`),
  approvePublishing: (
    projectId: number,
    payload: { visibility: string; scheduled_for?: string | null; publication_timezone?: string }
  ) =>
    request<PublishingJob>(`/projects/${projectId}/approve-publishing/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  publishProject: (projectId: number, publishingJobId?: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/projects/${projectId}/publish/`,
      {
        method: 'POST',
        body: JSON.stringify(publishingJobId ? { publishing_job_id: publishingJobId } : {}),
      }
    ),
  retryPublishingJob: (jobId: number) =>
    request<{ success: boolean; output: Record<string, unknown>; error_message?: string }>(
      `/publishing-jobs/${jobId}/retry/`,
      { method: 'POST' }
    ),
  getYouTubeStatus: () => request<YouTubeConnectionStatus>('/youtube/connection-status/'),
  connectYouTube: () =>
    request<{ authorization_url: string; state: string }>('/youtube/connect/', { method: 'POST' }),
  disconnectYouTube: () =>
    request<{ connected: boolean }>('/youtube/disconnect/', { method: 'POST' }),
  getAnalyticsOverview: (startDate?: string, endDate?: string) => {
    const params = new URLSearchParams();
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    const qs = params.toString();
    return request<AnalyticsOverviewResponse>(`/analytics/overview/${qs ? `?${qs}` : ''}`);
  },
  getAnalyticsVideos: (format?: string) =>
    request<{ videos: AnalyticsVideoRow[] }>(
      `/analytics/videos/${format ? `?format=${format}` : ''}`
    ).then((r) => r.videos),
  getAnalyticsTrends: (startDate?: string, endDate?: string) => {
    const params = new URLSearchParams();
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    const qs = params.toString();
    return request<{ trends: Record<string, unknown>[] }>(
      `/analytics/trends/${qs ? `?${qs}` : ''}`
    ).then((r) => r.trends);
  },
  getAnalyticsComparison: () =>
    request<{ by_format: Record<string, unknown>; by_language: Record<string, unknown> }>(
      '/analytics/content-comparison/'
    ),
  getAnalyticsInsights: () =>
    request<{ insights: AnalyticsInsight[] }>('/analytics/insights/').then((r) => r.insights),
  getAnalyticsSyncHistory: () =>
    request<{ history: AnalyticsSyncJob[] }>('/analytics/sync-history/').then((r) => r.history),
  syncAnalytics: (startDate?: string, endDate?: string) =>
    request<AnalyticsSyncJob>('/analytics/sync/', {
      method: 'POST',
      body: JSON.stringify({
        ...(startDate ? { start_date: startDate } : {}),
        ...(endDate ? { end_date: endDate } : {}),
      }),
    }),
  generateAnalyticsInsights: () =>
    request<{ success: boolean; output: Record<string, unknown> }>(
      '/analytics/generate-insights/',
      { method: 'POST' }
    ),
  getProvidersHealth: () => request<ProvidersHealthSummary>('/providers/health/'),
  checkProviderHealth: (providerId?: string) =>
    request<ProvidersHealthSummary | ProviderHealthEntry>('/providers/health/check/', {
      method: 'POST',
      body: JSON.stringify(providerId ? { provider_id: providerId } : {}),
    }),
  getProviderHealthHistory: (providerId?: string) =>
    request<{ history: ProviderHealthHistoryRecord[] }>(
      `/providers/health/history/${providerId ? `?provider_id=${providerId}` : ''}`
    ).then((r) => r.history),
  getCommandCenterSummary: () => request<CommandCenterSummary>('/command-center/summary/'),
  getCommandCenterProjects: (params?: {
    search?: string;
    status?: string;
    sort?: string;
    page?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.search) qs.set('search', params.search);
    if (params?.status) qs.set('status', params.status);
    if (params?.sort) qs.set('sort', params.sort);
    if (params?.page) qs.set('page', String(params.page));
    const s = qs.toString();
    return request<{ total: number; page: number; page_size: number; results: CommandCenterProjectItem[] }>(
      `/command-center/projects/${s ? `?${s}` : ''}`
    );
  },
  getCommandCenterApprovals: () => request<CommandCenterApprovals>('/command-center/approvals/'),
  getCommandCenterAssets: () => request<CommandCenterAssets>('/command-center/assets/'),
  getCommandCenterActivity: () =>
    request<{ activity: CommandCenterActivityItem[] }>('/command-center/activity/').then(
      (r) => r.activity
    ),
  getMonitoringSummary: () => request<MonitoringSummary>('/monitoring/summary/'),
  runMonitoringNow: () =>
    request<{ status: string; report: Record<string, unknown> }>('/monitoring/run/', {
      method: 'POST',
    }),
  getMonitoringIncidents: (params?: { status?: string; severity?: string; page?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.severity) qs.set('severity', params.severity);
    if (params?.page) qs.set('page', String(params.page));
    const s = qs.toString();
    return request<{ total: number; page: number; page_size: number; results: MonitoringIncident[] }>(
      `/monitoring/incidents/${s ? `?${s}` : ''}`
    );
  },
  acknowledgeIncident: (incidentId: string, notes = '') =>
    request<MonitoringIncident>(`/monitoring/incidents/${incidentId}/acknowledge/`, {
      method: 'POST',
      body: JSON.stringify({ notes }),
    }),
  resolveIncident: (incidentId: string, notes = '') =>
    request<MonitoringIncident>(`/monitoring/incidents/${incidentId}/resolve/`, {
      method: 'POST',
      body: JSON.stringify({ notes }),
    }),
  getMonitoringExecutions: (params?: { status?: string; stage?: string; page?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.stage) qs.set('stage', params.stage);
    if (params?.page) qs.set('page', String(params.page));
    const s = qs.toString();
    return request<{ total: number; page: number; page_size: number; results: MonitoringExecutionItem[] }>(
      `/monitoring/executions/${s ? `?${s}` : ''}`
    );
  },
  getMonitoringReliability: () => request<MonitoringReliability>('/monitoring/reliability/'),
  retryProjectMonitoring: (projectId: number) =>
    request<{ success: boolean; error?: string; result?: Record<string, unknown> }>(
      `/monitoring/projects/${projectId}/retry/`,
      { method: 'POST', body: JSON.stringify({}) }
    ),
  resumeProjectMonitoring: (projectId: number) =>
    request<{ success: boolean; error?: string; current_state?: string }>(
      `/monitoring/projects/${projectId}/resume/`,
      { method: 'POST' }
    ),
  getGeminiWorkspace: (projectId: number) =>
    request<GeminiWorkspaceState>(`/projects/${projectId}/gemini-workspace/`),
  generateGeminiPrompt: (
    projectId: number,
    payload: { prompt_type: string; language?: string; extra_instructions?: string }
  ) =>
    request<GeminiPromptRecord>(`/projects/${projectId}/gemini-workspace/generate-prompt/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  markGeminiPromptCopied: (projectId: number, promptId: string) =>
    request<GeminiPromptRecord>(`/projects/${projectId}/gemini-workspace/mark-copied/`, {
      method: 'POST',
      body: JSON.stringify({ prompt_id: promptId }),
    }),
  updateGeminiPromptStatus: (
    projectId: number,
    payload: { prompt_id: string; generation_status: string; status_note?: string }
  ) =>
    request<GeminiPromptRecord>(`/projects/${projectId}/gemini-workspace/update-prompt-status/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getStoryboardTimeline: (projectId: number, storyboardId: number) =>
    request<StoryboardTimelineSummary>(
      `/projects/${projectId}/storyboards/${storyboardId}/timeline/`
    ),
  assembleStoryboard: (
    projectId: number,
    storyboardId: number,
    payload: { aspect_ratio?: string; normalize_audio?: boolean; preview_only?: boolean } = {}
  ) =>
    request<{ task_id: string; execution_id: number; status: string; timeline: StoryboardTimelineSummary }>(
      `/projects/${projectId}/storyboards/${storyboardId}/assemble/`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  getStoryboardAssemblyStatus: (projectId: number, storyboardId: number, executionId?: number) =>
    request<AsyncExecutionStatusResponse>(
      `/projects/${projectId}/storyboards/${storyboardId}/assemble/${executionId ? `?execution_id=${executionId}` : ''}`
    ),
  importSceneShot: (projectId: number, sceneId: number, formData: FormData) =>
    request<SceneVisualShotItem & { project_id: number; storyboard_id: number }>(
      `/projects/${projectId}/scenes/${sceneId}/import-shot/`,
      {
        method: 'POST',
        body: formData,
      }
    ),
  renderSceneMotion: (
    projectId: number,
    sceneId: number,
    payload: { replace_scene_file?: boolean } = {}
  ) =>
    request<{ task_id: string; execution_id: number; status: string; shot_count: number }>(
      `/projects/${projectId}/scenes/${sceneId}/render-motion/`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  getSceneMotionStatus: (projectId: number, sceneId: number, executionId?: number) =>
    request<AsyncExecutionStatusResponse<MotionRenderOutput>>(
      `/projects/${projectId}/scenes/${sceneId}/render-motion/${executionId ? `?execution_id=${executionId}` : ''}`
    ),
  importGeminiAsset: (
    projectId: number,
    formData: FormData
  ) =>
    request<GeminiImportedAssetRecord>(`/projects/${projectId}/gemini-workspace/import-asset/`, {
      method: 'POST',
      body: formData,
    }),
  getDesktopAgentStatus: () =>
    request<DesktopAgentStatus>('/desktop-jobs/agent-status/'),
  listProjectDesktopJobs: (projectId: number) =>
    request<DesktopAutomationJob[]>(`/projects/${projectId}/desktop-jobs/`),
  createDesktopJob: (
    projectId: number,
    payload: {
      job_type?: DesktopJobType;
      input_payload: Record<string, unknown>;
      chatgpt_project_url?: string;
      gemini_url?: string;
    }
  ) =>
    request<DesktopAutomationJob>(`/projects/${projectId}/desktop-jobs/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  resumeDesktopJobFromLogin: (jobId: number, projectId: number) =>
    request<DesktopAutomationJob>(`/desktop-jobs/${jobId}/heartbeat/`, {
      method: 'POST',
      body: JSON.stringify({
        project_id: projectId,
        current_step: 'resumed_by_operator',
        resume_from_login: true,
      }),
    }),
  pauseDesktopJobForHuman: (
    jobId: number,
    payload: { project_id: number; status: 'WAITING_FOR_LOGIN' | 'WAITING_FOR_HUMAN_FEEDBACK'; reason?: string }
  ) =>
    request<DesktopAutomationJob>(`/desktop-jobs/${jobId}/pause-for-human/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  submitDesktopJobFeedback: (
    jobId: number,
    payload: {
      action: 'approve' | 'revise' | 'cancel';
      project_id?: number;
      feedback?: string;
      target_areas?: string[];
    }
  ) =>
    request<DesktopJobFeedbackResponse>(`/desktop-jobs/${jobId}/submit-feedback/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  uploadDesktopJobFallbackAudio: (jobId: number, projectId: number, file: File) => {
    const fd = new FormData();
    fd.append('action', 'approve');
    fd.append('project_id', String(projectId));
    fd.append('file', file);
    return request<DesktopJobFeedbackResponse>(`/desktop-jobs/${jobId}/submit-feedback/`, {
      method: 'POST',
      body: fd,
    });
  },
  getDesktopJobAudioInfo: (jobId: number) =>
    request<DesktopJobAudioInfo>(`/desktop-jobs/${jobId}/audio-info/`),
  getDesktopJobAudioPreviewUrl: (jobId: number) =>
    `${API_BASE}/desktop-jobs/${jobId}/audio-preview/`,
  approveDesktopJobTrack: (
    jobId: number,
    payload: { approval_notes?: string; allow_force?: boolean } = {}
  ) =>
    request<DesktopJobApproveResponse>(`/desktop-jobs/${jobId}/approve-track/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
