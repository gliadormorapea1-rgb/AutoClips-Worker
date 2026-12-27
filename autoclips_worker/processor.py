import json
import os
import subprocess
import uuid
from pathlib import Path

MODEL_NAME = os.getenv("AUTOCLIPS_WHISPER_MODEL", "base")
_model = None


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return result.stdout


def probe_duration(path: Path) -> float:
    raw = _run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path)
    ])
    duration = float(json.loads(raw)["format"]["duration"])
    if duration <= 0:
        raise ValueError("The source video has an invalid duration.")
    return duration


def choose_highlight_window(
    segments: list[dict], duration: float, target: float = 60.0
) -> tuple[float, float]:
    """Choose a continuous window with dense recognized speech."""
    length = min(target, duration)
    if length < 8:
        raise ValueError("The source video must be at least 8 seconds long.")
    if not segments:
        raise ValueError("No speech was detected; an automatically captioned clip cannot be made.")

    latest = max(0.0, duration - length)
    candidates = {0.0, latest}
    t = 0.0
    while t <= latest:
        candidates.add(round(t, 2))
        t += 5.0

    def score(start: float) -> float:
        end = start + length
        speech = 0.0
        chars = 0
        for seg in segments:
            overlap = max(0.0, min(end, seg["end"]) - max(start, seg["start"]))
            if overlap:
                speech += overlap
                chars += len(seg["text"].strip())
        return speech + min(chars, 500) * 0.002

    best = max(candidates, key=score)
    if score(best) <= 0:
        raise ValueError("No usable speech was found in the source video.")
    return best, length


def _srt_timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def _wrap_caption(text: str, width: int = 42) -> str:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return "\n".join(lines[:2])


def write_srt(segments: list[dict], start: float, length: float, path: Path) -> None:
    end = start + length
    entries = []
    for index, seg in enumerate(segments, start=1):
        left = max(start, seg["start"])
        right = min(end, seg["end"])
        caption = seg["text"].strip()
        if right <= left or not caption:
            continue
        entries.append(
            f"{len(entries) + 1}\n{_srt_timestamp(left - start)} --> "
            f"{_srt_timestamp(right - start)}\n{_wrap_caption(caption)}\n"
        )
    if not entries:
        raise ValueError("No subtitles overlap the selected clip.")
    path.write_text("\n".join(entries), encoding="utf-8")


def _transcribe(path: Path) -> list[dict]:
    global _model
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc

    if _model is None:
        _model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8")
    segments, _info = _model.transcribe(
        str(path), language="ar", vad_filter=True, beam_size=3
    )
    return [
        {"start": float(seg.start), "end": float(seg.end), "text": seg.text}
        for seg in segments if seg.end > seg.start and seg.text.strip()
    ]


def create_vertical_clip(
    source: Path,
    output_dir: Path,
    target_seconds: float = 60.0,
    max_source_seconds: float = 900.0,
) -> Path:
    """Create a preview from an existing local file; never fetches remote content."""
    source = source.expanduser().resolve()
    output_dir = output_dir.expanduser().resolve()
    if not source.is_file():
        raise ValueError("Input must be an existing local video file.")
    if source.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
        raise ValueError("Unsupported video file extension.")

    duration = probe_duration(source)
    if duration > max_source_seconds:
        raise ValueError(f"Source video exceeds the {max_source_seconds:.0f}-second limit.")

    transcript = _transcribe(source)
    start, length = choose_highlight_window(transcript, duration, target_seconds)

    output_dir.mkdir(parents=True, exist_ok=True)
    clip_id = uuid.uuid4().hex
    subtitle_path = output_dir / f"{clip_id}.srt"
    output_path = output_dir / f"{clip_id}.mp4"
    try:
        write_srt(transcript, start, length, subtitle_path)
        subtitle_filter_path = str(subtitle_path).replace("\\", "/").replace(":", "\\:")
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,"
            f"subtitles='{subtitle_filter_path}':"
            "force_style='FontName=Noto Sans Arabic,FontSize=18,"
            "Bold=1,Outline=2,Shadow=1,Alignment=2,MarginV=120'"
        )
        _run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{length:.3f}",
            "-vf", vf, "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", str(output_path)
        ])
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce a valid clip.")
        return output_path
    finally:
        subtitle_path.unlink(missing_ok=True)
