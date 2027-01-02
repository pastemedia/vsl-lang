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


def _bs1770_k_weight_coeffs(sample_rate: int) -> Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]:
    """Return exact ITU-R BS.1770-4 Stage-1 pre-filter and Stage-2 RLB high-pass biquad coefficients for `sample_rate`."""
    import math

    if sample_rate == 48000:
        b1 = (1.53512485958697, -2.69169618940638, 1.19839281085285)
        a1 = (1.0, -1.69065929318241, 0.73248077421585)
        b2 = (1.0, -2.0, 1.0)
        a2 = (1.0, -1.99004745483398, 0.99007225036621)
        return b1, a1, b2, a2

    # Bilinear transform parameterization for arbitrary sample rates (ITU-R BS.1770-4 / Brecht De Man)
    f0_1, g_db, q_1 = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k1 = math.tan(math.pi * f0_1 / sample_rate)
    vh = 10.0 ** (g_db / 20.0)
    vb = vh ** 0.4996667741545416
    a0_1 = 1.0 + k1 / q_1 + k1 * k1
    b1 = ((vh + vb * k1 / q_1 + k1 * k1) / a0_1, 2.0 * (k1 * k1 - vh) / a0_1, (vh - vb * k1 / q_1 + k1 * k1) / a0_1)
    a1 = (1.0, 2.0 * (k1 * k1 - 1.0) / a0_1, (1.0 - k1 / q_1 + k1 * k1) / a0_1)

    f0_2, q_2 = 38.13547087602444, 0.5003270373238773
    k2 = math.tan(math.pi * f0_2 / sample_rate)
    a0_2 = 1.0 + k2 / q_2 + k2 * k2
    b2 = (1.0 / a0_2, -2.0 / a0_2, 1.0 / a0_2)
    a2 = (1.0, 2.0 * (k2 * k2 - 1.0) / a0_2, (1.0 - k2 / q_2 + k2 * k2) / a0_2)
    return b1, a1, b2, a2


def _apply_k_weighting(samples_2d: np.ndarray, sample_rate: int) -> np.ndarray:
    """Apply ITU-R BS.1770-4 K-weighting cascade via exact truncated impulse FFT convolution."""
    n = len(samples_2d)
    if n == 0:
        return samples_2d
    b1, a1, b2, a2 = _bs1770_k_weight_coeffs(sample_rate)
    ir_len = min(n, max(512, int(round(0.18 * sample_rate))))

    # Compute exact impulse response of cascaded Stage-1 + Stage-2 biquads
    ir = np.zeros(ir_len, dtype=np.float64)
    x0 = 1.0
    s1_z1 = s1_z2 = 0.0
    s2_z1 = s2_z2 = 0.0
    for i in range(ir_len):
        x = x0 if i == 0 else 0.0
        y1 = b1[0] * x + s1_z1
        s1_z1 = b1[1] * x - a1[1] * y1 + s1_z2
        s1_z2 = b1[2] * x - a1[2] * y1
        y2 = b2[0] * y1 + s2_z1
        s2_z1 = b2[1] * y1 - a2[1] * y2 + s2_z2
        s2_z2 = b2[2] * y1 - a2[2] * y2
        ir[i] = y2

    n_fft = 1 << (n + ir_len - 1).bit_length()
    h_fft = np.fft.rfft(ir, n=n_fft)
    out = np.empty_like(samples_2d, dtype=np.float32)
    for ch in range(samples_2d.shape[1]):
        x_fft = np.fft.rfft(samples_2d[:, ch].astype(np.float64), n=n_fft)
        out[:, ch] = np.fft.irfft(x_fft * h_fft, n=n_fft)[:n].astype(np.float32)
    return out


def analyze_loudness_samples(samples: Any, sample_rate: int = 48000) -> Dict[str, float]:
    """Compute peak dBFS, RMS dBFS, and ITU-R BS.1770-4 K-weighted gated integrated LUFS."""
    import math

    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return {
            "peak": 0.0,
            "peakDb": -120.0,
            "rms": 0.0,
            "rmsDb": -120.0,
            "integratedLufs": -120.0,
            "lufsApprox": -120.0,
        }
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=-1)

    peak = float(np.max(np.abs(arr)))
    rms = float(np.sqrt(np.mean(np.square(arr))))
    peak_db = 20.0 * math.log10(peak) if peak > 1e-6 else -120.0
    rms_db = 20.0 * math.log10(rms) if rms > 1e-6 else -120.0

    kw = _apply_k_weighting(arr[:, :2], max(8000, int(sample_rate)))
    power_per_sample = np.sum(np.square(kw.astype(np.float64)), axis=1)

    block_len = max(1, int(round(0.4 * sample_rate)))
    step_len = max(1, int(round(0.1 * sample_rate)))
    n = len(power_per_sample)

    if n < block_len:
        mean_z = float(np.mean(power_per_sample))
        integrated_lufs = -0.691 + 10.0 * math.log10(mean_z) if mean_z > 1e-12 else -120.0
    else:
        csum = np.concatenate([[0.0], np.cumsum(power_per_sample)])
        starts = np.arange(0, n - block_len + 1, step_len)
        block_powers = (csum[starts + block_len] - csum[starts]) / float(block_len)
        # Absolute gate at -70 LKFS
        abs_thresh = 10.0 ** ((-70.0 + 0.691) / 10.0)
        abs_gated = block_powers[block_powers > abs_thresh]
        if abs_gated.size == 0:
            integrated_lufs = -120.0
        else:
            # Relative gate at -10 LU below ungated absolute-passing average
            rel_thresh = float(np.mean(abs_gated)) * 0.1
            rel_gated = abs_gated[abs_gated > rel_thresh]
            mean_z = float(np.mean(rel_gated)) if rel_gated.size > 0 else float(np.mean(abs_gated))
            integrated_lufs = -0.691 + 10.0 * math.log10(mean_z) if mean_z > 1e-12 else -120.0

    lufs_rounded = round(integrated_lufs, 2)
    return {
        "peak": round(peak, 4),
        "peakDb": round(peak_db, 2),
        "rms": round(rms, 4),
        "rmsDb": round(rms_db, 2),
        "integratedLufs": lufs_rounded,
        "lufsApprox": lufs_rounded,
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
        out_props = outputs[0].get("properties", {})
        sample_rate = int(out_props.get("audio-rate", 48000))
        if target_lufs is None and out_props.get("target-lufs") is not None:
            target_lufs = float(out_props["target-lufs"])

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

    loudness_before = analyze_loudness_samples(mix, sample_rate=sample_rate)
    normalized = False
    if target_lufs is not None and loudness_before["integratedLufs"] > -119.0:
        gain_db = float(target_lufs) - loudness_before["integratedLufs"]
        mix = mix * (10.0 ** (gain_db / 20.0))
        normalized = True

    loudness = analyze_loudness_samples(mix, sample_rate=sample_rate)
    peak = loudness["peak"]
    clipped = peak > 1.0
    if clipped:
        diags.warning("VSL-AUDIO-003", f"Audio mix peak ({peak:.3f}) exceeded 0 dBFS; clamped to prevent wrap-around.")
        mix = np.clip(mix, -1.0, 1.0)
        loudness = analyze_loudness_samples(mix, sample_rate=sample_rate)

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
        "integratedLufs": loudness["integratedLufs"],
        "lufsApprox": loudness["lufsApprox"],
        "normalized": normalized,
        "clipped": clipped,
        "tracksMixed": mixed_count,
    }
