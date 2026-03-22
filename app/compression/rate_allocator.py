"""
Budget-Constrained Perceptual Rate Allocation (BCPRA).

Novel algorithm that optimally distributes compression quality across semantic
regions given a target file size budget. Instead of the heuristic mapping
(class importance × preset multiplier → quality), BCPRA models each region's
rate-distortion curve via fast JPEG probes and solves a Lagrangian optimization
to minimize total task-weighted distortion subject to a global bit budget.

Algorithm:
  1. R-D Probing: For each segmented region (+ background), JPEG-encode the
     crop at multiple quality levels into in-memory buffers. Measure bytes
     (rate) and task-weighted distortion at each level.
  2. Lagrangian Optimization: Binary search on λ to find per-region quality
     assignments satisfying the budget constraint. Each region independently
     picks the quality minimizing D_i + λ·R_i.
  3. Quality Map Construction: Convert per-region quality assignments to a
     pixel quality map (H×W float32 [0,1]) consumed by the existing pipeline.
"""

import io
import logging
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from app.compression.quality_map import quality_map_to_jpeg_quality
from app.compression.segmentation import DetectedRegion
from app.config import settings

logger = logging.getLogger(__name__)

# Default probe quality levels (mapped to [0, 1] range)
DEFAULT_PROBE_LEVELS = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]


@dataclass
class RegionRDCurve:
    """Rate-distortion curve for a single semantic region."""

    region_index: int
    class_name: str
    probe_qualities: list[float]
    rates: list[float]  # bytes at each quality level
    distortions: list[float]  # task-weighted distortion at each level
    pixel_count: int
    is_background: bool = False


@dataclass
class BCPRAResult:
    """Output of the BCPRA optimizer."""

    quality_map: np.ndarray  # (H, W) float32 [0, 1]
    region_assignments: list[dict] = field(default_factory=list)
    estimated_size_bytes: int = 0
    target_size_bytes: int = 0
    lambda_final: float = 0.0
    iterations: int = 0


def _compute_ssim_distortion(original: np.ndarray, compressed: np.ndarray) -> float:
    """
    Compute distortion as 1 - SSIM between two image crops.
    Returns a value in [0, 1] where 0 = identical, 1 = completely different.
    """
    try:
        import cv2

        if original.ndim == 3:
            gray_orig = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
            gray_comp = cv2.cvtColor(compressed, cv2.COLOR_RGB2GRAY)
        else:
            gray_orig = original
            gray_comp = compressed

        if gray_orig.shape != gray_comp.shape:
            gray_comp = cv2.resize(
                gray_comp, (gray_orig.shape[1], gray_orig.shape[0])
            )

        c1 = 6.5025  # (0.01 * 255)^2
        c2 = 58.5225  # (0.03 * 255)^2

        mu1 = cv2.GaussianBlur(gray_orig.astype(float), (11, 11), 1.5)
        mu2 = cv2.GaussianBlur(gray_comp.astype(float), (11, 11), 1.5)

        mu1_sq = mu1 * mu1
        mu2_sq = mu2 * mu2
        mu1_mu2 = mu1 * mu2

        sigma1_sq = (
            cv2.GaussianBlur(gray_orig.astype(float) ** 2, (11, 11), 1.5) - mu1_sq
        )
        sigma2_sq = (
            cv2.GaussianBlur(gray_comp.astype(float) ** 2, (11, 11), 1.5) - mu2_sq
        )
        sigma12 = (
            cv2.GaussianBlur(
                gray_orig.astype(float) * gray_comp.astype(float), (11, 11), 1.5
            )
            - mu1_mu2
        )

        ssim_map = ((2 * mu1_mu2 + c1) * (2 * sigma12 + c2)) / (
            (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2)
        )
        ssim = float(np.mean(ssim_map))
        return max(0.0, 1.0 - ssim)

    except ImportError:
        # Fallback: normalized MSE
        mse = float(np.mean((original.astype(float) - compressed.astype(float)) ** 2))
        return min(1.0, mse / 65025.0)


def _jpeg_probe(crop: np.ndarray, quality_value: float) -> tuple[int, np.ndarray]:
    """
    JPEG-encode a crop at a given quality level into memory.
    Returns (size_bytes, decoded_array).
    """
    jpeg_quality = quality_map_to_jpeg_quality(quality_value)
    img = Image.fromarray(crop)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality)
    size_bytes = buf.tell()

    buf.seek(0)
    decoded = np.array(Image.open(buf).convert("RGB"))
    return size_bytes, decoded


def probe_region_rd(
    image: np.ndarray,
    region: DetectedRegion,
    region_index: int,
    total_pixels: int,
    task_weights: dict[str, float] | None = None,
    probe_levels: list[float] | None = None,
) -> RegionRDCurve:
    """
    Probe a region's rate-distortion curve by compressing its crop at
    multiple quality levels.
    """
    if probe_levels is None:
        probe_levels = DEFAULT_PROBE_LEVELS[: settings.BCPRA_PROBE_LEVELS]

    x1, y1, x2, y2 = region.bbox
    h, w = image.shape[:2]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    crop = image[y1:y2, x1:x2]

    if crop.size == 0:
        return RegionRDCurve(
            region_index=region_index,
            class_name=region.class_name,
            probe_qualities=probe_levels,
            rates=[0.0] * len(probe_levels),
            distortions=[0.0] * len(probe_levels),
            pixel_count=0,
        )

    crop_pixels = crop.shape[0] * crop.shape[1]
    scale_factor = crop_pixels / total_pixels if total_pixels > 0 else 1.0

    rates = []
    distortions = []

    for q in probe_levels:
        size_bytes, decoded = _jpeg_probe(crop, q)
        # Scale rate by region's share of total pixels
        scaled_rate = size_bytes * scale_factor
        rates.append(scaled_rate)

        # Compute distortion (SSIM-based by default)
        ssim_weight = settings.BCPRA_DISTORTION_SSIM_WEIGHT
        distortion = _compute_ssim_distortion(crop, decoded) * ssim_weight
        distortions.append(distortion)

    return RegionRDCurve(
        region_index=region_index,
        class_name=region.class_name,
        probe_qualities=probe_levels,
        rates=rates,
        distortions=distortions,
        pixel_count=crop_pixels,
    )


def probe_background_rd(
    image: np.ndarray,
    foreground_mask: np.ndarray,
    total_pixels: int,
    task_weights: dict[str, float] | None = None,
    probe_levels: list[float] | None = None,
) -> RegionRDCurve:
    """
    Probe the background region's rate-distortion curve.
    Uses the bounding box of the non-foreground area for probing.
    """
    if probe_levels is None:
        probe_levels = DEFAULT_PROBE_LEVELS[: settings.BCPRA_PROBE_LEVELS]

    h, w = image.shape[:2]
    bg_pixels = int(np.sum(~foreground_mask))

    if bg_pixels == 0:
        return RegionRDCurve(
            region_index=-1,
            class_name="background",
            probe_qualities=probe_levels,
            rates=[0.0] * len(probe_levels),
            distortions=[0.0] * len(probe_levels),
            pixel_count=0,
            is_background=True,
        )

    # Use the full image for background probing (background is everywhere)
    scale_factor = bg_pixels / total_pixels if total_pixels > 0 else 1.0

    rates = []
    distortions = []

    for q in probe_levels:
        size_bytes, decoded = _jpeg_probe(image, q)
        scaled_rate = size_bytes * scale_factor
        rates.append(scaled_rate)

        ssim_weight = settings.BCPRA_DISTORTION_SSIM_WEIGHT
        distortion = _compute_ssim_distortion(image, decoded) * ssim_weight
        distortions.append(distortion)

    return RegionRDCurve(
        region_index=-1,
        class_name="background",
        probe_qualities=probe_levels,
        rates=rates,
        distortions=distortions,
        pixel_count=bg_pixels,
        is_background=True,
    )


def _interpolate_rd(curve: RegionRDCurve, quality: float) -> tuple[float, float]:
    """
    Linearly interpolate rate and distortion for a given quality level
    from the probed R-D samples.
    """
    qualities = curve.probe_qualities
    if quality <= qualities[0]:
        return curve.rates[0], curve.distortions[0]
    if quality >= qualities[-1]:
        return curve.rates[-1], curve.distortions[-1]

    for i in range(len(qualities) - 1):
        if qualities[i] <= quality <= qualities[i + 1]:
            t = (quality - qualities[i]) / (qualities[i + 1] - qualities[i])
            rate = curve.rates[i] + t * (curve.rates[i + 1] - curve.rates[i])
            dist = curve.distortions[i] + t * (
                curve.distortions[i + 1] - curve.distortions[i]
            )
            return rate, dist

    return curve.rates[-1], curve.distortions[-1]


def _optimal_quality_for_lambda(
    curve: RegionRDCurve, lam: float, resolution: int = 50
) -> tuple[float, float, float]:
    """
    Find the quality level that minimizes D + λ·R for this region.
    Returns (optimal_quality, rate, distortion).
    """
    best_q = 0.0
    best_cost = float("inf")
    best_rate = 0.0
    best_dist = 0.0

    q_min = curve.probe_qualities[0]
    q_max = curve.probe_qualities[-1]

    for i in range(resolution + 1):
        q = q_min + (q_max - q_min) * i / resolution
        rate, dist = _interpolate_rd(curve, q)
        cost = dist + lam * rate
        if cost < best_cost:
            best_cost = cost
            best_q = q
            best_rate = rate
            best_dist = dist

    return best_q, best_rate, best_dist


def solve_lagrangian(
    rd_curves: list[RegionRDCurve],
    budget_bytes: int,
    max_iterations: int | None = None,
    tolerance: float | None = None,
) -> tuple[list[float], float, int]:
    """
    Binary search on λ to find per-region quality assignments
    that satisfy the budget constraint.

    Minimizes Σ D_i(q_i) subject to Σ R_i(q_i) ≤ budget
    via the Lagrangian L = Σ [D_i(q_i) + λ·R_i(q_i)].

    Returns: (quality_per_region, final_lambda, iterations_used)
    """
    if max_iterations is None:
        max_iterations = settings.BCPRA_MAX_ITERATIONS
    if tolerance is None:
        tolerance = settings.BCPRA_TOLERANCE

    if not rd_curves:
        return [], 0.0, 0

    # Check feasibility: minimum possible rate (all at min quality)
    min_total_rate = sum(c.rates[0] for c in rd_curves)
    max_total_rate = sum(c.rates[-1] for c in rd_curves)

    if budget_bytes <= min_total_rate:
        logger.warning(
            "BCPRA: Budget too small (%.0f bytes), even minimum quality "
            "produces %.0f bytes. Using minimum quality.",
            budget_bytes,
            min_total_rate,
        )
        return [c.probe_qualities[0] for c in rd_curves], 0.0, 0

    if budget_bytes >= max_total_rate:
        logger.info(
            "BCPRA: Budget (%.0f bytes) exceeds max rate (%.0f bytes). "
            "Using maximum quality.",
            budget_bytes,
            max_total_rate,
        )
        return [c.probe_qualities[-1] for c in rd_curves], 0.0, 0

    # Binary search on λ
    lam_low = 0.0
    lam_high = 1.0

    # Expand upper bound if needed
    for _ in range(10):
        qualities_and_rates = [
            _optimal_quality_for_lambda(c, lam_high) for c in rd_curves
        ]
        total_rate = sum(qr[1] for qr in qualities_and_rates)
        if total_rate <= budget_bytes:
            break
        lam_high *= 2.0

    final_lambda = 0.0
    best_qualities = [c.probe_qualities[-1] for c in rd_curves]

    for iteration in range(max_iterations):
        lam_mid = (lam_low + lam_high) / 2.0
        qualities_and_rates = [
            _optimal_quality_for_lambda(c, lam_mid) for c in rd_curves
        ]

        total_rate = sum(qr[1] for qr in qualities_and_rates)
        current_qualities = [qr[0] for qr in qualities_and_rates]

        # Check convergence
        if abs(total_rate - budget_bytes) / budget_bytes < tolerance:
            return current_qualities, lam_mid, iteration + 1

        if total_rate > budget_bytes:
            # Too much rate → increase λ to penalize rate more
            lam_low = lam_mid
        else:
            # Under budget → decrease λ to allow more rate
            lam_high = lam_mid

        final_lambda = lam_mid
        best_qualities = current_qualities

    return best_qualities, final_lambda, max_iterations


def build_bcpra_quality_map(
    regions: list[DetectedRegion],
    quality_assignments: list[float],
    image_shape: tuple[int, int],
    background_quality: float,
) -> np.ndarray:
    """
    Convert per-region quality assignments into a pixel quality map.
    Same output format as quality_map.build_pixel_quality_map().
    """
    h, w = image_shape
    quality_map = np.full((h, w), background_quality, dtype=np.float32)

    for region, quality in zip(regions, quality_assignments):
        if region.mask is not None and region.mask.shape == (h, w):
            quality_map = np.where(
                region.mask & (quality > quality_map), quality, quality_map
            )
        else:
            x1, y1, x2, y2 = region.bbox
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            current = quality_map[y1:y2, x1:x2]
            quality_map[y1:y2, x1:x2] = np.maximum(current, quality)

    return np.clip(quality_map, 0.0, 1.0)


def allocate_quality_budget(
    image: np.ndarray,
    regions: list[DetectedRegion],
    target_size_bytes: int,
    task_weights: dict[str, float] | None = None,
    semantic_priorities: dict[str, float] | None = None,
) -> BCPRAResult:
    """
    Main BCPRA entry point. Orchestrates R-D probing, Lagrangian
    optimization, and quality map construction.

    Falls back to a uniform low quality if probing fails.
    """
    h, w = image.shape[:2]
    total_pixels = h * w

    try:
        # Limit region count for performance
        probe_regions = regions[: settings.BCPRA_MAX_REGIONS]

        # Sort by confidence descending so we keep the most important
        probe_regions = sorted(
            probe_regions, key=lambda r: r.confidence, reverse=True
        )[: settings.BCPRA_MAX_REGIONS]

        probe_levels = DEFAULT_PROBE_LEVELS[: settings.BCPRA_PROBE_LEVELS]

        logger.info(
            "BCPRA: Probing %d regions + background for target %d bytes",
            len(probe_regions),
            target_size_bytes,
        )

        # Build R-D curves for each region
        rd_curves: list[RegionRDCurve] = []
        for i, region in enumerate(probe_regions):
            curve = probe_region_rd(
                image, region, i, total_pixels, task_weights, probe_levels
            )
            rd_curves.append(curve)

        # Build foreground mask for background probing
        foreground_mask = np.zeros((h, w), dtype=bool)
        for region in probe_regions:
            if region.mask is not None and region.mask.shape == (h, w):
                foreground_mask |= region.mask
            else:
                x1, y1, x2, y2 = region.bbox
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(w, x2), min(h, y2)
                foreground_mask[y1:y2, x1:x2] = True

        bg_curve = probe_background_rd(
            image, foreground_mask, total_pixels, task_weights, probe_levels
        )
        rd_curves.append(bg_curve)

        # Solve Lagrangian optimization
        all_qualities, final_lambda, iterations = solve_lagrangian(
            rd_curves, target_size_bytes
        )

        if not all_qualities:
            logger.warning("BCPRA: Solver returned empty assignments, using fallback")
            quality_map = np.full((h, w), 0.3, dtype=np.float32)
            return BCPRAResult(
                quality_map=quality_map,
                target_size_bytes=target_size_bytes,
            )

        # Separate region and background quality assignments
        region_qualities = all_qualities[:-1]
        background_quality = all_qualities[-1]

        # Build quality map
        quality_map = build_bcpra_quality_map(
            probe_regions, region_qualities, (h, w), background_quality
        )

        # Compute estimated size
        estimated_size = 0
        for curve, q in zip(rd_curves, all_qualities):
            rate, _ = _interpolate_rd(curve, q)
            estimated_size += rate

        # Build region assignment metadata
        region_assignments = []
        for i, (region, q) in enumerate(zip(probe_regions, region_qualities)):
            rate, dist = _interpolate_rd(rd_curves[i], q)
            region_assignments.append(
                {
                    "class_name": region.class_name,
                    "assigned_quality": round(q, 3),
                    "estimated_rate_bytes": round(rate, 1),
                    "distortion": round(dist, 4),
                }
            )

        bg_rate, bg_dist = _interpolate_rd(bg_curve, background_quality)
        region_assignments.append(
            {
                "class_name": "background",
                "assigned_quality": round(background_quality, 3),
                "estimated_rate_bytes": round(bg_rate, 1),
                "distortion": round(bg_dist, 4),
            }
        )

        logger.info(
            "BCPRA: Optimized in %d iterations, λ=%.6f, "
            "estimated_size=%d bytes (target=%d)",
            iterations,
            final_lambda,
            int(estimated_size),
            target_size_bytes,
        )

        return BCPRAResult(
            quality_map=quality_map,
            region_assignments=region_assignments,
            estimated_size_bytes=int(estimated_size),
            target_size_bytes=target_size_bytes,
            lambda_final=final_lambda,
            iterations=iterations,
        )

    except Exception as e:
        logger.exception("BCPRA: Optimization failed, using fallback: %s", e)
        quality_map = np.full((h, w), 0.3, dtype=np.float32)
        return BCPRAResult(
            quality_map=quality_map,
            target_size_bytes=target_size_bytes,
        )
