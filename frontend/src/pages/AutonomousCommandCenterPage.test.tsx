import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AutonomousCommandCenterPage } from './AutonomousCommandCenterPage';
import { studioApi } from '../api/client';

vi.mock('../api/client', () => ({
  studioApi: {
    listProjects: vi.fn(),
    getDesktopAgentStatus: vi.fn(),
    listProjectDesktopJobs: vi.fn(),
    createProject: vi.fn(),
    createDesktopJob: vi.fn(),
    getDesktopJobAudioInfo: vi.fn(),
    getDesktopJobAudioPreviewUrl: vi.fn((id: number) => `/api/v1/desktop-jobs/${id}/audio-preview/`),
    resumeDesktopJobFromLogin: vi.fn(),
    pauseDesktopJobForHuman: vi.fn(),
    submitDesktopJobFeedback: vi.fn(),
    approveDesktopJobTrack: vi.fn(),
    uploadDesktopJobFallbackAudio: vi.fn(),
  },
}));

const mockedApi = vi.mocked(studioApi);

const baseProject = {
  id: 99,
  production_id: 'proj-99',
  title: 'Temp Song Project',
  language: 'Hindi',
  target_genre: 'Cinematic Devotional',
  creative_brief: 'Serene devotional song',
  current_state: 'IDEA_RESEARCH',
  previous_state: '',
  is_autonomous: true,
  manual_final_approval_required: true,
  is_paused: false,
  is_cancelled: false,
  current_stage_attempt: 1,
  error_message: '',
  metadata: {},
  final_approved: false,
  final_approved_at: null,
  created_at: '2026-12-14T10:00:00Z',
  updated_at: '2026-12-14T10:00:00Z',
};

describe('AutonomousCommandCenterPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.listProjects.mockResolvedValue([baseProject]);
    mockedApi.getDesktopAgentStatus.mockResolvedValue({
      online: true,
      agent_name: 'win-agent-1',
      browser_connected: false,
      browser_status: 'disconnected',
      last_heartbeat: '2026-12-14T10:05:00Z',
      current_job_id: null,
      current_step: 'idle',
      active_job: null,
    });
    mockedApi.listProjectDesktopJobs.mockResolvedValue([]);
  });

  it('renders browser offline state and submits a FULL_SONG_LOOP job', async () => {
    const createdJob = {
      id: 101,
      job_uuid: 'uuid-101',
      project: 99,
      job_type: 'FULL_SONG_LOOP' as const,
      status: 'QUEUED' as const,
      current_step: 'queued',
      input_payload: { song_title: 'Echoes of Dawn', song_idea: 'Sunrise devotional' },
      chatgpt_project_url: '',
      gemini_url: '',
      retrieved_lyrics: '',
      retrieved_prompt: '',
      downloaded_file_path: '',
      imported_asset_id: '',
      attempt_count: 0,
      error_message: '',
      action_log: [],
      screenshot_paths: [],
      claimed_by: '',
      heartbeat_at: null,
      created_at: '2026-12-14T10:06:00Z',
      updated_at: '2026-12-14T10:06:00Z',
    };
    mockedApi.createDesktopJob.mockResolvedValue(createdJob);

    render(
      <MemoryRouter>
        <AutonomousCommandCenterPage />
      </MemoryRouter>
    );

    await waitFor(() => expect(screen.getByText(/Agent: Online/i)).toBeInTheDocument());
    expect(screen.getByText(/Browser: Disconnected/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Song Title/i), {
      target: { value: 'Echoes of Dawn' },
    });
    fireEvent.change(screen.getByLabelText(/Song Idea \/ Concept/i), {
      target: { value: 'Sunrise devotional' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Launch Full Song Automation/i }));

    await waitFor(() => expect(mockedApi.createDesktopJob).toHaveBeenCalledTimes(1));
    expect(mockedApi.createDesktopJob).toHaveBeenCalledWith(
      99,
      expect.objectContaining({
        job_type: 'FULL_SONG_LOOP',
        input_payload: expect.objectContaining({
          song_title: 'Echoes of Dawn',
          song_idea: 'Sunrise devotional',
        }),
      })
    );
  });

  it('displays ChatGPT output, audio review, explicit approval, and revision feedback targets', async () => {
    const waitingJob = {
      id: 202,
      job_uuid: 'uuid-202',
      project: 99,
      job_type: 'FULL_SONG_LOOP' as const,
      status: 'WAITING_FOR_HUMAN_FEEDBACK' as const,
      current_step: 'WAIT_USER_APPROVAL',
      input_payload: { song_title: 'Midnight Echo', song_idea: 'Moonlight' },
      chatgpt_project_url: 'https://chatgpt.com/g/example',
      gemini_url: 'https://gemini.google.com/app',
      retrieved_lyrics: '[Verse 1]\nMoonlight over calm waters',
      retrieved_prompt: '72 BPM ambient bansuri, warm pads',
      downloaded_file_path: '/media/downloads/track.wav',
      imported_asset_id: '',
      attempt_count: 1,
      error_message: '',
      action_log: [],
      screenshot_paths: [],
      claimed_by: 'win-agent-1',
      heartbeat_at: '2026-12-14T10:10:00Z',
      created_at: '2026-12-14T10:00:00Z',
      updated_at: '2026-12-14T10:10:00Z',
    };
    mockedApi.listProjectDesktopJobs.mockResolvedValue([waitingJob]);
    mockedApi.getDesktopJobAudioInfo.mockResolvedValue({
      exists: true,
      valid: true,
      filename: 'track.wav',
      size_bytes: 176444,
      mime_type: 'audio/wav',
      duration_seconds: 12.5,
      sample_rate: 44100,
      channels: 2,
      validation_passed: true,
      is_approved: false,
      error: '',
    });
    mockedApi.approveDesktopJobTrack.mockResolvedValue({
      job: { ...waitingJob, status: 'COMPLETED', current_step: 'explicitly_approved' },
      music_generation_id: 55,
      lyrics_version_id: 44,
      validation_passed: true,
      ready_for_video_production: true,
      video_production_started: false,
      imported_assets: [],
    });

    render(
      <MemoryRouter>
        <AutonomousCommandCenterPage />
      </MemoryRouter>
    );

    await waitFor(() =>
      expect(screen.getByText(/Moonlight over calm waters/i)).toBeInTheDocument()
    );
    expect(screen.getByText(/72 BPM ambient bansuri/i)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText(/Validated Audio Ready/i)).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole('button', { name: /^Approve Track$/i }));

    await waitFor(() => expect(mockedApi.approveDesktopJobTrack).toHaveBeenCalledWith(202, { approval_notes: '' }));
    expect(screen.getByText(/Registered MusicGeneration #55/i)).toBeInTheDocument();
    expect(screen.getByText(/not auto-started/i)).toBeInTheDocument();
  });

  it('submits revision feedback with target areas and prevents duplicate queued revision', async () => {
    const waitingJob = {
      id: 303,
      job_uuid: 'uuid-303',
      project: 99,
      job_type: 'FULL_SONG_LOOP' as const,
      status: 'WAITING_FOR_HUMAN_FEEDBACK' as const,
      current_step: 'WAIT_USER_APPROVAL',
      input_payload: { song_title: 'Test', song_idea: 'Idea' },
      chatgpt_project_url: '',
      gemini_url: '',
      retrieved_lyrics: 'Lyrics v1',
      retrieved_prompt: 'Prompt v1',
      downloaded_file_path: '',
      imported_asset_id: '',
      attempt_count: 1,
      error_message: '',
      action_log: [],
      screenshot_paths: [],
      claimed_by: 'win-agent-1',
      heartbeat_at: '2026-12-14T10:10:00Z',
      created_at: '2026-12-14T10:00:00Z',
      updated_at: '2026-12-14T10:10:00Z',
    };
    mockedApi.listProjectDesktopJobs.mockResolvedValue([waitingJob]);
    mockedApi.submitDesktopJobFeedback.mockResolvedValue({
      job: { ...waitingJob, status: 'COMPLETED' },
      revision_job: {
        ...waitingJob,
        id: 304,
        job_type: 'CHATGPT_REVISION',
        status: 'QUEUED',
        current_step: 'queued_revision',
      },
      imported_assets: [],
    });

    render(
      <MemoryRouter>
        <AutonomousCommandCenterPage />
      </MemoryRouter>
    );

    await waitFor(() => expect(screen.getByText(/Lyrics v1/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Vocal performance' }));
    fireEvent.change(screen.getByLabelText(/Revision Instructions/i), {
      target: { value: 'Make vocals warmer and add bansuri' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Request Revision/i }));

    await waitFor(() =>
      expect(mockedApi.submitDesktopJobFeedback).toHaveBeenCalledWith(
        303,
        expect.objectContaining({
          action: 'revise',
          feedback: 'Make vocals warmer and add bansuri',
          target_areas: expect.arrayContaining(['Vocal performance']),
        })
      )
    );
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Revision Already Queued/i })).toBeDisabled()
    );
  });
});
