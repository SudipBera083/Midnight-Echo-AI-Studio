import type { PublicationEvidence, ReleasePackageStatus } from '../types/studio';

export interface ResolvedReleaseDisplay {
  effectiveStatus: ReleasePackageStatus;
  label: string;
  badgeClass: string;
  verifiedExternally: boolean;
}

const BADGE_CLASSES: Record<ReleasePackageStatus, string> = {
  draft: 'bg-slate-800 text-slate-300 border-slate-700',
  ready_for_review: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
  approved: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
  publish_authorized: 'bg-blue-500/15 text-blue-300 border-blue-500/40',
  uploading: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40',
  published: 'bg-purple-500/20 text-purple-300 border-purple-500/40',
  publication_unknown: 'bg-rose-500/15 text-rose-300 border-rose-500/40',
};

export function resolveReleaseDisplay(
  status: ReleasePackageStatus,
  evidence?: PublicationEvidence | null
): ResolvedReleaseDisplay {
  let effectiveStatus: ReleasePackageStatus = status;

  if (status === 'published') {
    const hasVerified = Boolean(
      evidence?.verified_externally && evidence?.youtube_video_id && evidence?.published_at
    );
    effectiveStatus = hasVerified ? 'published' : 'publication_unknown';
  } else if (evidence?.effective_status) {
    effectiveStatus = evidence.effective_status;
  }

  const LABELS: Record<ReleasePackageStatus, string> = {
    draft: 'Draft',
    ready_for_review: 'Ready for Review',
    approved: 'Approved',
    publish_authorized: 'Publish Authorized — Pending Upload',
    uploading: 'Upload in Progress',
    published: 'Published Externally',
    publication_unknown: 'Publication Status Unknown',
  };

  return {
    effectiveStatus,
    label: LABELS[effectiveStatus] ?? 'Publication Status Unknown',
    badgeClass: BADGE_CLASSES[effectiveStatus] ?? BADGE_CLASSES.publication_unknown,
    verifiedExternally:
      effectiveStatus === 'published' &&
      Boolean(evidence?.verified_externally && evidence?.youtube_video_id && evidence?.published_at),
  };
}
