"""
Video compression pipeline using FFmpeg with semantic ROI-based quality.

Strategy:
1. Extract keyframes (1 per second)
2. Run YOLO detection on keyframes (no SAM — bboxes are sufficient for addroi)
3. Build FFmpeg addroi filter chain from detected regions
4. Encode with libx265 + addroi filters for per-region quality control
5. Report progress via callback
"""

import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

import numpy as np

from app.compression.quality_map import regions_to_ffmpeg_addroi
from app.compression.segmentation import detect_regions_video_frame, summarize_regions
from app.config import settings

logger = logging.getLogger(__name__)

CRF_PRESETS = {
    "low": 32,
    "medium": 28,
    "high": 23,
    "max": 18,
}


def compress_video(
    input_path: Path,
    output_path: Path,
    quality_preset: str,
    progress_callback: Callable[[int], None] | None = None,
) -> dict:
    """
    Full video compression pipeline.
    Returns dict with regions_detected summary.
    """
    # Step 1: Probe video metadata
    probe = _ffprobe(input_path)
    duration = float(probe.get("duration", 0))
    width = int(probe.get("width", 1920))
    height = int(probe.get("height", 1080))

    # Validate video constraints
    if duration > settings.MAX_VIDEO_DURATION_SEC:
        raise ValueError(
            f"Video too long: {duration:.0f}s (max: {settings.MAX_VIDEO_DURATION_SEC}s)"
        )
    if max(width, height) > settings.MAX_VIDEO_RESOLUTION:
        raise ValueError(
            f"Video resolution too high: {width}x{height} "
            f"(max dimension: {settings.MAX_VIDEO_RESOLUTION})"
        )

    logger.info(f"Video: {width}x{height}, {duration:.1f}s")

    # Step 2: Extract keyframes (1 per second)
    keyframes_dir = Path(tempfile.mkdtemp(prefix="valley_kf_"))
    try:
        _extract_keyframes(input_path, keyframes_dir, fps=1)
        keyframe_paths = sorted(keyframes_dir.glob("*.jpg"))

        if not keyframe_paths:
            logger.warning("No keyframes extracted, compressing without ROI")
            _encode_video(input_path, output_path, quality_preset, "", duration, progress_callback)
            return {"regions_detected": {}}

        # Step 3: Run detection on keyframes
        all_regions = []
        for kf_path in keyframe_paths:
            kf_img = np.array(
                __import__("PIL.Image", fromlist=["open"]).open(kf_path).convert("RGB")
            )
            regions = detect_regions_video_frame(kf_img)
            all_regions.extend(regions)

        # Merge and summarize
        regions_summary = summarize_regions(all_regions)
        logger.info(
            f"Video regions detected across {len(keyframe_paths)} keyframes: {regions_summary}"
        )

        # Step 4: Build addroi filter from union of all detected regions
        # Deduplicate overlapping regions by keeping unique bboxes
        unique_regions = _deduplicate_regions(all_regions)
        addroi_filter = regions_to_ffmpeg_addroi(unique_regions, quality_preset, width, height)

        # Step 5: Encode with FFmpeg
        _encode_video(
            input_path, output_path, quality_preset, addroi_filter, duration, progress_callback
        )

        return {"regions_detected": regions_summary}

    finally:
        import shutil

        shutil.rmtree(keyframes_dir, ignore_errors=True)


def _ffprobe(path: Path) -> dict:
    """Get video metadata using ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr}")

    data = json.loads(result.stdout)
    info = {}

    # Get duration from format
    if "format" in data:
        info["duration"] = data["format"].get("duration", "0")

    # Get video stream info
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            info["width"] = stream.get("width", 1920)
            info["height"] = stream.get("height", 1080)
            info["fps"] = _parse_fps(stream.get("r_frame_rate", "30/1"))
            info["codec"] = stream.get("codec_name", "unknown")
            break

    return info


def _parse_fps(fps_str: str) -> float:
    """Parse FFmpeg frame rate string like '30/1' or '29.97'."""
    if "/" in fps_str:
        parts = fps_str.split("/")
        return float(parts[0]) / float(parts[1]) if float(parts[1]) != 0 else 30.0
    return float(fps_str)


def _extract_keyframes(input_path: Path, output_dir: Path, fps: int = 1):
    """Extract keyframes at specified FPS."""
    cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-vf",
        f"fps={fps}",
        "-q:v",
        "2",
        str(output_dir / "keyframe_%04d.jpg"),
        "-y",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"Keyframe extraction failed: {result.stderr[:500]}")


def _encode_video(
    input_path: Path,
    output_path: Path,
    quality_preset: str,
    addroi_filter: str,
    duration: float,
    progress_callback: Callable[[int], None] | None,
):
    """Encode video with libx265 and optional addroi filters."""
    base_crf = CRF_PRESETS.get(quality_preset, 28)

    cmd = [
        "ffmpeg",
        "-i",
        str(input_path),
        "-c:v",
        "libx265",
        "-crf",
        str(base_crf),
        "-preset",
        "medium",
        "-c:a",
        "copy",
        "-progress",
        "pipe:1",
        "-y",
        str(output_path),
    ]

    # Insert video filter if we have addroi regions
    if addroi_filter:
        # Insert -vf before -c:v
        idx = cmd.index("-c:v")
        cmd.insert(idx, addroi_filter)
        cmd.insert(idx, "-vf")

    logger.info(f"FFmpeg encode: crf={base_crf}, addroi={'yes' if addroi_filter else 'no'}")

    encode_timeout = max(300, int(duration * 10))

    monitor = progress_callback is not None and duration > 0

    # stderr goes to a temp file, not a pipe: libx265 logs heavily and an
    # undrained 64KB pipe buffer would block ffmpeg mid-encode. stdout only
    # carries -progress output, so it's a pipe only when we monitor it.
    with tempfile.TemporaryFile(mode="w+", errors="replace") as stderr_file:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE if monitor else subprocess.DEVNULL,
            stderr=stderr_file,
            text=True,
        )

        try:
            # Parse progress from FFmpeg output
            if monitor:
                _monitor_progress(process, duration, progress_callback, encode_timeout)
            else:
                process.wait(timeout=encode_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError(f"FFmpeg encoding timed out after {encode_timeout}s")

        if process.returncode != 0:
            stderr_file.seek(0)
            stderr = stderr_file.read()
            raise RuntimeError(
                f"FFmpeg encoding failed (code {process.returncode}): {stderr[-500:]}"
            )


def _monitor_progress(
    process: subprocess.Popen,
    duration: float,
    callback: Callable[[int], None],
    timeout: int = 3600,
):
    """Monitor FFmpeg progress output and report percentage."""
    time_pattern = re.compile(r"out_time_us=(\d+)")

    for line in process.stdout:
        match = time_pattern.search(line)
        if match:
            time_us = int(match.group(1))
            time_sec = time_us / 1_000_000
            pct = min(99, int(time_sec / duration * 100))
            callback(pct)

    process.wait(timeout=timeout)


def _deduplicate_regions(regions: list) -> list:
    """
    Deduplicate overlapping regions by merging boxes with significant overlap.
    Keeps the highest-importance class for merged regions.
    """
    if len(regions) <= 1:
        return regions

    # Simple dedup: remove exact bbox duplicates, keep highest confidence
    seen = {}
    for r in regions:
        key = r.bbox
        if key not in seen or r.confidence > seen[key].confidence:
            seen[key] = r

    return list(seen.values())
