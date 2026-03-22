"""
Quality map generation: maps detected semantic regions to importance scores,
then generates per-pixel quality maps for image compression and FFmpeg addroi
filter strings for video compression.

Patent #1: Declarative Semantic Priority API — users can override default
importance scores via semantic_priorities parameter.
"""

import numpy as np

from app.compression.segmentation import DetectedRegion

# Default importance scores by COCO class name
DEFAULT_CLASS_IMPORTANCE: dict[str, float] = {
    "person": 0.80,
    "face": 1.00,
    "bicycle": 0.50,
    "car": 0.50,
    "motorcycle": 0.50,
    "bus": 0.50,
    "truck": 0.50,
    "cat": 0.75,
    "dog": 0.75,
    "horse": 0.60,
    "bird": 0.55,
    "book": 0.70,
    "clock": 0.60,
    "laptop": 0.65,
    "cell phone": 0.65,
    "tv": 0.60,
    "bottle": 0.40,
    "cup": 0.40,
    "chair": 0.30,
    "couch": 0.30,
    "dining table": 0.25,
    "potted plant": 0.35,
}
DEFAULT_IMPORTANCE = 0.35
BACKGROUND_IMPORTANCE = 0.15

PRESET_MULTIPLIERS: dict[str, float] = {
    "low": 0.50,
    "medium": 0.70,
    "high": 0.85,
    "max": 1.00,
}


def _get_importance(
    class_name: str, semantic_priorities: dict[str, float] | None = None
) -> float:
    """Get importance score for a class, checking user overrides first."""
    if semantic_priorities and class_name in semantic_priorities:
        return semantic_priorities[class_name]
    return DEFAULT_CLASS_IMPORTANCE.get(class_name, DEFAULT_IMPORTANCE)


def build_pixel_quality_map(
    regions: list[DetectedRegion],
    image_shape: tuple[int, int],  # (H, W)
    preset: str,
    semantic_priorities: dict[str, float] | None = None,
) -> np.ndarray:
    """
    Build a per-pixel quality map (H x W float32, values 0.0 to 1.0).
    Higher values = more quality preservation.
    """
    h, w = image_shape
    multiplier = PRESET_MULTIPLIERS.get(preset, 0.7)

    # Start with background importance
    bg_importance = BACKGROUND_IMPORTANCE
    if semantic_priorities and "background" in semantic_priorities:
        bg_importance = semantic_priorities["background"]

    quality_map = np.full((h, w), bg_importance * multiplier, dtype=np.float32)

    # Layer detected regions on top (higher importance wins)
    for region in regions:
        importance = _get_importance(region.class_name, semantic_priorities) * multiplier
        if region.mask is not None and region.mask.shape == (h, w):
            quality_map = np.where(
                region.mask & (importance > quality_map), importance, quality_map
            )
        else:
            # Fallback to bbox
            x1, y1, x2, y2 = region.bbox
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            current = quality_map[y1:y2, x1:x2]
            quality_map[y1:y2, x1:x2] = np.maximum(current, importance)

    return np.clip(quality_map, 0.0, 1.0)


def quality_map_to_jpeg_quality(quality_value: float) -> int:
    """Map a 0.0-1.0 quality value to JPEG quality (20-95)."""
    return int(20 + quality_value * 75)


def regions_to_ffmpeg_addroi(
    regions: list[DetectedRegion],
    preset: str,
    frame_width: int,
    frame_height: int,
    semantic_priorities: dict[str, float] | None = None,
) -> str:
    """
    Convert detected regions to FFmpeg addroi filter string.
    Higher importance → more negative qoffset (better quality).

    Returns a filter string like:
    "addroi=x=100:y=50:w=200:h=300:qoffset=-3/10,addroi=..."
    """
    if not regions:
        return ""

    multiplier = PRESET_MULTIPLIERS.get(preset, 0.7)
    filters = []

    for region in regions:
        importance = _get_importance(region.class_name, semantic_priorities) * multiplier

        # Map importance to qoffset:
        # importance 1.0 → qoffset = -0.4 (much better quality)
        # importance 0.5 → qoffset = -0.1
        # importance < 0.3 → skip (let base CRF handle it)
        if importance < 0.3:
            continue

        qoffset = -0.1 - (importance - 0.3) * (0.4 / 0.7)
        # Express as fraction for FFmpeg (avoid floating point issues)
        qoffset_num = int(qoffset * 10)
        qoffset_str = f"{qoffset_num}/10"

        x1, y1, x2, y2 = region.bbox
        x = max(0, x1)
        y = max(0, y1)
        w = min(frame_width, x2) - x
        h = min(frame_height, y2) - y

        if w > 0 and h > 0:
            filters.append(f"addroi=x={x}:y={y}:w={w}:h={h}:qoffset={qoffset_str}")

    return ",".join(filters)
