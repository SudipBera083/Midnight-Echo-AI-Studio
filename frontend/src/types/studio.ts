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
