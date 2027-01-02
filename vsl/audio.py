"""Timed audio track mixer with trim, gain, fades, and clipping diagnostics."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import wave

import numpy as np

from .diagnostics import DiagnosticBag
from .security import resolve_under_root


def _rat_to_samples(d: Dict[str, Any], sample_rate: int) -> int:
    frac = Fraction(int(d.get("num", 0)), int(d.get("den", 1)))
    return int(round(frac * sample_rate))


def analyze_loudness_samples(samples: Any) -> Dict[str, float]:
    """Compute peak dBFS, RMS dBFS, and approximate integrated LUFS for stereo float32 samples."""
    import math

    if len(samples) == 0:
        return {"peak": 0.0, "peakDb": -120.0, "rms": 0.0, "rmsDb": -120.0, "lufsApprox": -120.0}
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    peak_db = 20.0 * math.log10(peak) if peak > 1e-6 else -120.0
    rms_db = 20.0 * math.log10(rms) if rms > 1e-6 else -120.0
    # Stereo sum power offset approximation aligned with BS.1770 (-0.691 dB weighting bias)
    lufs_approx = rms_db - 0.691
    return {
        "peak": round(peak, 4),
        "peakDb": round(peak_db, 2),
        "rms": round(rms, 4),
        "rmsDb": round(rms_db, 2),
        "lufsApprox": round(lufs_approx, 2),
    }


def mix_audio_tracks(
    vir: Dict[str, Any],
    base_dir: Path,
    out_wav: Path,
    diags: Optional[DiagnosticBag] = None,
    target_lufs: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Mix all VIR audio tracks into a 16-bit stereo WAV at the declared audio-rate."""
    tracks = vir.get("audio", [])
    if not tracks:
        return None

    if diags is None:
        diags = DiagnosticBag()

    outputs = vir.get("outputs", [])
    sample_rate = 48000
    if outputs:
        sample_rate = int(outputs[0].get("properties", {}).get("audio-rate", 48000))

    total_samples = _rat_to_samples(vir["project"]["duration"], sample_rate)
    mix = np.zeros((total_samples, 2), dtype=np.float32)

    mixed_count = 0
    for tr in tracks:
        props = tr.get("properties", {})
        src = props.get("src")
        if not isinstance(src, dict) or not src.get("path"):
            continue
        try:
            wav_path = resolve_under_root(base_dir, src["path"])
        except ValueError as exc:
            diags.warning("VSL-AUDIO-004", f"Unsafe audio asset path rejected: {exc}", related_target=tr["id"])
            continue
        if not wav_path.exists():
            diags.warning("VSL-AUDIO-001", f"Audio asset missing: {src['path']}", related_target=tr["id"])
            continue

        with wave.open(str(wav_path), "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())

        if sw != 2:
            diags.warning("VSL-AUDIO-002", f"Only 16-bit PCM WAV supported directly (got {sw * 8}-bit).", related_target=tr["id"])
            continue

        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if n_ch == 1:
            arr = np.stack([arr, arr], axis=-1)
        else:
            arr = arr.reshape(-1, n_ch)[:, :2]

        # Simple linear resample if source sample rate differs
        if sr != sample_rate and len(arr) > 1:
            new_len = int(round(Fraction(len(arr) * sample_rate, sr)))
            xp = np.linspace(0, len(arr) - 1, len(arr))
            xnew = np.linspace(0, len(arr) - 1, new_len)
            arr = np.stack([np.interp(xnew, xp, arr[:, 0]), np.interp(xnew, xp, arr[:, 1])], axis=-1).astype(np.float32)

        trim_s = _rat_to_samples(props.get("trim-start", {"num": 0, "den": 1}), sample_rate)
        arr = arr[trim_s:]

        dur_prop = props.get("duration")
        if dur_prop is not None:
            max_len = _rat_to_samples(dur_prop, sample_rate)
            arr = arr[:max_len]

        gain = float(props.get("gain", 1.0))
        arr = arr * gain

        # Fades
        fi_n = min(len(arr), _rat_to_samples(props.get("fade-in", {"num": 0, "den": 1}), sample_rate))
        fo_n = min(len(arr), _rat_to_samples(props.get("fade-out", {"num": 0, "den": 1}), sample_rate))
        if fi_n > 0:
            arr[:fi_n] *= np.linspace(0.0, 1.0, fi_n, dtype=np.float32)[:, None]
        if fo_n > 0:
            arr[-fo_n:] *= np.linspace(1.0, 0.0, fo_n, dtype=np.float32)[:, None]

        start_idx = _rat_to_samples(props.get("start", {"num": 0, "den": 1}), sample_rate)
        end_idx = min(total_samples, start_idx + len(arr))
        if start_idx < total_samples and end_idx > start_idx:
            mix[start_idx:end_idx] += arr[: end_idx - start_idx]
            mixed_count += 1

    loudness_before = analyze_loudness_samples(mix)
    normalized = False
    if target_lufs is not None and loudness_before["rms"] > 1e-6:
        gain_db = float(target_lufs) - loudness_before["lufsApprox"]
        mix = mix * (10.0 ** (gain_db / 20.0))
        normalized = True

    loudness = analyze_loudness_samples(mix)
    peak = loudness["peak"]
    clipped = peak > 1.0
    if clipped:
        diags.warning("VSL-AUDIO-003", f"Audio mix peak ({peak:.3f}) exceeded 0 dBFS; clamped to prevent wrap-around.")
        mix = np.clip(mix, -1.0, 1.0)
        loudness = analyze_loudness_samples(mix)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.rint(mix * 32767.0).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())

    return {
        "path": str(out_wav),
        "sampleRate": sample_rate,
        "channels": 2,
        "samples": total_samples,
        "peak": loudness["peak"],
        "peakDb": loudness["peakDb"],
        "rmsDb": loudness["rmsDb"],
        "lufsApprox": loudness["lufsApprox"],
        "normalized": normalized,
        "clipped": clipped,
        "tracksMixed": mixed_count,
    }
