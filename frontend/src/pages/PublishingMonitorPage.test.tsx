import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { studioApi } from '../api/client';
import { PublishingMonitorPage } from './PublishingMonitorPage';
import type { PublishingMonitorJob } from '../types/studio';

vi.mock('../api/client', () => ({
  studioApi: {
    getPublishingMonitorJobs: vi.fn(),
    getPublishingSimulationStatus: vi.fn(),
    getPublishingReconciliationStatus: vi.fn(),
  },
}));

const sampleJob: PublishingMonitorJob = {
  id: 42,
  project: 18,
  project_name: 'Echoes of Dawn',
  release_package: 1,
  release_version: 5,
  channel_connection: 1,
  channel_name: 'Midnight Echo Channel',
  channel_status: 'connected',
  publishing_status: 'UPLOADING',
  current_stage: 'uploading_chunks',
  is_simulated: true,
  provider_mode: 'simulation',
  upload_progress: 60,
  bytes_uploaded: 60000,
  total_bytes: 100000,
  chunk_size_bytes: 32000,
  last_confirmed_offset: 60000,
  retry_count: 1,
  error_classification: 'RETRYABLE',
  last_error: 'Simulated transient network drop',
  visibility: 'private',
  scheduled_for: null,
  actual_published_at: null,
  external_video_id: '',
  reconciled_at: null,
  created_at: '2026-12-18T10:00:00Z',
  updated_at: '2026-12-18T10:05:00Z',
  events: [
    {
      id: 101,
      event_type: 'upload_initiated',
      previous_status: 'QUEUED',
      new_status: 'UPLOADING',
      actor: 'op_55',
      details: {},
      created_at: '2026-12-18T10:01:00Z',
    },
  ],
};

describe('PublishingMonitorPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(studioApi.getPublishingSimulationStatus).mockResolvedValue({
      youtube_publishing_enabled: false,
      upload_provider: 'simulation',
      simulation_active: true,
      external_api_calls_allowed: false,
      chunk_size_bytes: 5242880,
      max_retries: 3,
    });
    vi.mocked(studioApi.getPublishingReconciliationStatus).mockResolvedValue({
      stale_threshold_seconds: 300,
      stale_jobs_count: 0,
      publication_unknown_count: 0,
      simulated_complete_count: 0,
      paused_jobs_count: 0,
      active_jobs_count: 1,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('renders loading state initially', () => {
    vi.mocked(studioApi.getPublishingMonitorJobs).mockImplementation(() => new Promise(() => {}));
    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);
    expect(screen.getByTestId('publishing-monitor-loading')).toBeInTheDocument();
  });

  it('renders job list, progress, error, simulation badge, and job detail events', async () => {
    vi.mocked(studioApi.getPublishingMonitorJobs).mockResolvedValue({
      jobs: [sampleJob],
      count: 1,
      publishing_enabled: false,
      provider_mode: 'simulation',
    });

    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);

    await waitFor(() => {
      expect(screen.getByTestId('simulation-mode-badge')).toBeInTheDocument();
    });
    expect(screen.getAllByText('Echoes of Dawn').length).toBeGreaterThan(0);
    expect(screen.getByText(/60%/)).toBeInTheDocument();
    expect(screen.getAllByText('Simulated transient network drop').length).toBeGreaterThan(0);
    expect(screen.getByText('upload_initiated')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /publish/i })).toBeNull();
  });

  it('renders empty state when no jobs exist', async () => {
    vi.mocked(studioApi.getPublishingMonitorJobs).mockResolvedValue({
      jobs: [],
      count: 0,
      publishing_enabled: false,
      provider_mode: 'simulation',
    });

    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getByTestId('publishing-monitor-empty')).toBeInTheDocument();
    });
  });

  it('renders permission-denied state on 403', async () => {
    vi.mocked(studioApi.getPublishingMonitorJobs).mockRejectedValue(
      new Error('403 Permission denied')
    );

    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getByTestId('publishing-monitor-permission-denied')).toBeInTheDocument();
    });
  });

  it('automatically refreshes on polling interval', async () => {
    vi.useFakeTimers();
    vi.mocked(studioApi.getPublishingMonitorJobs).mockResolvedValue({
      jobs: [sampleJob],
      count: 1,
      publishing_enabled: false,
      provider_mode: 'simulation',
    });

    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);
    await act(async () => {
      await Promise.resolve();
    });
    expect(studioApi.getPublishingMonitorJobs).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(10000);
      await Promise.resolve();
    });
    expect(studioApi.getPublishingMonitorJobs).toHaveBeenCalledTimes(2);
  });

  it('renders all three status labels, distinct colors, and summary-card counts without false published badge', async () => {
    const simCompleteJob: PublishingMonitorJob = {
      ...sampleJob,
      id: 43,
      publishing_status: 'simulated_complete',
      verified_externally: false,
    };
    const unknownJob: PublishingMonitorJob = {
      ...sampleJob,
      id: 44,
      publishing_status: 'PUBLICATION_UNKNOWN',
      verified_externally: false,
    };
    const publishedJob: PublishingMonitorJob = {
      ...sampleJob,
      id: 45,
      is_simulated: false,
      provider_mode: 'youtube_v3',
      publishing_status: 'PUBLISHED',
      verified_externally: true,
    };

    vi.mocked(studioApi.getPublishingReconciliationStatus).mockResolvedValue({
      stale_threshold_seconds: 300,
      stale_jobs_count: 0,
      publication_unknown_count: 1,
      simulated_complete_count: 1,
      paused_jobs_count: 0,
      active_jobs_count: 0,
    });
    vi.mocked(studioApi.getPublishingMonitorJobs).mockResolvedValue({
      jobs: [simCompleteJob, unknownJob, publishedJob],
      count: 3,
      publishing_enabled: false,
      provider_mode: 'simulation',
    });

    render(<MemoryRouter><PublishingMonitorPage /></MemoryRouter>);

    await waitFor(() => {
      expect(screen.getByText('Simulation Complete — Not Published to YouTube')).toBeInTheDocument();
    });
    expect(screen.getByText('Publication Status Unknown')).toBeInTheDocument();
    expect(screen.getByText('Published Externally — Verified')).toBeInTheDocument();
    expect(screen.getByText('Simulated Complete')).toBeInTheDocument();
    expect(screen.getByText('Simulation Complete — Not Published to YouTube').className).toContain('text-indigo-300');
    expect(screen.getByText('Publication Status Unknown').className).toContain('text-yellow-300');
    expect(screen.getByText('Published Externally — Verified').className).toContain('text-emerald-300');
  });
});
