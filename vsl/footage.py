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
    """Deterministic FFmpeg-backed frame extractor with persistent sequential streaming, rational timestamps, and LRU cache."""

    def __init__(self, max_cached_frames: int = 64) -> None:
        self.max_cached_frames = max_cached_frames
        self._cache: OrderedDict[Tuple[str, int], Image.Image] = OrderedDict()
        self._meta_cache: Dict[str, Tuple[int, int, Fraction]] = {}
        self._streams: Dict[str, Tuple[Iterator[Tuple[int, Image.Image]], int]] = {}

    def close(self) -> None:
        """Close all persistent FFmpeg rawvideo stream generators."""
        for gen, _ in list(self._streams.values()):
            close_fn = getattr(gen, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
        self._streams.clear()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _close_stream(self, key: str) -> None:
        entry = self._streams.pop(key, None)
        if entry is not None:
            close_fn = getattr(entry[0], "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    def _probe_video(self, path: Path) -> Optional[Tuple[int, int, Fraction]]:
        key = str(path.resolve())
        if key in self._meta_cache:
            return self._meta_cache[key]
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            return None
        cmd = [
            ffprobe,
            "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate",
            "-of", "json",
            key,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                return None
            data = json.loads(res.stdout)
            streams = data.get("streams") or []
            if not streams:
                return None
            st = streams[0]
            w, h = int(st["width"]), int(st["height"])
            if w <= 0 or h <= 0:
                return None
            r_rate = str(st.get("r_frame_rate", "30/1"))
            if "/" in r_rate:
                num_s, den_s = r_rate.split("/", 1)
                fps_frac = Fraction(int(num_s), max(1, int(den_s)))
            else:
                fps_frac = Fraction(int(r_rate), 1)
            if fps_frac <= 0:
                fps_frac = Fraction(30, 1)
        except (OSError, ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError):
            return None
        self._meta_cache[key] = (w, h, fps_frac)
        return (w, h, fps_frac)

    def _remember(self, cache_key: Tuple[str, int], img: Image.Image) -> None:
        self._cache[cache_key] = img
        self._cache.move_to_end(cache_key)
        while len(self._cache) > self.max_cached_frames:
            self._cache.popitem(last=False)

    def decode_frame(self, path: Path, source_time: Fraction) -> Optional[Image.Image]:
        """Decode the frame at exact rational `source_time` (seconds) using persistent pipe streaming for sequential access."""
        if not path.exists():
            return None
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None

        meta = self._probe_video(path)
        if meta is None:
            return None
        w, h, src_fps = meta
        t_frac = max(Fraction(0, 1), source_time)
        # Exact rational frame index without float accumulation drift
        src_frame_idx = int(t_frac * src_fps)
        resolved_key = str(path.resolve())
        cache_key = (resolved_key, src_frame_idx)

        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key]

        # Reuse active persistent FFmpeg stream when reading sequentially or stepping forward slightly
        active = self._streams.get(resolved_key)
        if active is not None:
            gen, next_idx = active
            if next_idx <= src_frame_idx <= next_idx + 8:
                matched: Optional[Image.Image] = None
                cur_next = next_idx
                for idx, frame_img in gen:
                    self._remember((resolved_key, idx), frame_img)
                    cur_next = idx + 1
                    if idx == src_frame_idx:
                        matched = frame_img
                        break
                if matched is not None:
                    self._streams[resolved_key] = (gen, cur_next)
                    return matched
            self._close_stream(resolved_key)

        # Open a new persistent stream starting at exact rational frame time
        seek_time = Fraction(src_frame_idx, 1) / src_fps
        gen = self.iter_frames_stream(path, start_time=seek_time)
        try:
            idx, img = next(gen)
        except StopIteration:
            self._close_stream(resolved_key)
            return None
        self._remember((resolved_key, idx), img)
        self._streams[resolved_key] = (gen, idx + 1)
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
        meta = self._probe_video(path)
        if meta is None:
            return
        w, h, src_fps = meta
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
