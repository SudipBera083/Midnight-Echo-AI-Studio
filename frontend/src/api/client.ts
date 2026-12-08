import type {
  AgentExecution,
  AgentInfo,
  AnalyticsInsight,
  AnalyticsOverviewResponse,
  AnalyticsSyncJob,
  AnalyticsVideoRow,
  AudioComparisonEntry,
  AudioValidation,
  LyricsValidation,
  LyricsVersion,
  MusicGeneration,
  OverviewResponse,
  ProductionProject,
  ProviderConfiguration,
  PublishingJob,
  PublishingPreview,
  ResearchReport,
  SEOData,
  SongIdea,
  SystemHealth,
  Thumbnail,
  VideoGeneration,
  VideoStoryboard,
  VideoValidation,
  YouTubeConnectionStatus,
} from '../types/studio';

const API_BASE = '/api/v1';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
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
};
