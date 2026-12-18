import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { OverviewPage } from './OverviewPage';
import { studioApi } from '../api/client';

vi.mock('../api/client', () => ({
  studioApi: {
    getCommandCenterSummary: vi.fn(),
    getCommandCenterProjects: vi.fn(),
    getCommandCenterApprovals: vi.fn(),
    getCommandCenterActivity: vi.fn(),
    getHealth: vi.fn(),
    getProvidersHealth: vi.fn(),
    getDesktopAgentStatus: vi.fn(),
    getMediaLibrary: vi.fn(),
    createProject: vi.fn(),
  },
}));

describe('OverviewPage (Command Center Dashboard)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(studioApi.getCommandCenterSummary).mockResolvedValue({
      executive: {
        total_projects: 5,
        active_projects: 2,
        completed_projects: 1,
        failed_projects: 0,
        waiting_for_user_projects: 1,
        paused_projects: 0,
        songs_generated: 4,
        audio_validations_completed: 4,
        videos_generated: 3,
        thumbnails_generated: 2,
        scheduled_uploads: 0,
        published_videos: 1,
        approved_releases: 1,
        pending_release_approvals: 1,
        failed_blocked_jobs: 0,
      },
      publishing: {
        draft_videos: 1,
        approved_videos: 1,
        scheduled_videos: 0,
        published_videos: 1,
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
        total: 3,
        healthy: 0,
        degraded: 0,
        unavailable: 0,
        not_configured: 3,
        last_checked_at: null,
        overall_status: 'NOT_CONFIGURED',
      },
      pipeline_stages: [],
    });
    vi.mocked(studioApi.getCommandCenterProjects).mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      results: [
        {
          id: 18,
          production_id: 'ME-18',
          title: 'Echoes of Dawn',
          language: 'English',
          target_genre: 'Ambient Acoustic',
          creative_brief: '',
          current_state: 'VIDEO_STORYBOARD',
          previous_state: 'AUDIO_VALIDATION',
          is_autonomous: false,
          manual_final_approval_required: true,
          final_approved: false,
          final_approved_at: null,
          error_message: '',
          created_at: '2026-12-18T00:00:00Z',
          updated_at: '2026-12-18T00:00:00Z',
          progress_percent: 55,
          publishing_status: 'Draft',
          last_activity_at: '2026-12-18T00:00:00Z',
          stage_details: {},
        },
      ],
    });
    vi.mocked(studioApi.getCommandCenterApprovals).mockResolvedValue({
      total_pending: 1,
      lyrics_awaiting_approval: [],
      music_awaiting_approval: [],
      video_awaiting_approval: [],
      thumbnails_awaiting_selection: [],
      seo_awaiting_approval: [],
      publishing_awaiting_approval: [],
      projects_waiting_for_user: [],
      releases_awaiting_approval: [
        {
          id: 1,
          project_id: 18,
          project_title: 'Echoes of Dawn',
          readiness_score: 100,
          youtube_title: 'Echoes of Dawn',
        },
      ],
    });
    vi.mocked(studioApi.getCommandCenterActivity).mockResolvedValue([]);
    vi.mocked(studioApi.getHealth).mockResolvedValue({
      database: { status: 'ok' },
      redis: { status: 'ok' },
      celery: { status: 'ok', workers: ['celery@staging'] },
      ollama: { status: 'not_configured', base_url: '', configured_model: '', model_available: false, available_models: [] },
      gemini: { status: 'not_configured', configured_model: '', api_key_present: false },
    });
    vi.mocked(studioApi.getProvidersHealth).mockResolvedValue({
      overall_status: 'NOT_CONFIGURED',
      checked_at: '2026-12-18T00:00:00Z',
      summary: {
        total: 3,
        healthy: 0,
        degraded: 0,
        unavailable: 0,
        not_configured: 3,
        authentication_error: 0,
        quota_exhausted: 0,
        unknown: 0,
      },
      providers: [],
    });
    vi.mocked(studioApi.getDesktopAgentStatus).mockResolvedValue({
      online: false,
      agent_name: 'local-agent',
      browser_connected: false,
      browser_status: 'disconnected',
      last_heartbeat: null,
      current_job_id: null,
      current_step: '',
      active_job: null,
    });
    vi.mocked(studioApi.getMediaLibrary).mockResolvedValue({ total: 0, items: [] });
  });

  it('renders KPI cards, 9-stage pipeline, Human Action Center, and accurate health states', async () => {
    render(
      <MemoryRouter>
        <OverviewPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Production Command Center/i })).toBeInTheDocument();
      expect(screen.getByText('Total Projects')).toBeInTheDocument();
      expect(screen.getByText('Approved Releases')).toBeInTheDocument();
      expect(screen.getByText('IDEA & RESEARCH')).toBeInTheDocument();
      expect(screen.getByText('HUMAN APPROVAL')).toBeInTheDocument();
      expect(screen.getByText('Approve YouTube Release Package')).toBeInTheDocument();
      expect(screen.getByText('Not configured')).toBeInTheDocument();
      expect(screen.getAllByText('Healthy').length).toBeGreaterThanOrEqual(3);
    });
  });

  it('displays error banner when command center API fails', async () => {
    vi.mocked(studioApi.getCommandCenterSummary).mockRejectedValue(new Error('Network offline'));

    render(
      <MemoryRouter>
        <OverviewPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Network offline');
    });
  });
});
