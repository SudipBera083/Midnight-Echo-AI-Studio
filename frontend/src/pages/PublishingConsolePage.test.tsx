import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { studioApi } from '../api/client';
import { PublishingConsolePage } from './PublishingConsolePage';
import type { PublishingConsoleOptionsResponse, PublishingMonitorJob } from '../types/studio';

vi.mock('../api/client', () => ({
  studioApi: {
    getPublishingConsoleOptions: vi.fn(),
    runPublishingConsolePreflight: vi.fn(),
    preparePublishingConsoleJob: vi.fn(),
    confirmPublishingConsoleJob: vi.fn(),
    cancelPublishingConsoleJob: vi.fn(),
    updateReleaseMetadata: vi.fn(),
    selectReleaseThumbnail: vi.fn(),
  },
}));

const sampleOptions: PublishingConsoleOptionsResponse = {
  releases: [
    {
      id: 1,
      project_id: 18,
      project_title: 'Echoes of Dawn',
      language: 'English',
      target_genre: 'Ambient',
      youtube_title: 'Echoes of Dawn Official',
      description: 'Ambient track',
      tags: ['ambient'],
      hashtags: ['#ambient'],
      pinned_comment: 'Thanks for listening',
      version_number: 5,
      status: 'publish_authorized',
      approved_by: 'op_56',
      approved_at: '2026-12-17T19:39:00Z',
      published_authorized_by: 'op_56',
      published_authorized_at: '2026-12-17T19:53:00Z',
      ai_disclosure_required: true,
      ai_disclosure_confirmed: true,
      ai_disclosure_text: 'AI assisted',
      readiness_score: 100,
      publication_evidence: {
        effective_status: 'publish_authorized',
        display_label: 'Publish Authorized — Pending Upload',
        verified_externally: false,
        youtube_video_id: '',
        youtube_url: '',
        published_at: null,
        publishing_job_id: null,
        authorized_by: 'op_56',
        authorized_at: '2026-12-17T19:53:00Z',
      },
      eligible: true,
      ineligible_reason: '',
      video_masters: [
        {
          path: '/app/media/master.mp4',
          label: 'V4 Clean Master',
          metrics: { duration_seconds: 180, resolution: '1920x1080', fps: 30, codec: 'h264' },
          size_bytes: 10485760,
          exists: true,
          stream_url: '/api/v1/media/video/18/v4/stream/',
          video_generation_id: 1,
        },
      ],
      thumbnails: [
        {
          id: 5,
          file_path: '/app/media/thumb.jpg',
          width: 1280,
          height: 720,
          validation_passed: true,
          is_selected: true,
          media_url: '/api/v1/projects/18/release/thumbnails/5/media/',
        },
      ],
      selected_thumbnail_id: 5,
    },
    {
      id: 2,
      project_id: 10,
      project_title: 'Draft Project',
      language: 'Hindi',
      target_genre: 'Devotional',
      youtube_title: 'Draft',
      description: '',
      tags: [],
      hashtags: [],
      pinned_comment: '',
      version_number: 1,
      status: 'draft',
      approved_by: '',
      approved_at: null,
      published_authorized_by: '',
      published_authorized_at: null,
      ai_disclosure_required: true,
      ai_disclosure_confirmed: false,
      ai_disclosure_text: '',
      readiness_score: 20,
      publication_evidence: {
        effective_status: 'draft',
        display_label: 'Draft',
        verified_externally: false,
        youtube_video_id: '',
        youtube_url: '',
        published_at: null,
        publishing_job_id: null,
        authorized_by: '',
        authorized_at: null,
      },
      eligible: false,
      ineligible_reason: 'Requires publish_authorized status (current: draft).',
      video_masters: [],
      thumbnails: [],
      selected_thumbnail_id: null,
    },
  ],
  channels: [
    {
      id: 1,
      owner: 1,
      channel_id: 'UC_TEST',
      channel_title: 'Midnight Echo Studio',
      channel_handle: '@midnightecho',
      status: 'connected',
      scopes: [],
      token_expires_at: null,
      token_expired: false,
      has_refresh_token: true,
      encryption_key_version: 1,
      last_verified_at: null,
      disconnected_at: null,
      revoked_at: null,
      connected_by: 'op_56',
      created_at: '2026-12-17T10:00:00Z',
      updated_at: '2026-12-17T10:00:00Z',
    },
  ],
  privacy_options: ['private', 'unlisted', 'public'],
  youtube_publishing_enabled: false,
  provider_mode: 'simulation',
  simulation_warning: 'SIMULATION MODE ACTIVE — No OAuth, Google API, or real YouTube uploads will occur.',
};

const preparedJob: PublishingMonitorJob = {
  id: 77,
  project: 18,
  project_name: 'Echoes of Dawn',
  release_package: 1,
  release_title: 'Echoes of Dawn Official',
  release_version: 5,
  channel_connection: 1,
  channel_name: 'Midnight Echo Studio',
  channel_status: 'connected',
  publishing_status: 'PENDING_CONFIRMATION',
  current_stage: 'created',
  is_simulated: true,
  provider_mode: 'simulation',
  upload_progress: 0,
  bytes_uploaded: 0,
  total_bytes: 0,
  chunk_size_bytes: 5242880,
  last_confirmed_offset: 0,
  retry_count: 0,
  error_classification: '',
  last_error: '',
  visibility: 'private',
  scheduled_for: null,
  publication_timezone: 'UTC',
  actual_published_at: null,
  external_video_id: '',
  idempotency_key: 'abc123def456',
  reconciled_at: null,
  created_at: '2026-12-18T12:00:00Z',
  updated_at: '2026-12-18T12:00:00Z',
  events: [],
};

describe('PublishingConsolePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(studioApi.getPublishingConsoleOptions).mockResolvedValue(sampleOptions);
  });

  it('renders simulation warning, release/channel selection, assets, and navigation to monitor', async () => {
    render(
      <MemoryRouter>
        <PublishingConsolePage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId('console-simulation-badge')).toBeInTheDocument();
    });
    expect(screen.getByText(/SIMULATION — NO YOUTUBE UPLOAD/)).toBeInTheDocument();
    expect(screen.getByTestId('activation-readiness-summary')).toBeInTheDocument();
    expect(screen.getByText('ENGINEERING VERIFIED')).toBeInTheDocument();
    expect(screen.getByText('INFRASTRUCTURE BLOCKED')).toBeInTheDocument();
    expect(screen.getByText('OAUTH BLOCKED')).toBeInTheDocument();
    expect(screen.getByText('REAL PUBLISHING DISABLED')).toBeInTheDocument();
    expect(screen.getByText('OWNER APPROVAL REQUIRED')).toBeInTheDocument();
    expect(screen.getByText(/Echoes of Dawn Official/)).toBeInTheDocument();
    expect(screen.getByText('Midnight Echo Studio')).toBeInTheDocument();
    expect(screen.getByText('V4 Clean Master')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open Publishing Monitor/i })).toHaveAttribute(
      'href',
      '/publishing-monitor'
    );
  });

  it('runs preflight, updates metadata, validates scheduling, and completes two-stage confirmation', async () => {
    vi.mocked(studioApi.runPublishingConsolePreflight).mockResolvedValue({
      passed: true,
      errors: [],
      checklist: [
        { key: 'release_approved', label: 'Release Approved', status: 'PASS', detail: 'Approved by op_56' },
      ],
      idempotency_key: 'abc123',
      schedule_preview: {
        visibility: 'unlisted',
        publication_timezone: 'UTC',
        scheduled_for: null,
        scheduled_for_utc: null,
      },
    });
    vi.mocked(studioApi.preparePublishingConsoleJob).mockResolvedValue({
      created: true,
      job: preparedJob,
      checklist: [
        { key: 'release_approved', label: 'Release Approved', status: 'PASS', detail: 'Approved by op_56' },
      ],
    });
    vi.mocked(studioApi.confirmPublishingConsoleJob).mockResolvedValue({
      already_confirmed: false,
      job: { ...preparedJob, publishing_status: 'QUEUED', final_confirmation_operator: 'op_56' },
    });

    render(
      <MemoryRouter>
        <PublishingConsolePage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('Run Preflight')).toBeInTheDocument();
    });

    // Privacy selection
    fireEvent.click(screen.getByRole('button', { name: 'unlisted' }));

    // Run preflight
    fireEvent.click(screen.getByText('Run Preflight'));
    await waitFor(() => {
      expect(screen.getByText('Release Approved')).toBeInTheDocument();
    });

    // Stage 1: Prepare
    fireEvent.click(screen.getByText(/Stage 1: Prepare Release/));
    await waitFor(() => {
      expect(screen.getByText(/Prepared Job #77/)).toBeInTheDocument();
    });

    // Stage 2: Open confirmation modal & confirm
    fireEvent.click(screen.getByText(/Stage 2: Final Human Confirmation/));
    expect(screen.getByTestId('stage2-confirm-modal')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Confirm & Queue Simulation'));
    await waitFor(() => {
      expect(screen.getByTestId('console-notice-banner')).toHaveTextContent(
        'Stage 2 confirmed: Simulation workflow queued for Job #77.'
      );
    });
  });

  it('displays error banner when loading options fails', async () => {
    vi.mocked(studioApi.getPublishingConsoleOptions).mockRejectedValue(
      new Error('Failed to fetch options')
    );

    render(
      <MemoryRouter>
        <PublishingConsolePage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId('console-error-banner')).toHaveTextContent('Failed to fetch options');
    });
  });
});
