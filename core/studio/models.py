import uuid
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class PipelineState(models.TextChoices):
    IDEA_RESEARCH = "IDEA_RESEARCH", "Idea Research"
    IDEA_GENERATION = "IDEA_GENERATION", "Idea Generation"
    IDEA_VALIDATION = "IDEA_VALIDATION", "Idea Validation"
    LYRICS_GENERATION = "LYRICS_GENERATION", "Lyrics Generation"
    LYRICS_VALIDATION = "LYRICS_VALIDATION", "Lyrics Validation"
    MUSIC_GENERATION = "MUSIC_GENERATION", "Music Generation"
    AUDIO_VALIDATION = "AUDIO_VALIDATION", "Audio Validation"
    VIDEO_STORYBOARD = "VIDEO_STORYBOARD", "Video Storyboard"
    VIDEO_GENERATION = "VIDEO_GENERATION", "Video Generation"
    VIDEO_ASSEMBLY = "VIDEO_ASSEMBLY", "Video Assembly"
    VIDEO_VALIDATION = "VIDEO_VALIDATION", "Video Validation"
    THUMBNAIL_GENERATION = "THUMBNAIL_GENERATION", "Thumbnail Generation"
    SEO_GENERATION = "SEO_GENERATION", "SEO Generation"
    FINAL_APPROVAL = "FINAL_APPROVAL", "Final Approval"
    YOUTUBE_UPLOAD = "YOUTUBE_UPLOAD", "YouTube Upload"
    YOUTUBE_SCHEDULING = "YOUTUBE_SCHEDULING", "YouTube Scheduling"
    PUBLISHED = "PUBLISHED", "Published"
    ANALYTICS_MONITORING = "ANALYTICS_MONITORING", "Analytics Monitoring"
    # Control states
    FAILED = "FAILED", "Failed"
    PAUSED = "PAUSED", "Paused"
    WAITING_FOR_USER = "WAITING_FOR_USER", "Waiting for User"
    RETRYING = "RETRYING", "Retrying"
    CANCELLED = "CANCELLED", "Cancelled"


class ExecutionStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    RUNNING = "RUNNING", "Running"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
    PAUSED = "PAUSED", "Paused"
    CANCELLED = "CANCELLED", "Cancelled"
    WAITING_FOR_USER = "WAITING_FOR_USER", "Waiting for User"


class HealthStatus(models.TextChoices):
    HEALTHY = "HEALTHY", "Healthy"
    DEGRADED = "DEGRADED", "Degraded"
    UNAVAILABLE = "UNAVAILABLE", "Unavailable"
    NOT_CONFIGURED = "NOT_CONFIGURED", "Not Configured"
    AUTHENTICATION_ERROR = "AUTHENTICATION_ERROR", "Authentication Error"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED", "Quota Exhausted"
    UNKNOWN = "UNKNOWN", "Unknown"


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class ProductionProject(TimestampedModel):
    production_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="production_projects",
    )
    title = models.CharField(max_length=255)
    language = models.CharField(max_length=50, default="English")
    target_genre = models.CharField(max_length=100, blank=True, default="")
    creative_brief = models.TextField(blank=True, default="")
    current_state = models.CharField(
        max_length=40,
        choices=PipelineState.choices,
        default=PipelineState.IDEA_RESEARCH,
        db_index=True,
    )
    previous_state = models.CharField(
        max_length=40,
        choices=PipelineState.choices,
        blank=True,
        default="",
    )
    is_autonomous = models.BooleanField(default=False)
    manual_final_approval_required = models.BooleanField(default=True)
    final_approved = models.BooleanField(default=False)
    final_approved_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["current_state", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.current_state})"


class ResearchReport(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="research_reports")
    query_topics = models.JSONField(default=list, blank=True)
    trending_themes = models.JSONField(default=list, blank=True)
    competitor_channels = models.JSONField(default=list, blank=True)
    video_signals = models.JSONField(default=list, blank=True)
    comment_insights = models.JSONField(default=list, blank=True)
    historical_comparison = models.JSONField(default=dict, blank=True)
    summary = models.TextField(blank=True, default="")
    keywords = models.JSONField(default=list, blank=True)
    quota_units_used = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=32, default="completed")
    report_file_path = models.CharField(max_length=500, blank=True, default="")
    source_provider = models.CharField(max_length=64, default="youtube_data_api")
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"ResearchReport #{self.pk} for {self.project.title}"


class SongIdea(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="song_ideas")
    research_report = models.ForeignKey(
        ResearchReport, on_delete=models.SET_NULL, null=True, blank=True, related_name="song_ideas"
    )
    song_title = models.CharField(max_length=255)
    language = models.CharField(max_length=50)
    genre = models.CharField(max_length=100)
    emotional_theme = models.CharField(max_length=200)
    target_audience = models.CharField(max_length=200)
    storyline = models.TextField()
    mood = models.CharField(max_length=100)
    musical_direction = models.TextField()
    target_duration_seconds = models.PositiveIntegerField(default=180)
    bpm_recommendation = models.PositiveIntegerField(default=90)
    originality_assessment = models.TextField()
    opportunity_score = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)],
        default=0.0,
        db_index=True,
    )
    rank = models.PositiveIntegerField(default=1)
    is_recommended = models.BooleanField(default=False)
    is_selected = models.BooleanField(default=False)

    class Meta:
        ordering = ["rank", "-opportunity_score"]
        indexes = [
            models.Index(fields=["project", "is_selected"]),
        ]

    def __str__(self) -> str:
        return f"{self.song_title} (Score: {self.opportunity_score})"


class LyricsVersion(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="lyrics_versions")
    song_idea = models.ForeignKey(
        SongIdea, on_delete=models.SET_NULL, null=True, blank=True, related_name="lyrics_versions"
    )
    parent_version = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="revisions"
    )
    version_number = models.PositiveIntegerField(default=1)
    language = models.CharField(max_length=50)
    model_used = models.CharField(max_length=120, default="qwen3:8b")
    content = models.TextField()
    structured_sections = models.JSONField(default=dict, blank=True)
    revision_notes = models.TextField(blank=True, default="")
    file_path = models.CharField(max_length=500, blank=True, default="")
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-version_number"]
        constraints = [
            models.UniqueConstraint(fields=["project", "version_number"], name="unique_lyrics_version_per_project"),
        ]

    def __str__(self) -> str:
        return f"{self.project.title} - Lyrics v{self.version_number}"


class LyricsValidation(TimestampedModel):
    lyrics_version = models.ForeignKey(LyricsVersion, on_delete=models.CASCADE, related_name="validations")
    critic_model = models.CharField(max_length=120, default="qwen3:8b")
    overall_score = models.FloatField(validators=[MinValueValidator(0.0), MaxValueValidator(100.0)])
    criteria_scores = models.JSONField(default=dict, blank=True)
    feedback = models.TextField(blank=True, default="")
    passed = models.BooleanField(default=False)
    attempt_number = models.PositiveIntegerField(default=1)
    report_file_path = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"LyricsValidation v{self.lyrics_version.version_number}: {self.overall_score}/100"


class MusicGeneration(TimestampedModel):
    generation_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="music_generations")
    lyrics_version = models.ForeignKey(
        LyricsVersion, on_delete=models.PROTECT, related_name="music_generations"
    )
    version_number = models.PositiveIntegerField(default=1)
    provider_name = models.CharField(max_length=100, default="lyria")
    model_used = models.CharField(max_length=120, default="lyria-3-pro-preview")
    external_job_id = models.CharField(max_length=255, blank=True, default="")
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    genre = models.CharField(max_length=100)
    bpm = models.PositiveIntegerField(default=90)
    vocal_style = models.CharField(max_length=120, blank=True, default="")
    instruments = models.JSONField(default=list, blank=True)
    mood = models.CharField(max_length=100, blank=True, default="")
    production_instructions = models.TextField(blank=True, default="")
    music_direction = models.JSONField(default=dict, blank=True)
    generation_prompt = models.TextField(blank=True, default="")
    target_duration_seconds = models.PositiveIntegerField(default=180)
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    attempt_number = models.PositiveIntegerField(default=1)
    audio_file_path = models.CharField(max_length=500, blank=True, default="")
    mime_type = models.CharField(max_length=64, blank=True, default="")
    file_size_bytes = models.BigIntegerField(default=0)
    duration_seconds = models.FloatField(default=0.0)
    sample_rate = models.PositiveIntegerField(default=0)
    channels = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    provider_metadata = models.JSONField(default=dict, blank=True)
    is_selected = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=False)
    force_approved = models.BooleanField(default=False)
    approved_by = models.CharField(max_length=150, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"MusicGeneration #{self.pk} ({self.status})"


class AudioValidation(TimestampedModel):
    music_generation = models.ForeignKey(MusicGeneration, on_delete=models.CASCADE, related_name="validations")
    file_integrity_ok = models.BooleanField(default=False)
    duration_seconds = models.FloatField(default=0.0)
    sample_rate = models.PositiveIntegerField(default=0)
    channels = models.PositiveIntegerField(default=0)
    peak_amplitude_db = models.FloatField(null=True, blank=True)
    rms_loudness_db = models.FloatField(null=True, blank=True)
    clipping_detected = models.BooleanField(default=False)
    clipping_percentage = models.FloatField(default=0.0)
    silence_gaps_detected = models.BooleanField(default=False)
    silence_percentage = models.FloatField(default=0.0)
    overall_score = models.FloatField(validators=[MinValueValidator(0.0), MaxValueValidator(100.0)], default=0.0)
    passed = models.BooleanField(default=False)
    warnings = models.JSONField(default=list, blank=True)
    critical_errors = models.JSONField(default=list, blank=True)
    duration_assessment = models.CharField(max_length=64, blank=True, default="")
    lyric_verification_status = models.CharField(max_length=32, default="unavailable")
    lyric_transcript = models.TextField(blank=True, default="")
    metrics = models.JSONField(default=dict, blank=True)
    report_file_path = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class VideoStoryboard(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="storyboards")
    music_generation = models.ForeignKey(
        MusicGeneration, on_delete=models.PROTECT, related_name="storyboards"
    )
    version_number = models.PositiveIntegerField(default=1)
    aspect_ratio = models.CharField(max_length=16, default="16:9")
    song_analysis = models.JSONField(default=dict, blank=True)
    visual_direction = models.JSONField(default=dict, blank=True)
    character_bible = models.JSONField(default=dict, blank=True)
    reference_assets = models.JSONField(default=list, blank=True)
    visual_style = models.CharField(max_length=200, blank=True, default="")
    total_duration_seconds = models.FloatField(default=0.0)
    storyboard_file_path = models.CharField(max_length=500, blank=True, default="")
    is_approved = models.BooleanField(default=False)
    approved_by = models.CharField(max_length=150, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class VideoScene(TimestampedModel):
    storyboard = models.ForeignKey(VideoStoryboard, on_delete=models.CASCADE, related_name="scenes")
    scene_number = models.PositiveIntegerField()
    scene_title = models.CharField(max_length=200, blank=True, default="")
    start_time_seconds = models.FloatField()
    end_time_seconds = models.FloatField()
    narrative_purpose = models.TextField(blank=True, default="")
    lyrics_section = models.CharField(max_length=100, blank=True, default="")
    emotional_intensity = models.CharField(max_length=64, blank=True, default="medium")
    visual_description = models.TextField()
    characters = models.JSONField(default=list, blank=True)
    environment = models.CharField(max_length=255, blank=True, default="")
    camera_movement = models.CharField(max_length=150, blank=True, default="")
    lighting = models.CharField(max_length=150, blank=True, default="")
    color_palette = models.CharField(max_length=200, blank=True, default="")
    cinematic_style = models.CharField(max_length=150, blank=True, default="")
    transition = models.CharField(max_length=100, blank=True, default="crossfade")
    video_prompt = models.TextField()
    reference_requirements = models.JSONField(default=list, blank=True)
    reference_image_paths = models.JSONField(default=list, blank=True)
    provider_request_id = models.CharField(max_length=255, blank=True, default="")
    model_used = models.CharField(max_length=120, blank=True, default="")
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    scene_file_path = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    error_message = models.TextField(blank=True, default="")
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["scene_number"]
        constraints = [
            models.UniqueConstraint(fields=["storyboard", "scene_number"], name="unique_scene_number_per_storyboard"),
            models.CheckConstraint(
                condition=Q(end_time_seconds__gte=models.F("start_time_seconds")),
                name="scene_end_after_start",
            ),
        ]


class MotionEffect(models.TextChoices):
    ZOOM_IN = "zoom_in", "Zoom In"
    ZOOM_OUT = "zoom_out", "Zoom Out"
    PAN_LEFT = "pan_left", "Pan Left"
    PAN_RIGHT = "pan_right", "Pan Right"
    STATIC_BREATHE = "static_breathe", "Static Breathe"


class ShotTransitionType(models.TextChoices):
    FADE = "fade", "Fade"
    DISSOLVE = "dissolve", "Dissolve"
    CUT = "cut", "Cut"


class SceneVisualShot(TimestampedModel):
    video_scene = models.ForeignKey(VideoScene, on_delete=models.CASCADE, related_name="visual_shots")
    shot_number = models.PositiveIntegerField()
    image_path = models.CharField(max_length=500)
    prompt_text = models.TextField(blank=True, default="")
    duration_seconds = models.FloatField(default=5.0)
    motion_effect = models.CharField(
        max_length=32, choices=MotionEffect.choices, default=MotionEffect.ZOOM_IN
    )
    transition_type = models.CharField(
        max_length=32, choices=ShotTransitionType.choices, default=ShotTransitionType.FADE
    )
    transition_duration = models.FloatField(default=0.5)
    source = models.CharField(max_length=64, default="gemini_manual_import")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    file_size_bytes = models.PositiveIntegerField(default=0)
    mime_type = models.CharField(max_length=64, blank=True, default="")
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["shot_number"]
        indexes = [
            models.Index(fields=["video_scene", "shot_number"]),
            models.Index(fields=["video_scene", "is_approved"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["video_scene", "shot_number"],
                name="unique_shot_number_per_scene",
            ),
            models.CheckConstraint(
                condition=Q(shot_number__gte=1),
                name="scene_shot_number_positive",
            ),
            models.CheckConstraint(
                condition=Q(duration_seconds__gt=0.0),
                name="scene_shot_duration_positive",
            ),
            models.CheckConstraint(
                condition=Q(transition_duration__gte=0.0),
                name="scene_shot_transition_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"Scene #{self.video_scene_id} Shot #{self.shot_number} ({self.motion_effect})"


class DesktopJobType(models.TextChoices):
    CHATGPT_CONCEPT_LYRICS = "CHATGPT_CONCEPT_LYRICS", "ChatGPT Concept & Lyrics"
    GEMINI_AUDIO = "GEMINI_AUDIO", "Gemini Audio"
    CHATGPT_REVISION = "CHATGPT_REVISION", "ChatGPT Revision"
    FULL_SONG_LOOP = "FULL_SONG_LOOP", "Full Song Loop"


class DesktopJobStatus(models.TextChoices):
    QUEUED = "QUEUED", "Queued"
    RUNNING = "RUNNING", "Running"
    WAITING_FOR_LOGIN = "WAITING_FOR_LOGIN", "Waiting for Login"
    WAITING_FOR_HUMAN_FEEDBACK = "WAITING_FOR_HUMAN_FEEDBACK", "Waiting for Human Feedback"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class DesktopAutomationJob(TimestampedModel):
    job_uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="desktop_jobs")
    job_type = models.CharField(
        max_length=48, choices=DesktopJobType.choices, default=DesktopJobType.FULL_SONG_LOOP
    )
    status = models.CharField(
        max_length=48, choices=DesktopJobStatus.choices, default=DesktopJobStatus.QUEUED, db_index=True
    )
    current_step = models.CharField(max_length=120, blank=True, default="")
    input_payload = models.JSONField(default=dict, blank=True)
    chatgpt_project_url = models.URLField(max_length=500, blank=True, default="")
    gemini_url = models.URLField(max_length=500, blank=True, default="")
    retrieved_lyrics = models.TextField(blank=True, default="")
    retrieved_prompt = models.TextField(blank=True, default="")
    downloaded_file_path = models.CharField(max_length=500, blank=True, default="")
    imported_asset_id = models.CharField(max_length=64, blank=True, default="")
    attempt_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    action_log = models.JSONField(default=list, blank=True)
    screenshot_paths = models.JSONField(default=list, blank=True)
    claimed_by = models.CharField(max_length=120, blank=True, default="")
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "status"]),
            models.Index(fields=["status", "created_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(attempt_count__gte=0),
                name="desktop_job_attempt_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"DesktopJob #{self.pk} ({self.job_type}) [{self.status}]"


class VideoGeneration(TimestampedModel):
    generation_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="video_generations")
    storyboard = models.ForeignKey(VideoStoryboard, on_delete=models.PROTECT, related_name="video_generations")
    music_generation = models.ForeignKey(
        MusicGeneration, on_delete=models.PROTECT, null=True, blank=True, related_name="video_generations"
    )
    version_number = models.PositiveIntegerField(default=1)
    aspect_ratio = models.CharField(max_length=16, default="16:9")
    is_short = models.BooleanField(default=False)
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    output_file_path = models.CharField(max_length=500, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    is_approved = models.BooleanField(default=False)
    approved_by = models.CharField(max_length=150, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class VideoValidation(TimestampedModel):
    video_generation = models.ForeignKey(VideoGeneration, on_delete=models.CASCADE, related_name="validations")
    file_integrity_ok = models.BooleanField(default=False)
    resolution = models.CharField(max_length=32, blank=True, default="")
    frame_rate = models.FloatField(default=0.0)
    duration_seconds = models.FloatField(default=0.0)
    audio_present = models.BooleanField(default=False)
    audio_synced = models.BooleanField(default=False)
    black_frames_detected = models.BooleanField(default=False)
    frozen_frames_detected = models.BooleanField(default=False)
    overall_score = models.FloatField(validators=[MinValueValidator(0.0), MaxValueValidator(100.0)], default=0.0)
    passed = models.BooleanField(default=False)
    warnings = models.JSONField(default=list, blank=True)
    critical_errors = models.JSONField(default=list, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    report_file_path = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class Thumbnail(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="thumbnails")
    version_number = models.PositiveIntegerField(default=1)
    concept_name = models.CharField(max_length=120, blank=True, default="")
    prompt = models.TextField()
    overlay_text = models.CharField(max_length=120, blank=True, default="")
    aspect_ratio = models.CharField(max_length=16, default="16:9")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    file_size_bytes = models.BigIntegerField(default=0)
    mime_type = models.CharField(max_length=64, blank=True, default="")
    file_path = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    validation_passed = models.BooleanField(default=False)
    validation_notes = models.TextField(blank=True, default="")
    validation_report = models.JSONField(default=dict, blank=True)
    is_selected = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-version_number"]


class SEOData(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="seo_entries")
    youtube_title = models.CharField(max_length=100)
    alternative_titles = models.JSONField(default=list, blank=True)
    description = models.TextField()
    short_description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    hashtags = models.JSONField(default=list, blank=True)
    search_keywords = models.JSONField(default=list, blank=True)
    target_audience = models.CharField(max_length=200, blank=True, default="")
    category = models.CharField(max_length=100, default="Music")
    language = models.CharField(max_length=50, default="English")
    suggested_playlist = models.CharField(max_length=150, blank=True, default="")
    thumbnail_text = models.CharField(max_length=80, blank=True, default="")
    pinned_comment = models.TextField(blank=True, default="")
    community_post = models.TextField(blank=True, default="")
    shorts_caption = models.TextField(blank=True, default="")
    validation_passed = models.BooleanField(default=False)
    validation_report = models.JSONField(default=dict, blank=True)
    is_approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]


class YouTubeVideo(TimestampedModel):
    VISIBILITY_CHOICES = (
        ("private", "Private"),
        ("unlisted", "Unlisted"),
        ("public", "Public"),
    )
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="youtube_videos")
    youtube_video_id = models.CharField(max_length=64, unique=True, db_index=True)
    youtube_url = models.URLField(blank=True, default="")
    title = models.CharField(max_length=255)
    visibility = models.CharField(max_length=20, choices=VISIBILITY_CHOICES, default="private")
    scheduled_publish_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    processing_status = models.CharField(max_length=64, default="pending")
    content_format = models.CharField(
        max_length=20,
        choices=(("shorts", "Shorts"), ("long_form", "Long-form"), ("other", "Other / Unknown")),
        default="other",
        db_index=True,
    )
    classification_confidence = models.FloatField(default=0.0)
    classification_source = models.CharField(max_length=64, default="unknown")
    duration_seconds = models.FloatField(null=True, blank=True)
    aspect_ratio = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class YouTubeChannelStatus(models.TextChoices):
    CONNECTED = "connected", "Connected"
    EXPIRED = "expired", "Expired"
    REVOKED = "revoked", "Revoked"
    DISCONNECTED = "disconnected", "Disconnected"


class YouTubeChannelConnection(TimestampedModel):
    """Channel-specific OAuth 2.0 connection with encrypted access & refresh tokens."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="youtube_channels",
    )
    channel_id = models.CharField(max_length=64, unique=True, db_index=True)
    channel_title = models.CharField(max_length=255, blank=True, default="")
    channel_handle = models.CharField(max_length=128, blank=True, default="")
    encrypted_access_token = models.TextField(blank=True, default="")
    encrypted_refresh_token = models.TextField(blank=True, default="")
    token_expires_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=32,
        choices=YouTubeChannelStatus.choices,
        default=YouTubeChannelStatus.DISCONNECTED,
        db_index=True,
    )
    scopes = models.JSONField(default=list, blank=True)
    encryption_key_version = models.PositiveIntegerField(default=1)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    disconnected_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    connected_by = models.CharField(max_length=150, blank=True, default="")

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self) -> str:
        return f"{self.channel_title or self.channel_id} ({self.status})"


class YouTubeOAuthState(TimestampedModel):
    """Short-lived, single-use, user- and channel-bound OAuth 2.0 state token (SHA-256 hashed)."""

    state_hash = models.CharField(max_length=64, unique=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="youtube_oauth_states",
    )
    channel_connection = models.ForeignKey(
        YouTubeChannelConnection,
        on_delete=models.CASCADE,
        related_name="oauth_states",
    )
    session_key = models.CharField(max_length=64, blank=True, default="")
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "channel_connection", "expires_at"]),
        ]


class PublishingJobStatus(models.TextChoices):
    """
    PublishingJob execution lifecycle states:
    - SIMULATED_COMPLETE: Internal simulation completed successfully; never implies external YouTube publication.
    - PUBLICATION_UNKNOWN: External publication outcome cannot be verified (ambiguous response).
    - PUBLISHED: Actual external YouTube publication verified via YouTubeVideo evidence.
    """

    PENDING_CONFIRMATION = "PENDING_CONFIRMATION", "Pending Confirmation"
    QUEUED = "QUEUED", "Queued"
    UPLOADING = "UPLOADING", "Uploading"
    UPLOAD_PAUSED = "UPLOAD_PAUSED", "Upload Paused"
    PROCESSING = "PROCESSING", "Processing"
    PUBLICATION_SCHEDULED = "PUBLICATION_SCHEDULED", "Publication Scheduled"
    PUBLISHED = "PUBLISHED", "Published"
    SIMULATED_COMPLETE = "simulated_complete", "Simulated Complete"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"
    PUBLICATION_UNKNOWN = "PUBLICATION_UNKNOWN", "Publication Unknown"


ACTIVE_PUBLISHING_JOB_STATUSES = (
    PublishingJobStatus.PENDING_CONFIRMATION,
    PublishingJobStatus.QUEUED,
    PublishingJobStatus.UPLOADING,
    PublishingJobStatus.UPLOAD_PAUSED,
    PublishingJobStatus.PROCESSING,
    PublishingJobStatus.PUBLICATION_SCHEDULED,
)


class PublishingJob(TimestampedModel):
    project = models.ForeignKey(ProductionProject, on_delete=models.CASCADE, related_name="publishing_jobs")
    release_package = models.ForeignKey(
        "YouTubeReleasePackage",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="publishing_jobs",
    )
    channel_connection = models.ForeignKey(
        YouTubeChannelConnection,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="publishing_jobs",
    )
    video_generation = models.ForeignKey(
        VideoGeneration, on_delete=models.PROTECT, null=True, blank=True, related_name="publishing_jobs"
    )
    thumbnail = models.ForeignKey(
        Thumbnail, on_delete=models.PROTECT, null=True, blank=True, related_name="publishing_jobs"
    )
    seo_data = models.ForeignKey(
        SEOData, on_delete=models.PROTECT, null=True, blank=True, related_name="publishing_jobs"
    )
    youtube_video = models.ForeignKey(
        YouTubeVideo, on_delete=models.SET_NULL, null=True, blank=True, related_name="publishing_jobs"
    )
    visibility = models.CharField(max_length=20, default="private")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    actual_published_at = models.DateTimeField(null=True, blank=True)
    simulation_completed_at = models.DateTimeField(null=True, blank=True)
    publication_timezone = models.CharField(max_length=64, default="UTC")
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    publishing_status = models.CharField(
        max_length=32,
        choices=PublishingJobStatus.choices,
        default=PublishingJobStatus.PENDING_CONFIRMATION,
        db_index=True,
    )
    initiating_operator = models.CharField(max_length=150, blank=True, default="")
    final_confirmation_operator = models.CharField(max_length=150, blank=True, default="")
    final_confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmation_note = models.TextField(blank=True, default="")
    confirmation_snapshot = models.JSONField(default=dict, blank=True)
    upload_progress = models.PositiveIntegerField(default=0)
    bytes_uploaded = models.BigIntegerField(default=0)
    total_bytes = models.BigIntegerField(default=0)
    chunk_size_bytes = models.PositiveIntegerField(default=5 * 1024 * 1024)
    last_confirmed_offset = models.BigIntegerField(default=0)
    upload_attempts = models.PositiveIntegerField(default=0)
    retry_count = models.PositiveIntegerField(default=0)
    upload_session_id = models.CharField(max_length=128, blank=True, default="")
    session_expires_at = models.DateTimeField(null=True, blank=True)
    resumable_upload_uri = models.TextField(blank=True, default="")
    external_video_id = models.CharField(max_length=64, blank=True, default="")
    provider_mode = models.CharField(max_length=32, default="simulation")
    is_simulated = models.BooleanField(default=True)
    current_stage = models.CharField(max_length=64, blank=True, default="")
    error_classification = models.CharField(max_length=32, blank=True, default="")
    next_retry_at = models.DateTimeField(null=True, blank=True)
    reconciled_at = models.DateTimeField(null=True, blank=True)
    is_approved = models.BooleanField(default=False)
    approved_by = models.CharField(max_length=150, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    provider_metadata = models.JSONField(default=dict, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    error_message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["publishing_status", "updated_at"]),
            models.Index(fields=["release_package", "created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["release_package", "channel_connection"],
                condition=models.Q(
                    release_package__isnull=False,
                    channel_connection__isnull=False,
                    publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
                ),
                name="uniq_active_publishing_job_per_release_channel",
            )
        ]


class PublishingJobEvent(TimestampedModel):
    """Immutable audit and state-transition event log for PublishingJob."""

    job = models.ForeignKey(
        PublishingJob, on_delete=models.CASCADE, related_name="events"
    )
    event_type = models.CharField(max_length=64, db_index=True)
    previous_status = models.CharField(max_length=32, blank=True, default="")
    new_status = models.CharField(max_length=32, blank=True, default="")
    actor = models.CharField(max_length=150, blank=True, default="system")
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["job", "created_at"]),
        ]


class AnalyticsSnapshot(TimestampedModel):
    youtube_video = models.ForeignKey(YouTubeVideo, on_delete=models.CASCADE, related_name="analytics_snapshots")
    captured_at = models.DateTimeField(db_index=True)
    views = models.BigIntegerField(default=0)
    watch_time_minutes = models.FloatField(default=0.0)
    average_view_duration_seconds = models.FloatField(default=0.0)
    impressions = models.BigIntegerField(default=0)
    ctr_percent = models.FloatField(null=True, blank=True)
    subscribers_gained = models.IntegerField(default=0)
    likes = models.BigIntegerField(default=0)
    comments = models.BigIntegerField(default=0)

    class Meta:
        ordering = ["-captured_at"]
        indexes = [
            models.Index(fields=["youtube_video", "captured_at"]),
        ]


class VideoAnalyticsSnapshot(TimestampedModel):
    """Historical video-level analytics snapshot. Unavailable metrics remain NULL."""

    youtube_video = models.ForeignKey(
        YouTubeVideo, on_delete=models.CASCADE, related_name="video_analytics_snapshots"
    )
    start_date = models.DateField(db_index=True)
    end_date = models.DateField(db_index=True)
    dimensions = models.CharField(max_length=120, default="video")
    views = models.BigIntegerField(null=True, blank=True)
    engaged_views = models.BigIntegerField(null=True, blank=True)
    watch_time_minutes = models.FloatField(null=True, blank=True)
    average_view_duration_seconds = models.FloatField(null=True, blank=True)
    average_view_percentage = models.FloatField(null=True, blank=True)
    likes = models.BigIntegerField(null=True, blank=True)
    comments = models.BigIntegerField(null=True, blank=True)
    shares = models.BigIntegerField(null=True, blank=True)
    subscribers_gained = models.IntegerField(null=True, blank=True)
    subscribers_lost = models.IntegerField(null=True, blank=True)
    thumbnail_impressions = models.BigIntegerField(null=True, blank=True)
    thumbnail_ctr_percent = models.FloatField(null=True, blank=True)
    source_api = models.CharField(max_length=64, default="youtube_analytics_v2")
    integration_status = models.CharField(max_length=32, default="connected")
    raw_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-end_date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["youtube_video", "start_date", "end_date", "dimensions"],
                name="unique_video_analytics_period",
            ),
        ]


class DailyAnalyticsRecord(TimestampedModel):
    """Daily channel or per-video analytics time-series record. Missing metrics stay NULL."""

    record_date = models.DateField(db_index=True)
    youtube_video = models.ForeignKey(
        YouTubeVideo, on_delete=models.CASCADE, null=True, blank=True, related_name="daily_records"
    )
    dimensions = models.CharField(max_length=120, default="day")
    views = models.BigIntegerField(null=True, blank=True)
    engaged_views = models.BigIntegerField(null=True, blank=True)
    watch_time_minutes = models.FloatField(null=True, blank=True)
    average_view_duration_seconds = models.FloatField(null=True, blank=True)
    average_view_percentage = models.FloatField(null=True, blank=True)
    likes = models.BigIntegerField(null=True, blank=True)
    comments = models.BigIntegerField(null=True, blank=True)
    shares = models.BigIntegerField(null=True, blank=True)
    subscribers_gained = models.IntegerField(null=True, blank=True)
    subscribers_lost = models.IntegerField(null=True, blank=True)
    thumbnail_impressions = models.BigIntegerField(null=True, blank=True)
    thumbnail_ctr_percent = models.FloatField(null=True, blank=True)
    source_api = models.CharField(max_length=64, default="youtube_analytics_v2")
    integration_status = models.CharField(max_length=32, default="connected")
    raw_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-record_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["record_date", "youtube_video", "dimensions"],
                name="unique_daily_analytics_record",
            ),
        ]


class AnalyticsSyncJob(TimestampedModel):
    sync_type = models.CharField(max_length=40, default="channel_daily")
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING)
    integration_status = models.CharField(max_length=32, default="unconfigured")
    records_synced = models.PositiveIntegerField(default=0)
    celery_task_id = models.CharField(max_length=255, blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    last_successful_sync_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class AnalyticsInsight(TimestampedModel):
    project = models.ForeignKey(
        ProductionProject, on_delete=models.CASCADE, null=True, blank=True, related_name="analytics_insights"
    )
    youtube_video = models.ForeignKey(
        YouTubeVideo, on_delete=models.CASCADE, null=True, blank=True, related_name="insights"
    )
    insight_type = models.CharField(max_length=64, db_index=True)
    title = models.CharField(max_length=255)
    summary = models.TextField()
    supporting_evidence = models.JSONField(default=dict, blank=True)
    confidence_level = models.CharField(max_length=32, default="low")
    limitations = models.TextField(blank=True, default="")
    suggested_experiment = models.TextField(blank=True, default="")
    is_advisory = models.BooleanField(default=True)
    is_experimental = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at"]


class ContentPerformanceProfile(TimestampedModel):
    youtube_video = models.OneToOneField(
        YouTubeVideo, on_delete=models.CASCADE, related_name="performance_profile"
    )
    content_format = models.CharField(max_length=20, default="other")
    language = models.CharField(max_length=50, blank=True, default="")
    genre = models.CharField(max_length=100, blank=True, default="")
    emotional_theme = models.CharField(max_length=200, blank=True, default="")
    reach_score = models.FloatField(null=True, blank=True)
    engagement_score = models.FloatField(null=True, blank=True)
    watch_time_quality_score = models.FloatField(null=True, blank=True)
    subscriber_conversion_score = models.FloatField(null=True, blank=True)
    content_consistency_score = models.FloatField(null=True, blank=True)
    video_age_days = models.PositiveIntegerField(default=0)
    is_estimated = models.BooleanField(default=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-updated_at"]


class ProviderHealthCheck(TimestampedModel):
    """Persistent sanitized health-check snapshot for AI, YouTube, and infra providers."""

    provider_id = models.CharField(max_length=64, db_index=True)
    provider_name = models.CharField(max_length=120)
    category = models.CharField(max_length=32, db_index=True)
    status = models.CharField(max_length=32, choices=HealthStatus.choices, default=HealthStatus.UNKNOWN, db_index=True)
    is_configured = models.BooleanField(default=False)
    is_reachable = models.BooleanField(null=True, blank=True)
    is_authenticated = models.BooleanField(null=True, blank=True)
    check_type = models.CharField(max_length=16, default="LIVE")
    latency_ms = models.FloatField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    remediation = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    last_successful_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["provider_id", "created_at"]),
        ]


class AgentExecution(TimestampedModel):
    project = models.ForeignKey(
        ProductionProject, on_delete=models.CASCADE, null=True, blank=True, related_name="agent_executions"
    )
    agent_name = models.CharField(max_length=100, db_index=True)
    stage = models.CharField(max_length=40, choices=PipelineState.choices, db_index=True)
    status = models.CharField(
        max_length=32, choices=ExecutionStatus.choices, default=ExecutionStatus.PENDING, db_index=True
    )
    celery_task_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    input_payload = models.JSONField(default=dict, blank=True)
    output_payload = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    validation_score = models.FloatField(null=True, blank=True)
    generated_files = models.JSONField(default=list, blank=True)
    execution_logs = models.TextField(blank=True, default="")
    error_message = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "stage", "status"]),
        ]


class ProviderConfiguration(TimestampedModel):
    """Stores non-secret provider metadata, quota limits, and usage counters."""

    PROVIDER_TYPES = (
        ("llm", "LLM"),
        ("music", "Music"),
        ("video", "Video"),
        ("image", "Image"),
        ("youtube", "YouTube"),
    )
    name = models.CharField(max_length=80, unique=True)
    provider_type = models.CharField(max_length=20, choices=PROVIDER_TYPES)
    is_enabled = models.BooleanField(default=True)
    is_local = models.BooleanField(default=False)
    is_free_tier = models.BooleanField(default=True)
    endpoint_url = models.CharField(max_length=255, blank=True, default="")
    default_model = models.CharField(max_length=120, blank=True, default="")
    credential_env_var = models.CharField(max_length=120, blank=True, default="")
    daily_quota_limit = models.PositiveIntegerField(default=0)
    usage_today = models.PositiveIntegerField(default=0)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=4, default=0)

    class Meta:
        ordering = ["provider_type", "name"]


class SystemSetting(TimestampedModel):
    """Non-secret operational key-value settings for the orchestrator and dashboard."""

    key = models.CharField(max_length=120, unique=True)
    value = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["key"]


class IncidentType(models.TextChoices):
    STAGE_TIMEOUT = "STAGE_TIMEOUT", "Stage Timeout"
    STUCK_PROJECT = "STUCK_PROJECT", "Stuck Project"
    TASK_FAILURE = "TASK_FAILURE", "Task Failure"
    TASK_DISPATCH_FAILURE = "TASK_DISPATCH_FAILURE", "Task Dispatch Failure"
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED", "Retry Exhausted"
    PROVIDER_DEGRADATION = "PROVIDER_DEGRADATION", "Provider Degradation"
    WORKER_UNAVAILABLE = "WORKER_UNAVAILABLE", "Worker Unavailable"
    REDIS_UNAVAILABLE = "REDIS_UNAVAILABLE", "Redis Unavailable"
    DATABASE_ERROR = "DATABASE_ERROR", "Database Error"
    PIPELINE_FAILURE = "PIPELINE_FAILURE", "Pipeline Failure"


class IncidentSeverity(models.TextChoices):
    INFO = "INFO", "Info"
    WARNING = "WARNING", "Warning"
    ERROR = "ERROR", "Error"
    CRITICAL = "CRITICAL", "Critical"


class IncidentStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    ACKNOWLEDGED = "ACKNOWLEDGED", "Acknowledged"
    RESOLVED = "RESOLVED", "Resolved"
    SUPPRESSED = "SUPPRESSED", "Suppressed"


class MonitoringIncident(TimestampedModel):
    """Persistent, deduplicated operational incident detected by the monitoring engine."""

    incident_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    fingerprint = models.CharField(max_length=128, db_index=True)
    project = models.ForeignKey(
        ProductionProject, on_delete=models.CASCADE, null=True, blank=True, related_name="monitoring_incidents"
    )
    stage = models.CharField(max_length=40, blank=True, default="", db_index=True)
    execution = models.ForeignKey(
        AgentExecution, on_delete=models.SET_NULL, null=True, blank=True, related_name="monitoring_incidents"
    )
    task_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    incident_type = models.CharField(max_length=40, choices=IncidentType.choices, db_index=True)
    severity = models.CharField(
        max_length=16, choices=IncidentSeverity.choices, default=IncidentSeverity.WARNING, db_index=True
    )
    status = models.CharField(
        max_length=16, choices=IncidentStatus.choices, default=IncidentStatus.OPEN, db_index=True
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    sanitized_error = models.TextField(blank=True, default="")
    detected_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_occurred_at = models.DateTimeField(default=timezone.now, db_index=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.CharField(max_length=150, blank=True, default="")
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.CharField(max_length=150, blank=True, default="")
    resolution_notes = models.TextField(blank=True, default="")
    occurrence_count = models.PositiveIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-last_occurred_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["fingerprint"],
                condition=Q(status__in=["OPEN", "ACKNOWLEDGED", "SUPPRESSED"]),
                name="unique_active_incident_fingerprint",
            )
        ]
        indexes = [
            models.Index(fields=["status", "severity", "-last_occurred_at"]),
            models.Index(fields=["project", "status"]),
        ]


class MonitoringAlert(TimestampedModel):
    """Database-backed alert log with cooldown and channel abstraction."""

    incident = models.ForeignKey(
        MonitoringIncident, on_delete=models.CASCADE, null=True, blank=True, related_name="alerts"
    )
    channel = models.CharField(max_length=32, default="database", db_index=True)
    severity = models.CharField(
        max_length=16, choices=IncidentSeverity.choices, default=IncidentSeverity.WARNING
    )
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True, default="")
    status = models.CharField(max_length=32, default="RECORDED", db_index=True)
    cooldown_key = models.CharField(max_length=160, blank=True, default="", db_index=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]


class ReleasePackageStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    READY_FOR_REVIEW = "ready_for_review", "Ready for Review"
    APPROVED = "approved", "Approved"
    PUBLISH_AUTHORIZED = "publish_authorized", "Publish Authorized"
    UPLOADING = "uploading", "Uploading"
    PUBLISHED = "published", "Published"
    PUBLICATION_UNKNOWN = "publication_unknown", "Publication Unknown"


class YouTubeReleasePackage(TimestampedModel):
    """Non-destructive YouTube Release Studio package linked to a ProductionProject."""

    project = models.OneToOneField(
        ProductionProject, on_delete=models.CASCADE, related_name="youtube_release"
    )
    music_generation = models.ForeignKey(
        MusicGeneration, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    audio_validation = models.ForeignKey(
        AudioValidation, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    storyboard = models.ForeignKey(
        VideoStoryboard, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    video_generation = models.ForeignKey(
        VideoGeneration, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    video_master_path = models.CharField(max_length=500, blank=True, default="")
    video_master_label = models.CharField(max_length=120, blank=True, default="")
    video_master_metrics = models.JSONField(default=dict, blank=True)
    selected_thumbnail = models.ForeignKey(
        Thumbnail, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    seo_data = models.ForeignKey(
        SEOData, on_delete=models.SET_NULL, null=True, blank=True, related_name="release_packages"
    )
    status = models.CharField(
        max_length=32, choices=ReleasePackageStatus.choices, default=ReleasePackageStatus.DRAFT, db_index=True
    )
    version_number = models.PositiveIntegerField(default=1)
    youtube_title = models.CharField(max_length=100, blank=True, default="")
    title_options = models.JSONField(default=list, blank=True)
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    hashtags = models.JSONField(default=list, blank=True)
    pinned_comment = models.TextField(blank=True, default="")
    community_post = models.TextField(blank=True, default="")
    shorts_title = models.CharField(max_length=100, blank=True, default="")
    shorts_description = models.TextField(blank=True, default="")
    thumbnail_concepts = models.JSONField(default=list, blank=True)
    thumbnail_prompt = models.TextField(blank=True, default="")
    ai_disclosure_required = models.BooleanField(default=True)
    ai_disclosure_confirmed = models.BooleanField(default=False)
    ai_disclosure_text = models.TextField(blank=True, default="")
    ai_disclosure_confirmed_by = models.CharField(max_length=150, blank=True, default="")
    ai_disclosure_confirmed_at = models.DateTimeField(null=True, blank=True)
    readiness_score = models.FloatField(default=0.0)
    checklist = models.JSONField(default=list, blank=True)
    missing_requirements = models.JSONField(default=list, blank=True)
    approved_by = models.CharField(max_length=150, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True, default="")
    published_authorized_by = models.CharField(max_length=150, blank=True, default="")
    published_authorized_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-updated_at"]


class YouTubeReleaseVersion(TimestampedModel):
    """Immutable revision snapshot for YouTubeReleasePackage."""

    release_package = models.ForeignKey(
        YouTubeReleasePackage, on_delete=models.CASCADE, related_name="versions"
    )
    version_number = models.PositiveIntegerField()
    source = models.CharField(max_length=64, default="manual")
    snapshot = models.JSONField(default=dict)
    created_by = models.CharField(max_length=150, blank=True, default="")
    change_note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        unique_together = ("release_package", "version_number")
        ordering = ["-version_number"]


class YouTubeReleaseAuditLog(TimestampedModel):
    """Audit trail for all YouTube Release Studio state, metadata, and approval actions."""

    release_package = models.ForeignKey(
        YouTubeReleasePackage, on_delete=models.CASCADE, related_name="audit_logs"
    )
    action = models.CharField(max_length=64, db_index=True)
    actor = models.CharField(max_length=150, blank=True, default="")
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
