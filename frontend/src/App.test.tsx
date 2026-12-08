import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';

describe('Midnight Echo AI Studio Dashboard', () => {
  beforeEach(() => {
    window.history.pushState({}, '', '/');
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/command-center/summary/')) {
          return new Response(
            JSON.stringify({
              executive: {
                total_projects: 1,
                active_projects: 1,
                completed_projects: 0,
                failed_projects: 0,
                waiting_for_user_projects: 0,
                paused_projects: 0,
                songs_generated: 1,
                audio_validations_completed: 1,
                videos_generated: 1,
                thumbnails_generated: 1,
                scheduled_uploads: 0,
                published_videos: 0,
              },
              publishing: {
                draft_videos: 1,
                approved_videos: 0,
                scheduled_videos: 0,
                published_videos: 0,
                failed_publishing_jobs: 0,
                latest_publishing_activity: [],
              },
              analytics: {
                metrics: {
                  views: null,
                  watch_time_minutes: null,
                  subscribers_gained: null,
                  likes: null,
                  comments: null,
                },
                last_successful_sync_at: null,
                top_videos: [],
              },
              provider_health: {
                total: 1,
                healthy: 1,
                degraded: 0,
                unavailable: 0,
                not_configured: 0,
                last_checked_at: new Date().toISOString(),
                overall_status: 'HEALTHY',
              },
              pipeline_stages: ['IDEA_RESEARCH', 'LYRICS_GENERATION', 'PUBLISHED'],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/command-center/projects/')) {
          return new Response(
            JSON.stringify({
              total: 1,
              page: 1,
              page_size: 20,
              results: [
                {
                  id: 1,
                  production_id: 'uuid-1234',
                  title: 'Neon Monsoon',
                  language: 'English',
                  target_genre: 'Synthwave',
                  creative_brief: '',
                  current_state: 'IDEA_RESEARCH',
                  previous_state: '',
                  is_autonomous: false,
                  manual_final_approval_required: true,
                  final_approved: false,
                  final_approved_at: null,
                  error_message: '',
                  created_at: new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                  progress_percent: 10,
                  publishing_status: 'NOT_STARTED',
                  last_activity_at: new Date().toISOString(),
                  stage_details: {},
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/command-center/approvals/')) {
          return new Response(
            JSON.stringify({
              total_pending: 1,
              lyrics_awaiting_approval: [
                { id: 5, project_id: 1, project_title: 'Neon Monsoon', version: 1 },
              ],
              music_awaiting_approval: [],
              video_awaiting_approval: [],
              thumbnails_awaiting_selection: [],
              seo_awaiting_approval: [],
              publishing_awaiting_approval: [],
              projects_waiting_for_user: [],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/command-center/assets/')) {
          return new Response(
            JSON.stringify({
              counts: {
                lyrics_versions: 1,
                audio_files: 1,
                storyboards: 0,
                video_scenes: 0,
                final_videos: 0,
                thumbnails: 0,
                seo_entries: 0,
              },
              assets: [
                {
                  asset_type: 'audio',
                  id: 20,
                  project_id: 1,
                  project_title: 'Neon Monsoon',
                  version: 1,
                  status: 'COMPLETED',
                  validation_status: 'PASSED',
                  file_available: true,
                  created_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/command-center/activity/')) {
          return new Response(
            JSON.stringify({
              activity: [
                {
                  event_type: 'AGENT_EXECUTION',
                  title: 'lyrics_writer (LYRICS_GENERATION)',
                  status: 'COMPLETED',
                  project_id: 1,
                  project_title: 'Neon Monsoon',
                  detail: '',
                  timestamp: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/monitoring/summary/')) {
          return new Response(
            JSON.stringify({
              overall_status: 'WARNING',
              incidents: { open: 1, acknowledged: 0, resolved: 0, critical: 0, error: 1 },
              executions: { active: 0, failed: 1, retry_exhausted: 0, stuck_stages: 0, pending_approvals: 1 },
              system: {
                database_available: true,
                worker_status: 'HEALTHY',
                workers: ['celery@local'],
                beat_configured: true,
                beat_schedules: ['periodic-system-monitoring'],
              },
              recent_alerts: [],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/monitoring/reliability/')) {
          return new Response(
            JSON.stringify({
              total_executions: 2,
              successful_executions: 1,
              failed_executions: 1,
              running_executions: 0,
              retryable_failures: 1,
              terminal_failures: 0,
              average_execution_duration_seconds: 12.5,
              success_rate_percent: 50.0,
              stage_failure_rate_percent: 50.0,
              retry_rate_percent: 50.0,
              stuck_project_count: 0,
              pending_approval_count: 1,
              task_dispatch_failure_count: 0,
              stage_reliability: [],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/monitoring/incidents/')) {
          return new Response(
            JSON.stringify({
              total: 1,
              page: 1,
              page_size: 20,
              results: [
                {
                  id: 1,
                  incident_id: 'inc-uuid-1',
                  fingerprint: 'TASK_FAILURE:1:MUSIC_GENERATION:music',
                  project: 1,
                  project_title: 'Neon Monsoon',
                  stage: 'MUSIC_GENERATION',
                  execution: 20,
                  task_id: 'task-1',
                  incident_type: 'TASK_FAILURE',
                  severity: 'ERROR',
                  status: 'OPEN',
                  title: 'Music generation timeout',
                  description: 'Timed out waiting for provider',
                  sanitized_error: 'TimeoutError',
                  detected_at: new Date().toISOString(),
                  last_occurred_at: new Date().toISOString(),
                  acknowledged_at: null,
                  acknowledged_by: '',
                  resolved_at: null,
                  resolved_by: '',
                  resolution_notes: '',
                  occurrence_count: 1,
                  metadata: {},
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/monitoring/executions/')) {
          return new Response(
            JSON.stringify({
              total: 1,
              page: 1,
              page_size: 20,
              results: [
                {
                  id: 20,
                  project_id: 1,
                  project_title: 'Neon Monsoon',
                  agent_name: 'music_production',
                  stage: 'MUSIC_GENERATION',
                  status: 'FAILED',
                  celery_task_id: 'task-1',
                  started_at: new Date().toISOString(),
                  completed_at: new Date().toISOString(),
                  duration_seconds: 12.5,
                  retry_count: 1,
                  failure_category: 'RETRYABLE',
                  error_summary: 'TimeoutError',
                  created_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/monitoring/projects/1/retry/')) {
          return new Response(JSON.stringify({ success: true }), { status: 200 });
        }
        if (url.includes('/overview/')) {
          if (url.includes('/lyrics-versions/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 5,
                  project: 1,
                  song_idea: 10,
                  parent_version: null,
                  version_number: 1,
                  language: 'English',
                  model_used: 'qwen3:8b',
                  content: 'INTRO\nNeon rain',
                  structured_sections: { INTRO: 'Neon rain' },
                  revision_notes: '',
                  is_approved: true,
                  created_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/validation/')) {
          return new Response(
            JSON.stringify([
              {
                id: 30,
                music_generation: 20,
                file_integrity_ok: true,
                duration_seconds: 2.0,
                sample_rate: 16000,
                channels: 2,
                peak_amplitude_db: -7.9,
                rms_loudness_db: -11.0,
                clipping_detected: false,
                clipping_percentage: 0,
                silence_gaps_detected: false,
                silence_percentage: 0,
                overall_score: 100,
                passed: true,
                warnings: [],
                critical_errors: [],
                duration_assessment: 'ok',
                lyric_verification_status: 'unavailable',
                lyric_transcript: '',
                metrics: {},
                report_file_path: '',
                created_at: new Date().toISOString(),
              },
            ]),
            { status: 200 }
          );
        }
        if (url.includes('/music-generations')) {
          return new Response(
            JSON.stringify([
              {
                id: 20,
                generation_id: 'gen-uuid-1',
                project: 1,
                lyrics_version: 5,
                version_number: 1,
                provider_name: 'lyria',
                model_used: 'lyria-3-pro-preview',
                external_job_id: 'req-1',
                genre: 'Synthwave',
                bpm: 96,
                vocal_style: 'Warm vocal',
                instruments: ['synth'],
                mood: 'Dreamy',
                music_direction: {},
                generation_prompt: 'Prompt',
                target_duration_seconds: 180,
                status: 'COMPLETED',
                attempt_number: 1,
                audio_file_path: 'media/audio/1/gen-uuid-1/original.wav',
                mime_type: 'audio/wav',
                file_size_bytes: 32000,
                duration_seconds: 2.0,
                sample_rate: 16000,
                channels: 2,
                error_message: '',
                is_selected: true,
                is_approved: false,
                force_approved: false,
                approved_by: '',
                approved_at: null,
                approval_notes: '',
                created_at: new Date().toISOString(),
              },
            ]),
            { status: 200 }
          );
        }
        if (url.includes('/audio-comparison/')) {
          return new Response(
            JSON.stringify({
              project_id: 1,
              versions: [
                {
                  generation: {
                    id: 20,
                    generation_id: 'gen-uuid-1',
                    project: 1,
                    lyrics_version: 5,
                    version_number: 1,
                    provider_name: 'lyria',
                    model_used: 'lyria-3-pro-preview',
                    external_job_id: 'req-1',
                    genre: 'Synthwave',
                    bpm: 96,
                    vocal_style: 'Warm vocal',
                    instruments: ['synth'],
                    mood: 'Dreamy',
                    music_direction: {},
                    generation_prompt: 'Prompt',
                    target_duration_seconds: 180,
                    status: 'COMPLETED',
                    attempt_number: 1,
                    audio_file_path: 'media/audio/1/gen-uuid-1/original.wav',
                    mime_type: 'audio/wav',
                    file_size_bytes: 32000,
                    duration_seconds: 2.0,
                    sample_rate: 16000,
                    channels: 2,
                    error_message: '',
                    is_selected: true,
                    is_approved: false,
                    force_approved: false,
                    approved_by: '',
                    approved_at: null,
                    approval_notes: '',
                    created_at: new Date().toISOString(),
                  },
                  latest_validation: {
                    id: 30,
                    music_generation: 20,
                    file_integrity_ok: true,
                    duration_seconds: 2.0,
                    sample_rate: 16000,
                    channels: 2,
                    peak_amplitude_db: -7.9,
                    rms_loudness_db: -11.0,
                    clipping_detected: false,
                    clipping_percentage: 0,
                    silence_gaps_detected: false,
                    silence_percentage: 0,
                    overall_score: 100,
                    passed: true,
                    warnings: [],
                    critical_errors: [],
                    duration_assessment: 'ok',
                    lyric_verification_status: 'unavailable',
                    lyric_transcript: '',
                    metrics: {},
                    report_file_path: '',
                    created_at: new Date().toISOString(),
                  },
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/video-storyboards/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 40,
                  project: 1,
                  music_generation: 20,
                  version_number: 1,
                  aspect_ratio: '16:9',
                  song_analysis: {},
                  visual_direction: {},
                  character_bible: {},
                  reference_assets: [],
                  visual_style: 'Anamorphic noir',
                  total_duration_seconds: 16,
                  is_approved: false,
                  created_at: new Date().toISOString(),
                  scenes: [
                    {
                      id: 41,
                      storyboard: 40,
                      scene_number: 1,
                      scene_title: 'Scene 1 — INTRO',
                      start_time_seconds: 0,
                      end_time_seconds: 8,
                      narrative_purpose: 'Opening',
                      lyrics_section: 'INTRO',
                      emotional_intensity: 'medium',
                      visual_description: 'Rainy street',
                      environment: 'City',
                      camera_movement: 'Dolly',
                      lighting: 'Neon',
                      color_palette: 'Indigo',
                      transition: 'crossfade',
                      video_prompt: 'Prompt',
                      provider_request_id: '',
                      model_used: '',
                      scene_file_path: '',
                      status: 'PENDING',
                      error_message: '',
                      is_approved: false,
                    },
                  ],
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/video-generations')) {
          return new Response(JSON.stringify({ results: [] }), { status: 200 });
        }
        if (url.includes('/thumbnails')) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes('/seo')) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes('/publishing-preview/')) {
          return new Response(
            JSON.stringify({
              project: { id: 1, title: 'Neon Monsoon' },
              approved_video: null,
              selected_thumbnail: null,
              seo_data: null,
              publishing_jobs: [],
              youtube_connection: {
                connected: false,
                client_secrets_configured: false,
                channel_title: '',
                scopes: [],
                expiry: '',
              },
            }),
            { status: 200 }
          );
        }
        if (url.includes('/analytics/overview/')) {
          return new Response(
            JSON.stringify({
              start_date: '2026-11-01',
              end_date: '2026-12-01',
              record_count: 0,
              integration: {
                integration_status: 'unconfigured',
                connected: false,
                analytics_authorized: false,
              },
              metrics: {
                total_views: null,
                total_watch_time_minutes: null,
                total_likes: null,
                total_comments: null,
                total_shares: null,
                subscribers_gained: null,
                subscribers_lost: null,
                average_view_duration_seconds: null,
                average_view_percentage: null,
              },
            }),
            { status: 200 }
          );
        }
        if (url.includes('/analytics/videos/')) {
          return new Response(JSON.stringify({ videos: [] }), { status: 200 });
        }
        if (url.includes('/analytics/insights/')) {
          return new Response(JSON.stringify({ insights: [] }), { status: 200 });
        }
        if (url.includes('/analytics/sync-history/')) {
          return new Response(JSON.stringify({ history: [] }), { status: 200 });
        }
        if (url.includes('/analytics/content-comparison/')) {
          return new Response(JSON.stringify({ by_format: {}, by_language: {} }), { status: 200 });
        }
        if (url.includes('/providers/health/history/')) {
          return new Response(JSON.stringify({ history: [] }), { status: 200 });
        }
        if (url.includes('/providers/health/')) {
          return new Response(
            JSON.stringify({
              overall_status: 'DEGRADED',
              summary: {
                total: 1,
                healthy: 1,
                degraded: 0,
                unavailable: 0,
                not_configured: 0,
                authentication_error: 0,
                quota_exhausted: 0,
                unknown: 0,
              },
              providers: [
                {
                  provider_id: 'database',
                  provider_name: 'Database (SQLite / PostgreSQL)',
                  category: 'infrastructure',
                  status: 'HEALTHY',
                  is_configured: true,
                  is_reachable: true,
                  is_authenticated: null,
                  last_successful_check: new Date().toISOString(),
                  last_attempted_check: new Date().toISOString(),
                  latency_ms: 1.5,
                  error_message: '',
                  check_type: 'LIVE',
                  remediation: '',
                  metadata: {},
                },
              ],
              checked_at: new Date().toISOString(),
            }),
            { status: 200 }
          );
        }
        if (url.includes('/projects/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 1,
                  production_id: 'uuid-1234',
                  title: 'Neon Monsoon',
                  language: 'English',
                  target_genre: 'Synthwave',
                  creative_brief: '',
                  current_state: 'IDEA_RESEARCH',
                  previous_state: '',
                  is_autonomous: false,
                  manual_final_approval_required: true,
                  final_approved: false,
                  final_approved_at: null,
                  error_message: '',
                  created_at: new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/song-ideas/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 10,
                  project: 1,
                  song_title: 'Midnight Raindrops',
                  language: 'English',
                  genre: 'Synthwave',
                  emotional_theme: 'Nostalgia',
                  target_audience: 'Night listeners',
                  storyline: 'A neon drive after midnight rain',
                  mood: 'Dreamy',
                  musical_direction: 'Warm analog pads',
                  target_duration_seconds: 185,
                  bpm_recommendation: 96,
                  originality_assessment: 'Original',
                  opportunity_score: 93,
                  rank: 1,
                  is_recommended: true,
                  is_selected: false,
                },
              ],
            }),
            { status: 200 }
          );
        }
        return new Response(
            JSON.stringify({
              metrics: {
                total_projects: 1,
                active_generations: 1,
                completed_productions: 0,
                failed_tasks: 0,
                scheduled_uploads: 0,
                published_videos: 0,
              },
              pipeline_stages: ['IDEA_RESEARCH', 'IDEA_GENERATION'],
              latest_projects: [
                {
                  id: 1,
                  production_id: 'uuid-1234',
                  title: 'Neon Monsoon',
                  language: 'English',
                  target_genre: 'Synthwave',
                  creative_brief: '',
                  current_state: 'IDEA_RESEARCH',
                  previous_state: '',
                  is_autonomous: false,
                  manual_final_approval_required: true,
                  final_approved: false,
                  final_approved_at: null,
                  error_message: '',
                  created_at: new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                },
              ],
              recent_executions: [],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/lyrics-versions/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 5,
                  project: 1,
                  song_idea: 10,
                  parent_version: null,
                  version_number: 1,
                  language: 'English',
                  model_used: 'qwen3:8b',
                  content: 'INTRO\nNeon rain',
                  structured_sections: { INTRO: 'Neon rain' },
                  revision_notes: '',
                  is_approved: true,
                  created_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/validation/')) {
          return new Response(
            JSON.stringify([
              {
                id: 30,
                music_generation: 20,
                file_integrity_ok: true,
                duration_seconds: 2.0,
                sample_rate: 16000,
                channels: 2,
                peak_amplitude_db: -7.9,
                rms_loudness_db: -11.0,
                clipping_detected: false,
                clipping_percentage: 0,
                silence_gaps_detected: false,
                silence_percentage: 0,
                overall_score: 100,
                passed: true,
                warnings: [],
                critical_errors: [],
                duration_assessment: 'ok',
                lyric_verification_status: 'unavailable',
                lyric_transcript: '',
                metrics: {},
                report_file_path: '',
                created_at: new Date().toISOString(),
              },
            ]),
            { status: 200 }
          );
        }
        if (url.includes('/music-generations')) {
          return new Response(
            JSON.stringify([
              {
                id: 20,
                generation_id: 'gen-uuid-1',
                project: 1,
                lyrics_version: 5,
                version_number: 1,
                provider_name: 'lyria',
                model_used: 'lyria-3-pro-preview',
                external_job_id: 'req-1',
                genre: 'Synthwave',
                bpm: 96,
                vocal_style: 'Warm vocal',
                instruments: ['synth'],
                mood: 'Dreamy',
                music_direction: {},
                generation_prompt: 'Prompt',
                target_duration_seconds: 180,
                status: 'COMPLETED',
                attempt_number: 1,
                audio_file_path: 'media/audio/1/gen-uuid-1/original.wav',
                mime_type: 'audio/wav',
                file_size_bytes: 32000,
                duration_seconds: 2.0,
                sample_rate: 16000,
                channels: 2,
                error_message: '',
                is_selected: true,
                is_approved: false,
                force_approved: false,
                approved_by: '',
                approved_at: null,
                approval_notes: '',
                created_at: new Date().toISOString(),
              },
            ]),
            { status: 200 }
          );
        }
        if (url.includes('/audio-comparison/')) {
          return new Response(
            JSON.stringify({
              project_id: 1,
              versions: [
                {
                  generation: {
                    id: 20,
                    generation_id: 'gen-uuid-1',
                    project: 1,
                    lyrics_version: 5,
                    version_number: 1,
                    provider_name: 'lyria',
                    model_used: 'lyria-3-pro-preview',
                    external_job_id: 'req-1',
                    genre: 'Synthwave',
                    bpm: 96,
                    vocal_style: 'Warm vocal',
                    instruments: ['synth'],
                    mood: 'Dreamy',
                    music_direction: {},
                    generation_prompt: 'Prompt',
                    target_duration_seconds: 180,
                    status: 'COMPLETED',
                    attempt_number: 1,
                    audio_file_path: 'media/audio/1/gen-uuid-1/original.wav',
                    mime_type: 'audio/wav',
                    file_size_bytes: 32000,
                    duration_seconds: 2.0,
                    sample_rate: 16000,
                    channels: 2,
                    error_message: '',
                    is_selected: true,
                    is_approved: false,
                    force_approved: false,
                    approved_by: '',
                    approved_at: null,
                    approval_notes: '',
                    created_at: new Date().toISOString(),
                  },
                  latest_validation: {
                    id: 30,
                    music_generation: 20,
                    file_integrity_ok: true,
                    duration_seconds: 2.0,
                    sample_rate: 16000,
                    channels: 2,
                    peak_amplitude_db: -7.9,
                    rms_loudness_db: -11.0,
                    clipping_detected: false,
                    clipping_percentage: 0,
                    silence_gaps_detected: false,
                    silence_percentage: 0,
                    overall_score: 100,
                    passed: true,
                    warnings: [],
                    critical_errors: [],
                    duration_assessment: 'ok',
                    lyric_verification_status: 'unavailable',
                    lyric_transcript: '',
                    metrics: {},
                    report_file_path: '',
                    created_at: new Date().toISOString(),
                  },
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/video-storyboards/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 40,
                  project: 1,
                  music_generation: 20,
                  version_number: 1,
                  aspect_ratio: '16:9',
                  song_analysis: {},
                  visual_direction: {},
                  character_bible: {},
                  reference_assets: [],
                  visual_style: 'Anamorphic noir',
                  total_duration_seconds: 16,
                  is_approved: false,
                  created_at: new Date().toISOString(),
                  scenes: [
                    {
                      id: 41,
                      storyboard: 40,
                      scene_number: 1,
                      scene_title: 'Scene 1 — INTRO',
                      start_time_seconds: 0,
                      end_time_seconds: 8,
                      narrative_purpose: 'Opening',
                      lyrics_section: 'INTRO',
                      emotional_intensity: 'medium',
                      visual_description: 'Rainy street',
                      environment: 'City',
                      camera_movement: 'Dolly',
                      lighting: 'Neon',
                      color_palette: 'Indigo',
                      transition: 'crossfade',
                      video_prompt: 'Prompt',
                      provider_request_id: '',
                      model_used: '',
                      scene_file_path: '',
                      status: 'PENDING',
                      error_message: '',
                      is_approved: false,
                    },
                  ],
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/video-generations')) {
          return new Response(JSON.stringify({ results: [] }), { status: 200 });
        }
        if (url.includes('/thumbnails')) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes('/seo')) {
          return new Response(JSON.stringify([]), { status: 200 });
        }
        if (url.includes('/publishing-preview/')) {
          return new Response(
            JSON.stringify({
              project: { id: 1, title: 'Neon Monsoon' },
              approved_video: null,
              selected_thumbnail: null,
              seo_data: null,
              publishing_jobs: [],
              youtube_connection: {
                connected: false,
                client_secrets_configured: false,
                channel_title: '',
                scopes: [],
                expiry: '',
              },
            }),
            { status: 200 }
          );
        }
        if (url.includes('/analytics/overview/')) {
          return new Response(
            JSON.stringify({
              start_date: '2026-11-01',
              end_date: '2026-12-01',
              record_count: 0,
              integration: {
                integration_status: 'unconfigured',
                connected: false,
                analytics_authorized: false,
              },
              metrics: {
                total_views: null,
                total_watch_time_minutes: null,
                total_likes: null,
                total_comments: null,
                total_shares: null,
                subscribers_gained: null,
                subscribers_lost: null,
                average_view_duration_seconds: null,
                average_view_percentage: null,
              },
            }),
            { status: 200 }
          );
        }
        if (url.includes('/analytics/videos/')) {
          return new Response(JSON.stringify({ videos: [] }), { status: 200 });
        }
        if (url.includes('/analytics/insights/')) {
          return new Response(JSON.stringify({ insights: [] }), { status: 200 });
        }
        if (url.includes('/analytics/sync-history/')) {
          return new Response(JSON.stringify({ history: [] }), { status: 200 });
        }
        if (url.includes('/analytics/content-comparison/')) {
          return new Response(JSON.stringify({ by_format: {}, by_language: {} }), { status: 200 });
        }
        if (url.includes('/providers/health/history/')) {
          return new Response(JSON.stringify({ history: [] }), { status: 200 });
        }
        if (url.includes('/providers/health/')) {
          return new Response(
            JSON.stringify({
              overall_status: 'DEGRADED',
              summary: {
                total: 1,
                healthy: 1,
                degraded: 0,
                unavailable: 0,
                not_configured: 0,
                authentication_error: 0,
                quota_exhausted: 0,
                unknown: 0,
              },
              providers: [
                {
                  provider_id: 'database',
                  provider_name: 'Database (SQLite / PostgreSQL)',
                  category: 'infrastructure',
                  status: 'HEALTHY',
                  is_configured: true,
                  is_reachable: true,
                  is_authenticated: null,
                  last_successful_check: new Date().toISOString(),
                  last_attempted_check: new Date().toISOString(),
                  latency_ms: 1.5,
                  error_message: '',
                  check_type: 'LIVE',
                  remediation: '',
                  metadata: {},
                },
              ],
              checked_at: new Date().toISOString(),
            }),
            { status: 200 }
          );
        }
        if (url.includes('/projects/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 1,
                  production_id: 'uuid-1234',
                  title: 'Neon Monsoon',
                  language: 'English',
                  target_genre: 'Synthwave',
                  creative_brief: '',
                  current_state: 'IDEA_RESEARCH',
                  previous_state: '',
                  is_autonomous: false,
                  manual_final_approval_required: true,
                  final_approved: false,
                  final_approved_at: null,
                  error_message: '',
                  created_at: new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (url.includes('/song-ideas/')) {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 10,
                  project: 1,
                  song_title: 'Midnight Raindrops',
                  language: 'English',
                  genre: 'Synthwave',
                  emotional_theme: 'Nostalgia',
                  target_audience: 'Night listeners',
                  storyline: 'A neon drive after midnight rain',
                  mood: 'Dreamy',
                  musical_direction: 'Warm analog pads',
                  target_duration_seconds: 185,
                  bpm_recommendation: 96,
                  originality_assessment: 'Original',
                  opportunity_score: 93,
                  rank: 1,
                  is_recommended: true,
                  is_selected: false,
                },
              ],
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            database: { status: 'online', engine: 'sqlite3' },
            redis: { status: 'offline' },
            celery: { status: 'offline', workers: [] },
            ollama: { status: 'offline', base_url: 'http://127.0.0.1:11434', configured_model: 'qwen3:8b', model_available: false, available_models: [] },
            gemini: { status: 'configured', configured_model: 'gemini-2.5-flash', api_key_present: true },
          }),
          { status: 200 }
        );
      })
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('renders the dashboard title, navigation, and project pipeline card', async () => {
    render(<App />);
    expect(screen.getAllByText(/Midnight Echo/i).length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(screen.getAllByText('Neon Monsoon').length).toBeGreaterThan(0);
    });
    expect(screen.getByText('Agent Monitor')).toBeInTheDocument();
    expect(screen.getByText('Lyrics Studio')).toBeInTheDocument();
  });

  it('navigates to Song Ideas and displays ranked concepts from API', async () => {
    render(<App />);
    fireEvent.click(screen.getByText('Song Ideas'));
    await waitFor(() => {
      expect(screen.getByText('Midnight Raindrops')).toBeInTheDocument();
    });
    expect(screen.getByText('93/100')).toBeInTheDocument();
  });

  it('navigates to Music Production and Audio Validation pages', async () => {
    render(<App />);
    fireEvent.click(screen.getByText('Music Production'));
    await waitFor(() => {
      expect(screen.getByText('Production Parameters & Direction')).toBeInTheDocument();
    });
    expect(screen.getByText('Validation: 100/100')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Audio Validation'));
    await waitFor(() => {
      expect(screen.getByText('100/100')).toBeInTheDocument();
    });
    expect(screen.getByText('Approve for Video Production')).toBeInTheDocument();
  });

  it('navigates to Video Production and renders storyboard scenes', async () => {
    render(<App />);
    fireEvent.click(screen.getByText('Video Production'));
    await waitFor(() => {
      expect(screen.getByText('Scene 1 — INTRO')).toBeInTheDocument();
    });
    expect(screen.getByText('Generate Scenes (Veo)')).toBeInTheDocument();
  });

  it('navigates to Thumbnail Studio, SEO Studio, and Publishing Calendar', async () => {
    render(<App />);
    fireEvent.click(screen.getByText('Thumbnail Studio'));
    await waitFor(() => {
      expect(screen.getByText('Generate Thumbnails')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('SEO Studio'));
    await waitFor(() => {
      expect(screen.getByText('Generate SEO')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('Publishing Calendar'));
    await waitFor(() => {
      expect(screen.getByText('Connect YouTube Channel')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('YouTube Analytics'));
    await waitFor(() => {
      expect(screen.getByText('Sync Analytics')).toBeInTheDocument();
    });
    expect(screen.getByText('Authorize Analytics Scope')).toBeInTheDocument();
  });

  it('navigates to Provider Health Center and renders live provider status', async () => {
    render(<App />);
    fireEvent.click(screen.getByText('Provider Health'));
    await waitFor(() => {
      expect(screen.getByText('Database (SQLite / PostgreSQL)')).toBeInTheDocument();
    });
    expect(screen.getByText('Run All Checks')).toBeInTheDocument();
    expect(screen.getByText(/Check: LIVE/)).toBeInTheDocument();
  });

  it('renders Production Command Center metrics, approvals, and asset availability', async () => {
    render(<App />);
    await waitFor(() => {
      expect(screen.getAllByText('Neon Monsoon').length).toBeGreaterThan(0);
    });
    expect(screen.getByText('Approval Center')).toBeInTheDocument();
    expect(screen.getByText('System & Provider Health')).toBeInTheDocument();
    expect(screen.getByText('Open Health Center')).toBeInTheDocument();
  });

  it('navigates to Monitoring Center and renders incidents, reliability metrics, and recovery controls', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<App />);
    fireEvent.click(screen.getByText('Monitoring'));
    await waitFor(() => {
      expect(screen.getByText('Monitoring & Reliability Center')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText('Music generation timeout')).toBeInTheDocument();
    });
    expect(screen.getAllByText('50%').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText('Retry Stage'));
    await waitFor(() => {
      expect(screen.getByText(/Retry succeeded for Neon Monsoon/)).toBeInTheDocument();
    });
  });

  it('displays explicit HTTP 403 permission error when Monitoring recovery is unauthorized', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const origFetch = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).includes('/monitoring/projects/1/retry/')) {
          return new Response(JSON.stringify({}), { status: 403 });
        }
        return origFetch(input, init);
      })
    );
    render(<App />);
    fireEvent.click(screen.getByText('Monitoring'));
    await waitFor(() => {
      expect(screen.getByText('Music generation timeout')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByText('Retry Stage'));
    await waitFor(() => {
      expect(screen.getByText(/Permission denied \(HTTP 403\)/)).toBeInTheDocument();
    });
  });

  it('handles empty Command Center state and API errors gracefully', async () => {
    const origFetch = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).includes('/command-center/projects/')) {
          return new Response(JSON.stringify({ total: 0, page: 1, page_size: 20, results: [] }), { status: 200 });
        }
        return origFetch(input, init);
      })
    );
    render(<App />);
    await waitFor(() => {
      expect(screen.getByText(/No production projects match the current filter\./)).toBeInTheDocument();
    });
  });
});
