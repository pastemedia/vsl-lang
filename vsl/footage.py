"""Frame-accurate FFmpeg video footage decoder for VSL `clip` nodes (v0.3+)."""

from __future__ import annotations

from collections import OrderedDict
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
from typing import Dict, Iterator, Optional, Tuple

from PIL import Image


class FootageDecoder:
    """Deterministic FFmpeg-backed frame extractor with rational timestamps, bounded LRU cache, and streaming helper."""

    def __init__(self, max_cached_frames: int = 64) -> None:
        self.max_cached_frames = max_cached_frames
        self._cache: OrderedDict[Tuple[str, int], Image.Image] = OrderedDict()
        self._meta_cache: Dict[str, Tuple[int, int, Fraction]] = {}

    def _probe_video(self, path: Path) -> Tuple[int, int, Fraction]:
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
        r_rate = str(st.get("r_frame_rate", "30/1"))
        if "/" in r_rate:
            num_s, den_s = r_rate.split("/", 1)
            fps_frac = Fraction(int(num_s), max(1, int(den_s)))
        else:
            fps_frac = Fraction(int(r_rate), 1)
        self._meta_cache[key] = (w, h, fps_frac)
        return (w, h, fps_frac)

    def decode_frame(self, path: Path, source_time: Fraction) -> Optional[Image.Image]:
        """Decode the frame at exact rational `source_time` (seconds) as an RGBA Pillow Image."""
        if not path.exists():
            return None
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None

        w, h, src_fps = self._probe_video(path)
        t_frac = max(Fraction(0, 1), source_time)
        # Exact rational frame index without float accumulation drift
        src_frame_idx = int(t_frac * src_fps)
        cache_key = (str(path.resolve()), src_frame_idx)

        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]

        exact_t = float(Fraction(src_frame_idx, 1) / src_fps)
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

    def iter_frames_stream(
        self,
        path: Path,
        *,
        start_time: Fraction = Fraction(0, 1),
        max_frames: Optional[int] = None,
    ) -> Iterator[Tuple[int, Image.Image]]:
        """Stream sequential RGBA frames through a single persistent FFmpeg rawvideo pipe."""
        if not path.exists():
            return
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        w, h, src_fps = self._probe_video(path)
        frame_bytes = w * h * 4
        start_idx = int(max(Fraction(0, 1), start_time) * src_fps)
        exact_t = float(Fraction(start_idx, 1) / src_fps)
        cmd = [
            ffmpeg,
            "-v", "error",
            "-ss", f"{exact_t:.6f}",
            "-i", str(path),
        ]
        if max_frames is not None:
            cmd += ["-frames:v", str(int(max_frames))]
        cmd += ["-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            offset = 0
            while True:
                if proc.stdout is None:
                    break
                buf = proc.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                img = Image.frombytes("RGBA", (w, h), buf)
                yield (start_idx + offset, img)
                offset += 1
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
