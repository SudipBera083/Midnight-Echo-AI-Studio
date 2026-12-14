export interface ProductionProject {
  id: number;
  production_id: string;
  title: string;
  language: string;
  target_genre: string;
  creative_brief: string;
  current_state: string;
  previous_state: string;
  is_autonomous: boolean;
  manual_final_approval_required: boolean;
  final_approved: boolean;
  final_approved_at: string | null;
  error_message: string;
  created_at: string;
  updated_at: string;
}

export interface AgentExecution {
  id: number;
  project: number | null;
  agent_name: string;
  stage: string;
  status: string;
  celery_task_id: string;
  started_at: string | null;
  completed_at: string | null;
  retry_count: number;
  validation_score: number | null;
  error_message: string;
  created_at: string;
}

export interface OverviewMetrics {
  total_projects: number;
  active_generations: number;
  completed_productions: number;
  failed_tasks: number;
  scheduled_uploads: number;
  published_videos: number;
}

export interface OverviewResponse {
  metrics: OverviewMetrics;
  pipeline_stages: string[];
  latest_projects: ProductionProject[];
  recent_executions: AgentExecution[];
}

export interface AgentInfo {
  name: string;
  stage: string;
  provider: string;
  target_phase: number;
  description: string;
  phase1_status: string;
}

export interface SystemHealth {
  database: { status: string; engine?: string; error?: string };
  redis: { status: string; url?: string; error?: string };
  celery: { status: string; workers: string[]; error?: string };
  ollama: {
    status: string;
    base_url: string;
    configured_model: string;
    model_available: boolean;
    available_models: string[];
    error?: string;
  };
  gemini: {
    status: string;
    configured_model: string;
    api_key_present: boolean;
  };
  youtube?: {
    status: string;
    api_key_present: boolean;
    daily_quota_limit: number;
  };
  lyria?: {
    status: string;
    model: string;
    auth_mode: string;
    api_key_present: boolean;
    message?: string;
  };
}

export interface MusicGeneration {
  id: number;
  generation_id: string;
  project: number;
  lyrics_version: number;
  version_number: number;
  provider_name: string;
  model_used: string;
  external_job_id: string;
  genre: string;
  bpm: number;
  vocal_style: string;
  instruments: string[];
  mood: string;
  music_direction: Record<string, unknown>;
  generation_prompt: string;
  target_duration_seconds: number;
  status: string;
  attempt_number: number;
  audio_file_path: string;
  mime_type: string;
  file_size_bytes: number;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  error_message: string;
  is_selected: boolean;
  is_approved: boolean;
  force_approved: boolean;
  approved_by: string;
  approved_at: string | null;
  approval_notes: string;
  created_at: string;
}

export interface AudioValidation {
  id: number;
  music_generation: number;
  file_integrity_ok: boolean;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  peak_amplitude_db: number | null;
  rms_loudness_db: number | null;
  clipping_detected: boolean;
  clipping_percentage: number;
  silence_gaps_detected: boolean;
  silence_percentage: number;
  overall_score: number;
  passed: boolean;
  warnings: string[];
  critical_errors: string[];
  duration_assessment: string;
  lyric_verification_status: string;
  lyric_transcript: string;
  metrics: Record<string, unknown>;
  report_file_path: string;
  created_at: string;
}

export interface AudioComparisonEntry {
  generation: MusicGeneration;
  latest_validation: AudioValidation | null;
}

export interface VideoScene {
  id: number;
  storyboard: number;
  scene_number: number;
  scene_title: string;
  start_time_seconds: number;
  end_time_seconds: number;
  narrative_purpose: string;
  lyrics_section: string;
  emotional_intensity: string;
  visual_description: string;
  environment: string;
  camera_movement: string;
  lighting: string;
  color_palette: string;
  transition: string;
  video_prompt: string;
  provider_request_id: string;
  model_used: string;
  scene_file_path: string;
  status: string;
  error_message: string;
  is_approved: boolean;
}

export interface VideoStoryboard {
  id: number;
  project: number;
  music_generation: number;
  version_number: number;
  aspect_ratio: string;
  song_analysis: Record<string, unknown>;
  visual_direction: Record<string, unknown>;
  character_bible: Record<string, unknown>;
  reference_assets: Record<string, unknown>[];
  visual_style: string;
  total_duration_seconds: number;
  scenes: VideoScene[];
  is_approved: boolean;
  created_at: string;
}

export interface VideoGeneration {
  id: number;
  generation_id: string;
  project: number;
  storyboard: number;
  music_generation: number | null;
  version_number: number;
  aspect_ratio: string;
  is_short: boolean;
  status: string;
  output_file_path: string;
  error_message: string;
  is_approved: boolean;
  approved_by: string;
  approved_at: string | null;
  approval_notes: string;
  created_at: string;
}

export interface VideoValidation {
  id: number;
  video_generation: number;
  file_integrity_ok: boolean;
  resolution: string;
  frame_rate: number;
  duration_seconds: number;
  audio_present: boolean;
  audio_synced: boolean;
  black_frames_detected: boolean;
  frozen_frames_detected: boolean;
  overall_score: number;
  passed: boolean;
  warnings: string[];
  critical_errors: string[];
  metrics: Record<string, unknown>;
  created_at: string;
}

export interface Thumbnail {
  id: number;
  project: number;
  version_number: number;
  concept_name: string;
  prompt: string;
  overlay_text: string;
  aspect_ratio: string;
  width: number;
  height: number;
  file_size_bytes: number;
  mime_type: string;
  file_path: string;
  status: string;
  validation_passed: boolean;
  validation_notes: string;
  validation_report: Record<string, unknown>;
  is_selected: boolean;
  is_approved: boolean;
  created_at: string;
}

export interface SEOData {
  id: number;
  project: number;
  youtube_title: string;
  alternative_titles: string[];
  description: string;
  short_description: string;
  tags: string[];
  hashtags: string[];
  search_keywords: string[];
  target_audience: string;
  category: string;
  language: string;
  suggested_playlist: string;
  thumbnail_text: string;
  pinned_comment: string;
  community_post: string;
  shorts_caption: string;
  validation_passed: boolean;
  validation_report: Record<string, unknown>;
  is_approved: boolean;
  created_at: string;
}

export interface PublishingJob {
  id: number;
  project: number;
  video_generation: number;
  thumbnail: number;
  seo_data: number;
  youtube_video: number | null;
  visibility: string;
  scheduled_for: string | null;
  publication_timezone: string;
  status: string;
  upload_progress: number;
  upload_attempts: number;
  is_approved: boolean;
  approved_by: string;
  approved_at: string | null;
  error_message: string;
  provider_metadata: Record<string, unknown>;
  created_at: string;
}

export interface YouTubeConnectionStatus {
  connected: boolean;
  client_secrets_configured: boolean;
  channel_title: string;
  scopes: string[];
  expiry: string;
}

export interface PublishingPreview {
  project: ProductionProject;
  approved_video: VideoGeneration | null;
  selected_thumbnail: Thumbnail | null;
  seo_data: SEOData | null;
  publishing_jobs: PublishingJob[];
  youtube_connection: YouTubeConnectionStatus;
}

export interface AnalyticsOverviewResponse {
  start_date: string;
  end_date: string;
  record_count: number;
  integration: {
    integration_status: string;
    connected: boolean;
    analytics_authorized: boolean;
    channel_title?: string;
    missing_scope?: string;
  };
  metrics: {
    total_views: number | null;
    total_watch_time_minutes: number | null;
    total_likes: number | null;
    total_comments: number | null;
    total_shares: number | null;
    subscribers_gained: number | null;
    subscribers_lost: number | null;
    average_view_duration_seconds: number | null;
    average_view_percentage: number | null;
  };
}

export interface AnalyticsVideoRow {
  id: number;
  youtube_video_id: string;
  youtube_url: string;
  title: string;
  language: string;
  content_format: string;
  classification_confidence: number;
  published_at: string | null;
  latest_snapshot: {
    views: number | null;
    watch_time_minutes: number | null;
    average_view_percentage: number | null;
    likes: number | null;
  } | null;
  performance_profile: {
    reach_score: number | null;
    engagement_score: number | null;
    watch_time_quality_score: number | null;
    is_estimated: boolean;
  } | null;
}

export interface AnalyticsInsight {
  id: number;
  insight_type: string;
  title: string;
  summary: string;
  confidence_level: string;
  limitations: string;
  suggested_experiment: string;
  is_advisory: boolean;
}

export interface AnalyticsSyncJob {
  id: number;
  sync_type: string;
  start_date: string;
  end_date: string;
  status: string;
  integration_status: string;
  records_synced: number;
  error_message: string;
  created_at: string;
}

export interface ProviderHealthEntry {
  provider_id: string;
  provider_name: string;
  category: 'ai' | 'youtube' | 'infrastructure' | string;
  status:
    | 'HEALTHY'
    | 'DEGRADED'
    | 'UNAVAILABLE'
    | 'NOT_CONFIGURED'
    | 'AUTHENTICATION_ERROR'
    | 'QUOTA_EXHAUSTED'
    | 'UNKNOWN'
    | string;
  is_configured: boolean;
  is_reachable: boolean | null;
  is_authenticated: boolean | null;
  last_successful_check: string | null;
  last_attempted_check: string;
  latency_ms: number | null;
  error_message: string;
  check_type: 'LIVE' | 'MOCKED' | string;
  remediation: string;
  metadata: Record<string, unknown>;
}

export interface ProvidersHealthSummary {
  overall_status: string;
  summary: {
    total: number;
    healthy: number;
    degraded: number;
    unavailable: number;
    not_configured: number;
    authentication_error: number;
    quota_exhausted: number;
    unknown: number;
  };
  providers: ProviderHealthEntry[];
  checked_at: string;
}

export interface ProviderHealthHistoryRecord {
  id: number;
  provider_id: string;
  provider_name: string;
  category: string;
  status: string;
  check_type: string;
  latency_ms: number | null;
  error_message: string;
  created_at: string;
}

export type GeminiGenerationStatus =
  | 'idle'
  | 'pending'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'timed_out';

export interface ExternalGenerationStatusSummary {
  prompt_id: string;
  prompt_type: string;
  generation_status: GeminiGenerationStatus;
  status_note: string;
  status_updated_at: string | null;
}

export interface SceneVisualShotItem {
  id: number;
  shot_number: number;
  duration_seconds: number;
  motion_effect: string;
  transition_type: string;
  transition_duration: number;
  width: number;
  height: number;
  file_size_bytes: number;
  is_approved: boolean;
  media_url: string;
}

export interface MotionRenderOutput {
  output_file_path: string;
  duration_seconds: number;
  expected_duration_seconds: number;
  resolution: string;
  frame_rate: number;
  codec: string;
  audio_present: boolean;
  shot_count: number;
  validation?: {
    passed: boolean;
    duration_within_tolerance: boolean;
  };
}

export interface AsyncExecutionStatusResponse<T = Record<string, unknown>> {
  execution_id?: number;
  status: string;
  celery_task_id?: string;
  output?: T;
  error_message?: string;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface StoryboardTimelineSceneItem {
  id: number;
  scene_number: number;
  scene_title: string;
  start_time_seconds: number;
  end_time_seconds: number;
  planned_duration_seconds: number;
  actual_duration_seconds: number | null;
  file_exists: boolean;
  is_approved: boolean;
  probe_error: string;
  visual_shots?: SceneVisualShotItem[];
}

export interface StoryboardTimelineSummary {
  project_id: number;
  storyboard_id: number;
  music_generation_id: number | null;
  audio_approved: boolean;
  target_audio_duration_seconds: number | null;
  registered_video_duration_seconds: number;
  missing_duration_seconds: number | null;
  excess_duration_seconds: number | null;
  expected_final_duration_seconds: number;
  scene_count: number;
  missing_files: number[];
  invalid_durations: number[];
  is_complete: boolean;
  assembly_ready: boolean;
  scenes: StoryboardTimelineSceneItem[];
}

export interface GeminiPromptRecord {
  id: string;
  prompt_type: string;
  language: string;
  prompt_text: string;
  source: string;
  created_at: string;
  created_by: string;
  copied_count: number;
  last_copied_at: string | null;
  generation_status?: GeminiGenerationStatus;
  status_note?: string;
  status_updated_at?: string | null;
}

export interface GeminiImportedAssetRecord {
  id: string;
  asset_type: string;
  object_id: number | null;
  source: string;
  file_path: string;
  prompt_id: string;
  notes: string;
  imported_by: string;
  imported_at: string;
  requires_approval: boolean;
  validation_passed?: boolean;
}

export interface GeminiWorkspaceState {
  project_id: number;
  project_title: string;
  integration_mode: string;
  gemini_api_required: boolean;
  prompt_types: { id: string; label: string; description: string }[];
  valid_generation_statuses?: GeminiGenerationStatus[];
  prompts: GeminiPromptRecord[];
  imported_assets: GeminiImportedAssetRecord[];
}

export interface CommandCenterSummary {
  executive: {
    total_projects: number;
    active_projects: number;
    completed_projects: number;
    failed_projects: number;
    waiting_for_user_projects: number;
    paused_projects: number;
    songs_generated: number;
    audio_validations_completed: number;
    videos_generated: number;
    thumbnails_generated: number;
    scheduled_uploads: number;
    published_videos: number;
  };
  publishing: {
    draft_videos: number;
    approved_videos: number;
    scheduled_videos: number;
    published_videos: number;
    failed_publishing_jobs: number;
    latest_publishing_activity: Record<string, unknown>[];
  };
  analytics: {
    metrics: {
      views: number | null;
      watch_time_minutes: number | null;
      subscribers_gained: number | null;
      likes: number | null;
      comments: number | null;
    };
    last_successful_sync_at: string | null;
    top_videos: { id: number; title: string; youtube_video_id: string; content_format: string; views: number | null }[];
  };
  provider_health: {
    total: number;
    healthy: number;
    degraded: number;
    unavailable: number;
    not_configured: number;
    last_checked_at: string | null;
    overall_status: string;
  };
  provider_readiness?: {
    zero_cost_first: boolean;
    paid_execution_enabled_by_default: boolean;
    category_selection: Record<string, { selected_provider: string | null; ready: boolean; execution_mode?: string; reason?: string }>;
  };
  ai_usage?: {
    total_usage_today: number;
    total_estimated_cost_usd: number;
  };
  youtube_readiness?: {
    oauth_status: string;
    connected: boolean;
    upload_capable: boolean;
    channel_title: string;
  };
  pipeline_stages: string[];
}

export interface CommandCenterProjectItem extends ProductionProject {
  progress_percent: number;
  publishing_status: string;
  last_activity_at: string;
  external_generation_status?: ExternalGenerationStatusSummary | null;
  stage_details: Record<
    string,
    {
      status: string;
      started_at: string | null;
      completed_at: string | null;
      duration_seconds: number | null;
      error_message: string;
      failure_category: string;
    }
  >;
}

export interface CommandCenterApprovals {
  total_pending: number;
  lyrics_awaiting_approval: { id: number; project_id: number; project_title: string; version: number }[];
  music_awaiting_approval: { id: number; project_id: number; project_title: string; version: number }[];
  video_awaiting_approval: { id: number; project_id: number; project_title: string; version: number }[];
  thumbnails_awaiting_selection: { id: number; project_id: number; project_title: string; version: number }[];
  seo_awaiting_approval: { id: number; project_id: number; project_title: string; youtube_title: string }[];
  publishing_awaiting_approval: { id: number; project_id: number; project_title: string; visibility: string }[];
  projects_waiting_for_user: { id: number; title: string; previous_state: string; reason: string }[];
}

export interface CommandCenterAssets {
  counts: {
    lyrics_versions: number;
    audio_files: number;
    storyboards: number;
    video_scenes: number;
    final_videos: number;
    thumbnails: number;
    seo_entries: number;
  };
  assets: {
    asset_type: string;
    id: number;
    project_id: number;
    project_title: string;
    version: number;
    status: string;
    validation_status: string;
    file_available: boolean;
    created_at: string;
  }[];
}

export interface CommandCenterActivityItem {
  event_type: string;
  title: string;
  status: string;
  project_id: number | null;
  project_title: string | null;
  detail: string;
  timestamp: string;
}

export interface ResearchReport {
  id: number;
  project: number;
  query_topics: string[];
  trending_themes: string[];
  keywords: string[];
  competitor_channels: {
    channel_id: string;
    title: string;
    subscriber_count: number;
    video_count: number;
  }[];
  video_signals: {
    video_id: string;
    title: string;
    channel_title: string;
    view_count: number;
    like_count: number;
    comment_count: number;
  }[];
  summary: string;
  quota_units_used: number;
  status: string;
  created_at: string;
}

export interface SongIdea {
  id: number;
  project: number;
  song_title: string;
  language: string;
  genre: string;
  emotional_theme: string;
  target_audience: string;
  storyline: string;
  mood: string;
  musical_direction: string;
  target_duration_seconds: number;
  bpm_recommendation: number;
  originality_assessment: string;
  opportunity_score: number;
  rank: number;
  is_recommended: boolean;
  is_selected: boolean;
}

export interface LyricsVersion {
  id: number;
  project: number;
  song_idea: number | null;
  parent_version: number | null;
  version_number: number;
  language: string;
  model_used: string;
  content: string;
  structured_sections: Record<string, string>;
  revision_notes: string;
  is_approved: boolean;
  created_at: string;
}

export interface LyricsValidation {
  id: number;
  lyrics_version: number;
  critic_model: string;
  overall_score: number;
  criteria_scores: Record<string, number>;
  feedback: string;
  passed: boolean;
  attempt_number: number;
  created_at: string;
}

export interface ProviderConfiguration {
  id: number;
  name: string;
  provider_type: string;
  is_enabled: boolean;
  is_local: boolean;
  is_free_tier: boolean;
  endpoint_url: string;
  default_model: string;
  credential_env_var: string;
  daily_quota_limit: number;
  usage_today: number;
  estimated_cost_usd: string;
}

export interface MonitoringSummary {
  overall_status: 'HEALTHY' | 'WARNING' | 'CRITICAL' | string;
  incidents: {
    open: number;
    acknowledged: number;
    resolved: number;
    critical: number;
    error: number;
  };
  executions: {
    active: number;
    failed: number;
    retry_exhausted: number;
    stuck_stages: number;
    pending_approvals: number;
  };
  system: {
    database_available: boolean;
    worker_status: string;
    workers: string[];
    beat_configured: boolean;
    beat_schedules: string[];
  };
  recent_alerts: {
    id: number;
    incident_id: string | null;
    channel: string;
    severity: string;
    title: string;
    status: string;
    created_at: string;
  }[];
}

export interface MonitoringIncident {
  id: number;
  incident_id: string;
  fingerprint: string;
  project: number | null;
  project_title: string | null;
  stage: string;
  execution: number | null;
  task_id: string;
  incident_type: string;
  severity: 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL' | string;
  status: 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED' | 'SUPPRESSED' | string;
  title: string;
  description: string;
  sanitized_error: string;
  detected_at: string;
  last_occurred_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string;
  resolved_at: string | null;
  resolved_by: string;
  resolution_notes: string;
  occurrence_count: number;
  metadata: Record<string, unknown>;
}

export interface MonitoringExecutionItem {
  id: number;
  project_id: number | null;
  project_title: string | null;
  agent_name: string;
  stage: string;
  status: string;
  celery_task_id: string;
  started_at: string | null;
  completed_at: string | null;
  duration_seconds: number | null;
  retry_count: number;
  failure_category: string;
  error_summary: string;
  created_at: string;
}

export interface MonitoringReliability {
  total_executions: number;
  successful_executions: number;
  failed_executions: number;
  running_executions: number;
  retryable_failures: number;
  terminal_failures: number;
  average_execution_duration_seconds: number | null;
  success_rate_percent: number | null;
  stage_failure_rate_percent: number | null;
  retry_rate_percent: number | null;
  stuck_project_count: number;
  pending_approval_count: number;
  task_dispatch_failure_count: number;
  stage_reliability: {
    stage: string;
    total: number;
    completed: number;
    failed: number;
    running: number;
    failure_rate_percent: number | null;
    timeout_threshold_seconds: number;
  }[];
}

export type DesktopJobType =
  | 'FULL_SONG_LOOP'
  | 'CHATGPT_CONCEPT_LYRICS'
  | 'GEMINI_AUDIO'
  | 'CHATGPT_REVISION';

export type DesktopJobStatus =
  | 'QUEUED'
  | 'RUNNING'
  | 'WAITING_FOR_LOGIN'
  | 'WAITING_FOR_HUMAN_FEEDBACK'
  | 'COMPLETED'
  | 'FAILED'
  | 'CANCELLED';

export interface DesktopJobActionLogEntry {
  timestamp: string;
  step: string;
  message: string;
}

export interface DesktopAutomationJob {
  id: number;
  job_uuid: string;
  project: number;
  job_type: DesktopJobType;
  status: DesktopJobStatus;
  current_step: string;
  input_payload: Record<string, unknown>;
  chatgpt_project_url: string;
  gemini_url: string;
  retrieved_lyrics: string;
  retrieved_prompt: string;
  downloaded_file_path: string;
  imported_asset_id: string;
  attempt_count: number;
  error_message: string;
  action_log: DesktopJobActionLogEntry[];
  screenshot_paths: string[];
  claimed_by: string;
  heartbeat_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DesktopAgentStatus {
  online: boolean;
  agent_name: string;
  browser_connected: boolean;
  browser_status: 'connected' | 'disconnected' | 'unknown';
  last_heartbeat: string | null;
  current_job_id: number | null;
  current_step: string;
  active_job: DesktopAutomationJob | null;
}

export interface DesktopJobAudioInfo {
  exists: boolean;
  valid: boolean;
  filename: string;
  size_bytes: number;
  mime_type: string;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  validation_passed: boolean;
  validation_score?: number | null;
  validation_warnings?: string[];
  validation_errors?: string[];
  imported_music_generation_id?: number | null;
  is_approved?: boolean;
  error: string;
}

export interface DesktopJobFeedbackResponse {
  job: DesktopAutomationJob;
  revision_job: DesktopAutomationJob | null;
  imported_assets: Record<string, unknown>[];
}

export interface DesktopJobApproveResponse {
  job: DesktopAutomationJob;
  music_generation_id: number;
  lyrics_version_id: number | null;
  validation_passed: boolean;
  ready_for_video_production: boolean;
  video_production_started: boolean;
  imported_assets: Record<string, unknown>[];
}
