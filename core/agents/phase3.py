import json
import logging
import math
from pathlib import Path
import shutil
import struct
import subprocess
from typing import Any
import wave
from django.conf import settings
from django.db.models import Max
from django.utils import timezone

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.lyria_provider import LyriaMusicProvider
from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    SongIdea,
)
from studio.security import redact_sensitive_text
from studio.storage import ensure_media_directories

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)

MUSIC_DIRECTION_KEYS = (
    "song_identity",
    "language",
    "genre",
    "subgenre",
    "emotional_atmosphere",
    "target_audience",
    "vocal_preference",
    "vocal_range_and_delivery",
    "tempo_bpm",
    "key_recommendation",
    "instrumentation",
    "intro_arrangement",
    "verse_arrangement",
    "pre_chorus_arrangement",
    "chorus_arrangement",
    "bridge_arrangement",
    "final_chorus_arrangement",
    "outro_arrangement",
    "production_quality",
    "mixing_direction",
    "mastering_direction",
    "target_duration_seconds",
    "negative_instructions",
)


def is_placeholder_lyrics(lv: LyricsVersion | None) -> bool:
    """Return True if a LyricsVersion is an auto-created placeholder rather than genuine lyrics."""
    if lv is None:
        return False
    sections = lv.structured_sections if isinstance(lv.structured_sections, dict) else {}
    if sections.get("is_placeholder"):
        return True
    if lv.model_used == "placeholder_pending_lyrics":
        return True
    content_clean = (lv.content or "").strip()
    return content_clean in (
        "",
        "Instrumental / Gemini manual audio import",
        "Instrumental / Pending Lyrics (Placeholder - not valid for lyrics approval)",
    )


def verify_lyrics_prerequisite(
    project: ProductionProject,
    lyrics_version: LyricsVersion | None = None,
) -> tuple[LyricsVersion | None, str]:
    """
    Verify that music generation has an approved, non-placeholder LyricsVersion belonging to `project`
    whose latest passing LyricsValidation scored >= 85.
    """
    lv = lyrics_version or project.lyrics_versions.filter(is_approved=True).first()
    if not lv:
        return None, "An approved LyricsVersion is required before music generation."
    if lv.project_id != project.pk:
        return None, "Selected LyricsVersion does not belong to this project."
    if is_placeholder_lyrics(lv):
        return None, "Placeholder lyrics cannot be treated as valid approved lyrics."
    if not lv.is_approved:
        return None, "Selected LyricsVersion must be approved before music generation."

    latest_val = lv.validations.first()
    if not latest_val or not latest_val.passed or latest_val.overall_score < 85.0:
        return None, "LyricsVersion must pass LyricsValidation with a score of at least 85."
    return lv, ""


def _build_default_music_direction(
    project: ProductionProject,
    song_idea: SongIdea | None,
    lyrics_version: LyricsVersion,
    preferences: dict[str, Any],
) -> dict[str, Any]:
    genre = preferences.get("genre") or (song_idea.genre if song_idea else project.target_genre) or "Indie Pop"
    bpm = int(preferences.get("bpm") or (song_idea.bpm_recommendation if song_idea else 92))
    duration = int(
        preferences.get("target_duration_seconds")
        or (song_idea.target_duration_seconds if song_idea else 180)
    )
    instruments = preferences.get("instruments") or ["warm piano", "analog synth pad", "subtle bass", "crisp drums"]
    vocal = preferences.get("vocal_style") or "expressive warm lead vocal"
    mood = preferences.get("mood") or (song_idea.mood if song_idea else "Atmospheric")

    return {
        "song_identity": song_idea.song_title if song_idea else project.title,
        "language": lyrics_version.language,
        "genre": genre,
        "subgenre": preferences.get("subgenre", f"Modern {genre}"),
        "emotional_atmosphere": f"{mood}; {song_idea.emotional_theme if song_idea else 'deeply expressive'}",
        "target_audience": song_idea.target_audience if song_idea else "Global YouTube music listeners",
        "vocal_preference": preferences.get("vocal_preference", vocal),
        "vocal_range_and_delivery": f"Clear, intimate phrasing in {lyrics_version.language}, building dynamically in choruses",
        "tempo_bpm": bpm,
        "key_recommendation": preferences.get("key_recommendation", "A minor"),
        "instrumentation": instruments,
        "intro_arrangement": "Atmospheric ambient texture with soft harmonic motif introducing the mood.",
        "verse_arrangement": "Intimate vocal over sparse instrumentation leaving space for storytelling.",
        "pre_chorus_arrangement": "Subtle rhythmic pulse and rising harmonic tension.",
        "chorus_arrangement": "Full lush arrangement, layered harmonies, memorable melodic hook.",
        "bridge_arrangement": "Dynamic breakdown stripping back to core instrument before emotional swell.",
        "final_chorus_arrangement": "Peak emotional intensity with soaring lead vocal and full stereo width.",
        "outro_arrangement": "Gentle fade with lingering melodic motif and ambient tail.",
        "production_quality": "Studio-grade clarity, balanced transient response, zero distortion.",
        "mixing_direction": "Lead vocal centered and upfront; wide stereo pads and controlled low-end.",
        "mastering_direction": "Balanced modern streaming loudness (-14 LUFS target) with preserved dynamics.",
        "target_duration_seconds": duration,
        "negative_instructions": "Avoid harsh clipping, muddy bass, robotic phrasing, or altering supplied lyrics.",
    }


def generate_music_direction(
    project: ProductionProject,
    lyrics_version: LyricsVersion,
    song_idea: SongIdea | None = None,
    preferences: dict[str, Any] | None = None,
    gemini_provider: GeminiProvider | None = None,
) -> dict[str, Any]:
    """Generate structured 23-field music direction, using Gemini when configured."""
    prefs = preferences or {}
    fallback = _build_default_music_direction(project, song_idea, lyrics_version, prefs)

    if not getattr(settings, "GEMINI_API_KEY", None) and gemini_provider is None:
        return fallback

    provider = gemini_provider or GeminiProvider()
    system_instruction = (
        "You are a senior Music Producer for Midnight Echo AI Studio. "
        "Return ONLY valid JSON containing these exact 23 keys: "
        + ", ".join(MUSIC_DIRECTION_KEYS)
        + ". Never rewrite or alter the supplied lyrics."
    )
    prompt = (
        f"Project: {project.title}\n"
        f"Language: {lyrics_version.language}\n"
        f"Concept: {song_idea.song_title if song_idea else project.title}\n"
        f"Musical Direction Hint: {song_idea.musical_direction if song_idea else project.creative_brief}\n"
        f"Preferences: {json.dumps(prefs)}\n"
        f"Lyrics Structure Sections: {list((lyrics_version.structured_sections or {}).keys())}\n"
        "Generate the complete 23-field music direction JSON."
    )
    try:
        data = provider.generate_json(prompt=prompt, system_instruction=system_instruction, temperature=0.5)
        if isinstance(data, dict):
            merged = {**fallback}
            for key in MUSIC_DIRECTION_KEYS:
                if key in data and data[key] not in (None, ""):
                    merged[key] = data[key]
            # Apply explicit user preferences over AI suggestions
            if prefs.get("genre"):
                merged["genre"] = prefs["genre"]
            if prefs.get("bpm"):
                merged["tempo_bpm"] = int(prefs["bpm"])
            if prefs.get("vocal_style"):
                merged["vocal_preference"] = prefs["vocal_style"]
            if prefs.get("target_duration_seconds"):
                merged["target_duration_seconds"] = int(prefs["target_duration_seconds"])
            return merged
    except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
        logger.warning("Gemini music direction generation fell back to structured defaults: %s", exc)
    return fallback


def build_lyria_prompt(
    lyrics_version: LyricsVersion,
    music_direction: dict[str, Any],
) -> str:
    """
    Construct a detailed English Lyria prompt embedding the exact approved lyrics
    in their original language.
    """
    instruments = music_direction.get("instrumentation", [])
    inst_str = ", ".join(instruments) if isinstance(instruments, list) else str(instruments)

    return (
        f"Produce a complete studio-quality {music_direction.get('genre')} "
        f"({music_direction.get('subgenre')}) song titled '{music_direction.get('song_identity')}'.\n"
        f"Language: {lyrics_version.language}.\n"
        f"Tempo: {music_direction.get('tempo_bpm')} BPM. Key: {music_direction.get('key_recommendation')}.\n"
        f"Target Duration: {music_direction.get('target_duration_seconds')} seconds.\n"
        f"Emotional Atmosphere: {music_direction.get('emotional_atmosphere')}.\n"
        f"Vocal Style & Delivery: {music_direction.get('vocal_preference')} — "
        f"{music_direction.get('vocal_range_and_delivery')}.\n"
        f"Instrumentation: {inst_str}.\n"
        f"Arrangement:\n"
        f"- Intro: {music_direction.get('intro_arrangement')}\n"
        f"- Verse: {music_direction.get('verse_arrangement')}\n"
        f"- Pre-Chorus: {music_direction.get('pre_chorus_arrangement')}\n"
        f"- Chorus: {music_direction.get('chorus_arrangement')}\n"
        f"- Bridge: {music_direction.get('bridge_arrangement')}\n"
        f"- Final Chorus: {music_direction.get('final_chorus_arrangement')}\n"
        f"- Outro: {music_direction.get('outro_arrangement')}\n"
        f"Production & Mixing: {music_direction.get('production_quality')} "
        f"{music_direction.get('mixing_direction')} {music_direction.get('mastering_direction')}\n"
        f"Negative Instructions: {music_direction.get('negative_instructions')}\n\n"
        f"CRITICAL LYRICS INSTRUCTIONS:\n"
        f"- Sing the supplied lyrics below verbatim.\n"
        f"- Preserve the original language ({lyrics_version.language}).\n"
        f"- Do NOT replace, paraphrase, translate, or invent new lyrics.\n"
        f"- Follow the requested song structure and emotional progression.\n\n"
        f"APPROVED LYRICS:\n{lyrics_version.content}"
    )


def get_generation_dir(project: ProductionProject, generation: MusicGeneration) -> Path:
    """Return the version-isolated directory media/audio/<project_id>/<generation_id>/."""
    ensure_media_directories()
    target = Path(settings.MEDIA_ROOT) / "audio" / str(project.production_id) / str(generation.generation_id)
    target.mkdir(parents=True, exist_ok=True)
    return target


class MusicProductionAgent(BaseAgent):
    name = "MusicProductionAgent"
    stage = PipelineState.MUSIC_GENERATION
    provider_name = "lyria"
    target_phase = 3
    description = "Generates music direction, Lyria prompt, and audio tracks from approved lyrics."

    def __init__(
        self,
        lyria_provider: LyriaMusicProvider | None = None,
        gemini_provider: GeminiProvider | None = None,
    ) -> None:
        self.lyria_provider = lyria_provider or LyriaMusicProvider()
        self.gemini_provider = gemini_provider

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}

        lyrics_id = payload.get("lyrics_version_id")
        requested_lv = (
            LyricsVersion.objects.filter(pk=lyrics_id).first()
            if lyrics_id
            else None
        )
        if lyrics_id and not requested_lv:
            return AgentResult(success=False, error_message="Specified LyricsVersion does not exist.")

        lyrics_version, gate_err = verify_lyrics_prerequisite(project, requested_lv)
        if not lyrics_version:
            return AgentResult(success=False, error_message=gate_err)

        idempotency_key = payload.get("idempotency_key")
        if idempotency_key:
            existing = MusicGeneration.objects.filter(idempotency_key=idempotency_key).first()
            if existing:
                return AgentResult(
                    success=existing.status == ExecutionStatus.COMPLETED,
                    output_payload={
                        "music_generation_id": existing.pk,
                        "version_number": existing.version_number,
                        "status": existing.status,
                        "idempotent_replay": True,
                    },
                    error_message=existing.error_message,
                    logs=f"Idempotent replay of MusicGeneration #{existing.pk}.",
                )

        song_idea = lyrics_version.song_idea or project.song_ideas.filter(is_selected=True).first()
        custom_direction = payload.get("music_direction")
        if isinstance(custom_direction, dict) and custom_direction:
            music_direction = custom_direction
        else:
            music_direction = generate_music_direction(
                project=project,
                lyrics_version=lyrics_version,
                song_idea=song_idea,
                preferences=payload,
                gemini_provider=self.gemini_provider,
            )

        prompt_text = build_lyria_prompt(lyrics_version, music_direction)
        max_ver = project.music_generations.aggregate(m=Max("version_number"))["m"] or 0
        next_ver = max_ver + 1

        generation = MusicGeneration.objects.create(
            project=project,
            lyrics_version=lyrics_version,
            version_number=next_ver,
            provider_name=self.lyria_provider.name,
            model_used=payload.get("model") or self.lyria_provider.model,
            idempotency_key=idempotency_key,
            genre=str(music_direction.get("genre", "Indie"))[:100],
            bpm=int(music_direction.get("tempo_bpm", 90)),
            vocal_style=str(music_direction.get("vocal_preference", ""))[:120],
            instruments=music_direction.get("instrumentation", []),
            mood=str(music_direction.get("emotional_atmosphere", ""))[:100],
            production_instructions=str(payload.get("production_instructions", "")),
            music_direction=music_direction,
            generation_prompt=prompt_text,
            target_duration_seconds=int(music_direction.get("target_duration_seconds", 180)),
            status=ExecutionStatus.RUNNING,
            attempt_number=int(payload.get("attempt_number", 1)),
            started_at=timezone.now(),
        )

        gen_dir = get_generation_dir(project, generation)
        direction_path = gen_dir / "music_direction.json"
        prompt_path = gen_dir / "generation_prompt.txt"
        direction_path.write_text(json.dumps(music_direction, indent=2), encoding="utf-8")
        prompt_path.write_text(prompt_text, encoding="utf-8")

        try:
            result = self.lyria_provider.generate_music(
                {
                    "prompt": prompt_text,
                    "destination_dir": str(gen_dir),
                    "model": generation.model_used,
                }
            )
            metadata_path = gen_dir / "metadata.json"
            safe_meta = {
                "request_id": result.get("request_id", ""),
                "model": result.get("model", generation.model_used),
                "mime_type": result.get("mime_type", ""),
                "file_size_bytes": result.get("file_size_bytes", 0),
                "provider_metadata": result.get("metadata", {}),
            }
            metadata_path.write_text(json.dumps(safe_meta, indent=2), encoding="utf-8")

            generation.external_job_id = result.get("request_id", "")
            generation.audio_file_path = result.get("file_path", "")
            generation.mime_type = result.get("mime_type", "")
            generation.file_size_bytes = int(result.get("file_size_bytes", 0))
            generation.provider_metadata = safe_meta
            generation.status = ExecutionStatus.COMPLETED
            generation.completed_at = timezone.now()
            generation.save()

            return AgentResult(
                success=True,
                output_payload={
                    "music_generation_id": generation.pk,
                    "version_number": generation.version_number,
                    "request_id": generation.external_job_id,
                    "file_path": generation.audio_file_path,
                    "mime_type": generation.mime_type,
                },
                generated_files=[str(direction_path), str(prompt_path), generation.audio_file_path],
                logs=f"MusicGeneration v{generation.version_number} completed via {generation.model_used}.",
            )
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            safe_err = redact_sensitive_text(str(exc))
            generation.status = ExecutionStatus.FAILED
            generation.error_message = safe_err
            generation.completed_at = timezone.now()
            generation.save(update_fields=["status", "error_message", "completed_at", "updated_at"])
            return AgentResult(
                success=False,
                output_payload={
                    "music_generation_id": generation.pk,
                    "version_number": generation.version_number,
                    "status": ExecutionStatus.FAILED,
                },
                error_message=safe_err,
                logs=f"MusicGeneration v{generation.version_number} failed: {safe_err}",
            )


def build_ffmpeg_audio_normalize_cmd(
    ffmpeg_bin: str,
    input_path: str,
    output_path: str,
    target_i: float = -14.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
) -> list[str]:
    """Construct FFmpeg command for EBU R128 loudness normalization."""
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        input_path,
        "-af",
        f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}",
        "-ar",
        "44100",
        output_path,
    ]


def _analyze_wav_pcm(file_path: Path) -> dict[str, Any]:
    """Pure-Python WAV/PCM technical analyzer (works with or without FFmpeg)."""
    with wave.open(str(file_path), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        if sample_rate <= 0 or channels <= 0 or n_frames <= 0:
            raise ValueError("WAV file has zero frames or invalid stream parameters.")
        raw = wf.readframes(n_frames)

    if sample_width not in (1, 2, 4):
        raise ValueError(f"Unsupported WAV sample width: {sample_width} bytes.")

    duration = n_frames / float(sample_rate)
    max_int = float((1 << (8 * sample_width - 1)) - 1) if sample_width > 1 else 127.0

    fmt_char = {1: "B", 2: "h", 4: "i"}[sample_width]
    total_samples = len(raw) // sample_width
    if total_samples == 0:
        raise ValueError("WAV file contains no audio samples.")

    samples = struct.unpack(f"<{total_samples}{fmt_char}", raw[: total_samples * sample_width])
    if sample_width == 1:
        samples = tuple(s - 128 for s in samples)

    peak_abs = 0.0
    sum_sq = 0.0
    clipped_count = 0
    silent_count = 0
    zero_crossings = 0
    prev_sign = 0

    ch_sum_sq = [0.0] * channels
    for idx, s in enumerate(samples):
        norm = abs(s) / max_int
        if norm > peak_abs:
            peak_abs = norm
        sum_sq += norm * norm
        ch_sum_sq[idx % channels] += norm * norm
        if norm >= 0.99:
            clipped_count += 1
        if norm < 0.001:
            silent_count += 1
        sign = 1 if s >= 0 else -1
        if idx > 0 and sign != prev_sign:
            zero_crossings += 1
        prev_sign = sign

    rms = math.sqrt(sum_sq / total_samples)
    peak_db = 20.0 * math.log10(peak_abs) if peak_abs > 1e-9 else -120.0
    rms_db = 20.0 * math.log10(rms) if rms > 1e-9 else -120.0
    clipping_pct = (clipped_count / total_samples) * 100.0
    silence_pct = (silent_count / total_samples) * 100.0
    dynamic_range_db = max(0.0, peak_db - rms_db)
    zcr = zero_crossings / float(total_samples)

    channel_balance_db = 0.0
    if channels >= 2:
        per_ch = total_samples // channels
        if per_ch > 0:
            rms_l = math.sqrt(ch_sum_sq[0] / per_ch)
            rms_r = math.sqrt(ch_sum_sq[1] / per_ch)
            db_l = 20.0 * math.log10(rms_l) if rms_l > 1e-9 else -120.0
            db_r = 20.0 * math.log10(rms_r) if rms_r > 1e-9 else -120.0
            channel_balance_db = abs(db_l - db_r)

    return {
        "duration_seconds": round(duration, 3),
        "sample_rate": sample_rate,
        "channels": channels,
        "peak_amplitude_db": round(peak_db, 2),
        "rms_loudness_db": round(rms_db, 2),
        "clipping_percentage": round(clipping_pct, 3),
        "silence_percentage": round(silence_pct, 3),
        "dynamic_range_db": round(dynamic_range_db, 2),
        "channel_balance_db": round(channel_balance_db, 2),
        "zero_crossing_rate": round(zcr, 4),
    }


def _run_ffprobe(file_path: Path) -> dict[str, Any] | None:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise ValueError(f"ffprobe failed to decode audio: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


class AudioValidationAgent(BaseAgent):
    name = "AudioValidationAgent"
    stage = PipelineState.AUDIO_VALIDATION
    provider_name = "ffprobe"
    target_phase = 3
    description = "Measures objective audio integrity, clipping, silence gaps, and duration."

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        gen_id = (context.input_payload or {}).get("music_generation_id")
        generation = (
            project.music_generations.filter(pk=gen_id).first()
            if gen_id
            else project.music_generations.filter(status=ExecutionStatus.COMPLETED).first()
        )
        if not generation:
            return AgentResult(success=False, error_message="No MusicGeneration found to validate.")

        audio_path = Path(generation.audio_file_path) if generation.audio_file_path else None
        critical_errors: list[str] = []
        warnings: list[str] = []
        metrics: dict[str, Any] = {"ffprobe_available": bool(shutil.which("ffprobe"))}

        if not audio_path or not audio_path.exists() or not audio_path.is_file():
            critical_errors.append("Audio file does not exist on disk.")
        elif audio_path.stat().st_size == 0:
            critical_errors.append("Audio file is empty (0 bytes).")

        analysis: dict[str, Any] = {}
        if not critical_errors and audio_path is not None:
            try:
                if audio_path.suffix.lower() == ".wav":
                    analysis = _analyze_wav_pcm(audio_path)
                else:
                    probe = _run_ffprobe(audio_path)
                    if probe is None:
                        critical_errors.append(
                            f"Cannot decode non-WAV format '{audio_path.suffix}' because ffprobe is not installed."
                        )
                    else:
                        streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]
                        if not streams:
                            critical_errors.append("No audio stream found in file.")
                        else:
                            s0 = streams[0]
                            analysis = {
                                "duration_seconds": float(probe.get("format", {}).get("duration", 0.0)),
                                "sample_rate": int(s0.get("sample_rate", 0)),
                                "channels": int(s0.get("channels", 0)),
                                "peak_amplitude_db": None,
                                "rms_loudness_db": None,
                                "clipping_percentage": 0.0,
                                "silence_percentage": 0.0,
                                "dynamic_range_db": None,
                                "channel_balance_db": 0.0,
                                "zero_crossing_rate": None,
                            }
            except Exception as exc:
                critical_errors.append(f"Corrupt or undecodable audio file: {exc}")

        max_clip = getattr(settings, "AUDIO_MAX_CLIPPING_PERCENT", 2.0)
        max_silence = getattr(settings, "AUDIO_MAX_SILENCE_PERCENT", 35.0)
        min_score = getattr(settings, "AUDIO_MIN_TECHNICAL_SCORE", 75.0)

        clipping_pct = float(analysis.get("clipping_percentage", 0.0))
        silence_pct = float(analysis.get("silence_percentage", 0.0))
        duration = float(analysis.get("duration_seconds", 0.0))
        sample_rate = int(analysis.get("sample_rate", 0))
        channels = int(analysis.get("channels", 0))

        clipping_detected = clipping_pct > max_clip
        silence_detected = silence_pct >= 99.0 or silence_pct > max_silence
        if silence_pct >= 99.0 and not critical_errors:
            critical_errors.append("Digital silence detected across the entire audio file.")
        elif silence_detected:
            warnings.append(f"High silence percentage detected ({silence_pct:.2f}% > {max_silence}%).")

        if clipping_detected:
            warnings.append(f"Clipping detected ({clipping_pct:.2f}% > {max_clip}%).")

        duration_assessment = "ok"
        if duration <= 0.5 and not critical_errors:
            critical_errors.append("Audio duration is too short (< 0.5s).")
            duration_assessment = "too_short"
        elif generation.target_duration_seconds and duration < generation.target_duration_seconds * 0.4:
            warnings.append(
                f"Audio duration ({duration:.1f}s) is significantly shorter than target ({generation.target_duration_seconds}s)."
            )
            duration_assessment = "shorter_than_target"

        score = 100.0
        if critical_errors:
            score = 0.0
        else:
            if clipping_detected:
                score -= min(30.0, clipping_pct * 5.0)
            if silence_detected:
                score -= min(30.0, silence_pct * 0.5)
            if duration_assessment == "shorter_than_target":
                score -= 10.0
            score = round(max(0.0, score), 2)

        file_integrity_ok = len(critical_errors) == 0
        passed = file_integrity_ok and score >= min_score and not clipping_detected and silence_pct < 99.0

        metrics.update(analysis)
        gen_dir = get_generation_dir(project, generation)
        report_path = gen_dir / "validation_report.json"
        report_payload = {
            "music_generation_id": generation.pk,
            "file_integrity_ok": file_integrity_ok,
            "overall_score": score,
            "passed": passed,
            "duration_assessment": duration_assessment,
            "lyric_verification_status": "unavailable",
            "warnings": warnings,
            "critical_errors": critical_errors,
            "metrics": metrics,
        }
        report_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")

        validation = AudioValidation.objects.create(
            music_generation=generation,
            file_integrity_ok=file_integrity_ok,
            duration_seconds=duration,
            sample_rate=sample_rate,
            channels=channels,
            peak_amplitude_db=analysis.get("peak_amplitude_db"),
            rms_loudness_db=analysis.get("rms_loudness_db"),
            clipping_detected=clipping_detected,
            clipping_percentage=clipping_pct,
            silence_gaps_detected=silence_detected,
            silence_percentage=silence_pct,
            overall_score=score,
            passed=passed,
            warnings=warnings,
            critical_errors=critical_errors,
            duration_assessment=duration_assessment,
            lyric_verification_status="unavailable",
            metrics=metrics,
            report_file_path=str(report_path),
        )

        if file_integrity_ok:
            generation.duration_seconds = duration
            generation.sample_rate = sample_rate
            generation.channels = channels
            generation.save(update_fields=["duration_seconds", "sample_rate", "channels", "updated_at"])

        return AgentResult(
            success=True,
            output_payload={
                "validation_id": validation.pk,
                "music_generation_id": generation.pk,
                "passed": passed,
                "overall_score": score,
                "lyric_verification_status": "unavailable",
                "critical_errors": critical_errors,
                "warnings": warnings,
            },
            validation_score=score,
            generated_files=[str(report_path)],
            logs=f"AudioValidation #{validation.pk}: score={score}, passed={passed}.",
        )
