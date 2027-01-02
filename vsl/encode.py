"""FFmpeg video encoder and independent ffprobe QC inspector."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, Optional


def _color_ffmpeg_flags(color_profile: str) -> list[str]:
    prof = str(color_profile).lower()
    if prof == "srgb":
        return ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "iec61966-2-1"]
    if prof == "display-p3":
        return ["-colorspace", "bt709", "-color_primaries", "smpte432", "-color_trc", "iec61966-2-1"]
    return ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def encode_sequence(
    frames_dir: Path,
    out_path: Path,
    *,
    fps_num: int,
    fps_den: int = 1,
    fmt: str = "mp4",
    codec: str = "h264",
    color_profile: str = "rec709",
    audio_wav: Optional[Path] = None,
    expected_duration_s: Optional[float] = None,
) -> Dict[str, Any]:
    """Encode PNG frame sequence (and optional WAV audio) using FFmpeg with post-encode A/V sync QC."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found in PATH.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fps_str = f"{fps_num}/{fps_den}" if fps_den != 1 else str(fps_num)
    pattern = str(frames_dir / "frame_%06d.png")

    cmd = [
        ffmpeg,
        "-y",
        "-framerate", fps_str,
        "-i", pattern,
    ]
    if audio_wav is not None and audio_wav.exists():
        cmd += ["-i", str(audio_wav)]

    color_flags = _color_ffmpeg_flags(color_profile)
    if fmt == "webm" or codec == "vp9":
        cmd += [
            "-c:v", "libvpx-vp9",
            "-pix_fmt", "yuv420p",
            "-b:v", "0",
            "-crf", "28",
            *color_flags,
        ]
        if audio_wav is not None and audio_wav.exists():
            cmd += ["-c:a", "libopus", "-b:a", "128k"]
    else:
        cmd += [
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-crf", "18",
            "-preset", "medium",
            *color_flags,
            "-movflags", "+faststart",
        ]
        if audio_wav is not None and audio_wav.exists():
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]

    cmd += [str(out_path)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg encoding failed (exit {res.returncode}):\n{res.stderr}")

    qc = inspect_media(out_path)
    av_sync = verify_av_sync(qc, expected_duration_s=expected_duration_s)
    return {"output": str(out_path), "qc": qc, "avSync": av_sync}


def inspect_media(media_path: Path) -> Dict[str, Any]:
    """Independent QC inspection via ffprobe (dimensions, duration, frame count, codec, color, audio)."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe binary not found in PATH.")
    if not media_path.exists():
        raise FileNotFoundError(f"Media file not found: {media_path}")

    cmd = [
        ffprobe,
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-count_frames",
        "-of", "json",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {res.stderr}")

    raw = json.loads(res.stdout)
    streams = raw.get("streams", [])
    fmt_info = raw.get("format", {})

    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    report: Dict[str, Any] = {
        "file": str(media_path),
        "sizeBytes": int(fmt_info.get("size", media_path.stat().st_size)),
        "formatName": fmt_info.get("format_name"),
        "durationSeconds": float(fmt_info.get("duration", 0.0)),
    }

    if vstream:
        report["video"] = {
            "codec": vstream.get("codec_name"),
            "width": int(vstream.get("width", 0)),
            "height": int(vstream.get("height", 0)),
            "pixFmt": vstream.get("pix_fmt"),
            "rFrameRate": vstream.get("r_frame_rate"),
            "nbReadFrames": int(vstream.get("nb_read_frames") or vstream.get("nb_frames") or 0),
            "colorSpace": vstream.get("color_space"),
            "colorPrimaries": vstream.get("color_primaries"),
            "colorTransfer": vstream.get("color_transfer"),
        }

    if astream:
        report["audio"] = {
            "codec": astream.get("codec_name"),
            "sampleRate": int(astream.get("sample_rate", 0)),
            "channels": int(astream.get("channels", 0)),
            "durationSeconds": float(astream.get("duration", 0.0)),
        }

    return report


def verify_av_sync(qc_report: Dict[str, Any], *, expected_duration_s: Optional[float] = None, max_drift_s: float = 0.05) -> Dict[str, Any]:
    """Check encoded video/audio duration alignment and optional expected duration tolerance."""
    issues = []
    v_dur = float(qc_report.get("durationSeconds", 0.0))
    audio = qc_report.get("audio")
    drift_s = 0.0
    if audio is not None:
        a_dur = float(audio.get("durationSeconds", 0.0))
        drift_s = abs(v_dur - a_dur)
        if drift_s > max_drift_s:
            issues.append(f"A/V duration drift {drift_s:.4f}s exceeds tolerance {max_drift_s:.4f}s.")
    if expected_duration_s is not None:
        dur_err = abs(v_dur - expected_duration_s)
        if dur_err > max_drift_s:
            issues.append(f"Container duration {v_dur:.4f}s differs from expected {expected_duration_s:.4f}s by {dur_err:.4f}s.")
    return {
        "ok": len(issues) == 0,
        "avDriftSeconds": round(drift_s, 6),
        "maxDriftSeconds": max_drift_s,
        "issues": issues,
    }
