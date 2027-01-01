"""Frame-accurate FFmpeg video footage decoder for VSL `clip` nodes (v0.2)."""

from __future__ import annotations

from collections import OrderedDict
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
from typing import Dict, Optional, Tuple

from PIL import Image


class FootageDecoder:
    """Deterministic FFmpeg-backed frame extractor with bounded LRU cache."""

    def __init__(self, max_cached_frames: int = 64) -> None:
        self.max_cached_frames = max_cached_frames
        self._cache: OrderedDict[Tuple[str, int], Image.Image] = OrderedDict()
        self._meta_cache: Dict[str, Tuple[int, int, float]] = {}

    def _probe_video(self, path: Path) -> Tuple[int, int, float]:
        key = str(path.resolve())
        if key in self._meta_cache:
            return self._meta_cache[key]
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            raise RuntimeError("ffprobe is required to decode `clip` footage.")
        cmd = [
            ffprobe,
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate",
            "-of", "json",
            key,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"ffprobe failed on {path}: {res.stderr}")
        data = json.loads(res.stdout)
        st = data["streams"][0]
        w, h = int(st["width"]), int(st["height"])
        r_rate = st.get("r_frame_rate", "30/1")
        num, den = (int(x) for x in r_rate.split("/")) if "/" in r_rate else (int(r_rate), 1)
        fps = num / max(1, den)
        self._meta_cache[key] = (w, h, fps)
        return (w, h, fps)

    def decode_frame(self, path: Path, source_time: Fraction) -> Optional[Image.Image]:
        """Decode the frame at `source_time` (in seconds) as an RGBA Pillow Image."""
        if not path.exists():
            return None
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None

        w, h, src_fps = self._probe_video(path)
        t_sec = max(0.0, float(source_time))
        # Quantize to source frame index for deterministic cache hits
        src_frame_idx = int(t_sec * src_fps + 1e-6)
        cache_key = (str(path.resolve()), src_frame_idx)

        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]

        exact_t = src_frame_idx / max(1e-6, src_fps)
        cmd = [
            ffmpeg,
            "-v", "error",
            "-ss", f"{exact_t:.6f}",
            "-i", str(path),
            "-frames:v", "1",
            "-f", "rawvideo",
            "-pix_fmt", "rgba",
            "pipe:1",
        ]
        res = subprocess.run(cmd, capture_output=True, check=False)
        expected = w * h * 4
        if res.returncode != 0 or len(res.stdout) < expected:
            return None

        img = Image.frombytes("RGBA", (w, h), res.stdout[:expected])
        self._cache[cache_key] = img
        if len(self._cache) > self.max_cached_frames:
            self._cache.popitem(last=False)
        return img
