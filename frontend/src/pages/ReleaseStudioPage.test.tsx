import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { ReleaseStudioPage } from './ReleaseStudioPage';
import { studioApi } from '../api/client';
import type { ProductionProject, YouTubeReleasePackage } from '../types/studio';

vi.mock('../api/client', () => ({
  studioApi: {
    listProjects: vi.fn(),
    getReleasePackage: vi.fn(),
    createReleasePackage: vi.fn(),
    updateReleaseMetadata: vi.fn(),
    generateReleaseCreative: vi.fn(),
    refreshReleaseAssets: vi.fn(),
    generateReleaseThumbnail: vi.fn(),
    selectReleaseThumbnail: vi.fn(),
    confirmReleaseDisclosure: vi.fn(),
    transitionReleaseStatus: vi.fn(),
    authorizeReleasePublish: vi.fn(),
    getYouTubeChannels: vi.fn().mockResolvedValue({
      channels: [],
      oauth_configured: false,
      required_scopes: [],
      publishing_enabled: false,
    }),
  },
}));

const MOCK_PROJECT: ProductionProject = {
  id: 18,
  production_id: 'ME-18',
  title: 'Echoes of Dawn',
  language: 'English',
  target_genre: 'Cinematic Atmospheric',
  creative_brief: 'Sunrise journey',
  current_state: 'VIDEO_GENERATION',
  previous_state: 'AUDIO_VALIDATION',
  is_autonomous: false,
  manual_final_approval_required: true,
  final_approved: false,
  final_approved_at: null,
  error_message: '',
  created_at: '2026-12-18T00:00:00Z',
  updated_at: '2026-12-18T00:00:00Z',
};

const BASE_RELEASE: YouTubeReleasePackage = {
  id: 1,
  project: 18,
  music_generation: 14,
  audio_validation: 11,
  storyboard: 9,
  video_generation: 3,
  video_master_path: '/media/projects/18/assembly/echoes_final_v3.mp4',
  video_master_label: 'V3 Clean Master',
  video_master_metrics: { resolution: '1280x720', duration_seconds: 162.35 },
  selected_thumbnail: 5,
  status: 'ready_for_review',
  version_number: 5,
  youtube_title: 'Echoes of Dawn — Dawn Journey',
  title_options: [
    {
      title: 'Echoes of Dawn — Dawn Journey',
      angle: 'Cinematic Storytelling',
      score: 9.3,
      recommended: true,
    },
  ],
  description: 'Original cinematic atmospheric release from Midnight Echo AI Studio.',
  tags: ['Echoes of Dawn', 'Midnight Echo Audio', 'Cinematic Atmospheric'],
  hashtags: ['#MidnightEchoAudio', '#EchoesOfDawn'],
  pinned_comment: 'Which moment resonated most?',
  community_post: 'New release preview coming soon.',
  shorts_title: 'Echoes of Dawn #Shorts',
  shorts_description: 'Watch the full video on Midnight Echo Audio.',
  thumbnail_concepts: [],
  thumbnail_prompt: '16:9 1280x720 golden sunrise',
  ai_disclosure_required: true,
  ai_disclosure_confirmed: true,
  ai_disclosure_text: 'Contains AI-assisted visual and audio elements.',
  ai_disclosure_confirmed_by: 'staging_operator',
  ai_disclosure_confirmed_at: '2026-12-18T00:00:00Z',
  readiness_score: 100,
  checklist: [
    { key: 'audio_master', label: 'Approved audio master & AudioValidation', passed: true, weight: 20 },
    { key: 'thumbnail', label: 'Selected & validated 1280x720 16:9 thumbnail', passed: true, weight: 15 },
  ],
  missing_requirements: [],
  approved_by: '',
  approved_at: null,
  approval_notes: '',
  published_authorized_by: '',
  published_authorized_at: null,
  versions: [],
  audit_logs: [],
  audio_master: {
    id: 14,
    version_number: 1,
    duration_seconds: 162.35,
    is_approved: true,
    file_path: 'echoes_v1.wav',
    validation_id: 11,
    validation_passed: true,
  },
  selected_thumbnail_detail: {
    id: 5,
    version_number: 1,
    concept_name: 'Golden Sunrise',
    overlay_text: 'ECHOES OF DAWN',
    width: 1280,
    height: 720,
    aspect_ratio: '16:9',
    file_size_bytes: 1029939,
    validation_passed: true,
    validation_notes: 'Passed',
    media_url: '/api/v1/projects/18/release/thumbnails/5/media/',
  },
  available_thumbnails: [],
  project_summary: {
    id: 18,
    title: 'Echoes of Dawn',
    language: 'English',
    target_genre: 'Cinematic Atmospheric',
    current_state: 'VIDEO_GENERATION',
  },
  created_at: '2026-12-18T00:00:00Z',
  updated_at: '2026-12-18T00:00:00Z',
};

describe('ReleaseStudioPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(studioApi.listProjects).mockResolvedValue([MOCK_PROJECT]);
    vi.mocked(studioApi.getReleasePackage).mockResolvedValue(BASE_RELEASE);
  });

  it('renders 100% ready release dashboard with READY FOR HUMAN APPROVAL banner', async () => {
    render(
      <MemoryRouter>
        <ReleaseStudioPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /YouTube Release Studio/i })).toBeInTheDocument();
      expect(screen.getByText(/READY FOR HUMAN APPROVAL/i)).toBeInTheDocument();
      expect(screen.getByText(/V3 Clean Master/i)).toBeInTheDocument();
      expect(screen.getByText(/MusicGeneration #14/i)).toBeInTheDocument();
      expect(screen.getByText(/100%/i)).toBeInTheDocument();
    });
  });

  it('opens confirmation dialog and approves on explicit interaction while keeping publish separate', async () => {
    const approvedPkg: YouTubeReleasePackage = {
      ...BASE_RELEASE,
      status: 'approved',
      approved_by: 'staging_operator',
      approved_at: '2026-12-18T01:00:00Z',
    };
    vi.mocked(studioApi.transitionReleaseStatus).mockResolvedValue(approvedPkg);

    render(
      <MemoryRouter>
        <ReleaseStudioPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText(/READY FOR HUMAN APPROVAL/i)).toBeInTheDocument();
    });

    // Click Approve Release Package to open confirmation modal
    fireEvent.click(screen.getAllByRole('button', { name: /Approve Release Package/i })[0]);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText(/Confirm Human Release Approval/i)).toBeInTheDocument();

    // Confirm approval
    fireEvent.click(screen.getByRole('button', { name: /Confirm Approval/i }));

    await waitFor(() => {
      expect(studioApi.transitionReleaseStatus).toHaveBeenCalledWith(18, {
        status: 'approved',
        notes: '',
      });
      expect(screen.getByText(/^APPROVED$/)).toBeInTheDocument();
      expect(studioApi.authorizeReleasePublish).not.toHaveBeenCalled();
    });
  });

  it('saves metadata edits via updateReleaseMetadata', async () => {
    vi.mocked(studioApi.updateReleaseMetadata).mockResolvedValue(BASE_RELEASE);

    render(
      <MemoryRouter>
        <ReleaseStudioPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Save Revision/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /Save Revision/i }));
    await waitFor(() => {
      expect(studioApi.updateReleaseMetadata).toHaveBeenCalled();
    });
  });
});
