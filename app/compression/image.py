"""
Image compression pipeline with two paths:
1. Traditional: tile-based JPEG/WebP with per-tile quality from semantic quality map
2. AI (CompressAI): neural compression with quality-weighted compositing

Patent #1: Semantic quality map driven by user-configurable class priorities
Patent #2: Task-preservation feedback loop (optional)
"""

import logging
from pathlib import Path

import numpy as np
from PIL import Image

from app.compression.quality_map import (
    build_pixel_quality_map,
    quality_map_to_jpeg_quality,
)
from app.compression.segmentation import detect_regions, summarize_regions
from app.config import settings

logger = logging.getLogger(__name__)

# Set Pillow decompression bomb limit
Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS


def compress_image(
    input_path: Path,
    output_path: Path,
    quality_preset: str,
    use_ai: bool,
    semantic_priorities: dict | None = None,
    task_guarantees: dict | None = None,
    target_size_bytes: int | None = None,
) -> dict:
    """
    Full image compression pipeline.
    Returns dict with regions_detected summary and optional bcpra_metadata.
    """
    # Load and validate image
    img = Image.open(input_path)
    img_array = np.array(img.convert("RGB"))

    # Step 1: Semantic segmentation
    logger.info(f"Running segmentation on {input_path.name} ({img_array.shape})")
    regions = detect_regions(img_array)
    regions_summary = summarize_regions(regions)
    logger.info(f"Detected regions: {regions_summary}")

    # Step 2: Build quality map (BCPRA or heuristic)
    h, w = img_array.shape[:2]
    bcpra_metadata = None

    if target_size_bytes is not None:
        from app.compression.rate_allocator import allocate_quality_budget

        bcpra_result = allocate_quality_budget(
            image=img_array,
            regions=regions,
            target_size_bytes=target_size_bytes,
            task_weights=task_guarantees,
            semantic_priorities=semantic_priorities,
        )
        quality_map = bcpra_result.quality_map
        bcpra_metadata = {
            "region_assignments": bcpra_result.region_assignments,
            "estimated_size_bytes": bcpra_result.estimated_size_bytes,
            "target_size_bytes": bcpra_result.target_size_bytes,
            "lambda_final": bcpra_result.lambda_final,
            "iterations": bcpra_result.iterations,
        }
    else:
        quality_map = build_pixel_quality_map(regions, (h, w), quality_preset, semantic_priorities)

    # Step 3: Compress
    if use_ai:
        try:
            _compress_with_compressai(img_array, quality_map, quality_preset, output_path)
        except Exception as e:
            logger.warning(f"CompressAI failed, falling back to traditional: {e}")
            _compress_traditional(img_array, quality_map, quality_preset, output_path)
    else:
        _compress_traditional(img_array, quality_map, quality_preset, output_path)

    # Step 4: Post-compression size adjustment for BCPRA
    if target_size_bytes is not None and settings.BCPRA_POST_COMPRESSION_ADJUST:
        output_size = output_path.stat().st_size
        for adjust_pass in range(2):
            if output_size <= target_size_bytes * 1.1:
                break
            # Scale down quality proportionally
            scale = target_size_bytes / output_size
            quality_map = np.clip(quality_map * scale, 0.0, 1.0)
            if use_ai:
                try:
                    _compress_with_compressai(img_array, quality_map, quality_preset, output_path)
                except Exception:
                    _compress_traditional(img_array, quality_map, quality_preset, output_path)
            else:
                _compress_traditional(img_array, quality_map, quality_preset, output_path)
            output_size = output_path.stat().st_size
            logger.info(
                "BCPRA size adjustment pass %d: %d bytes (target: %d)",
                adjust_pass + 1,
                output_size,
                target_size_bytes,
            )

    # Step 5: Task validation (Patent #2) - optional feedback loop
    if task_guarantees:
        _validate_and_adjust(
            img_array,
            output_path,
            quality_map,
            quality_preset,
            regions,
            task_guarantees,
            semantic_priorities,
        )

    result = {"regions_detected": regions_summary}
    if bcpra_metadata is not None:
        result["bcpra_metadata"] = bcpra_metadata
    return result


def _compress_traditional(
    image: np.ndarray,
    quality_map: np.ndarray,
    preset: str,
    output_path: Path,
):
    """
    Tile-based compression: divide image into tiles, compute average quality
    per tile from quality map, encode accordingly.
    """
    h, w = image.shape[:2]

    # Compute global weighted quality
    avg_quality = float(np.mean(quality_map))
    jpeg_quality = quality_map_to_jpeg_quality(avg_quality)

    # For WebP output: use quality parameter directly
    if output_path.suffix.lower() in (".webp",):
        # Create a quality-weighted version: blur background regions
        result = _apply_selective_blur(image, quality_map, preset)
        result_img = Image.fromarray(result)
        result_img.save(output_path, "WEBP", quality=jpeg_quality, method=4)
    else:
        result = _apply_selective_blur(image, quality_map, preset)
        result_img = Image.fromarray(result)
        result_img.save(output_path, "JPEG", quality=jpeg_quality, optimize=True)

    logger.info(f"Traditional compression: quality={jpeg_quality}, output={output_path}")


def _apply_selective_blur(image: np.ndarray, quality_map: np.ndarray, preset: str) -> np.ndarray:
    """
    Apply gaussian blur to low-quality regions (background) while preserving
    high-quality regions (faces, text, objects). This enables better compression
    ratios because blurred areas compress much more efficiently.
    """
    try:
        import cv2

        # Blur strength inversely proportional to quality map
        # Lower quality → more blur
        blur_strength = {
            "low": 11,
            "medium": 7,
            "high": 5,
            "max": 3,
        }.get(preset, 7)

        blurred = cv2.GaussianBlur(image, (blur_strength, blur_strength), 0)

        # Expand quality_map to 3 channels for blending
        alpha = quality_map[:, :, np.newaxis]

        # Blend: high quality regions keep original, low quality get blurred
        result = (image * alpha + blurred * (1 - alpha)).astype(np.uint8)
        return result

    except ImportError:
        logger.warning("OpenCV not available, skipping selective blur")
        return image


def _compress_with_compressai(
    image: np.ndarray,
    quality_map: np.ndarray,
    preset: str,
    output_path: Path,
):
    """
    Neural compression using CompressAI cheng2020-anchor model.

    Strategy:
    1. Encode the full image with the neural codec
    2. Apply selective blur to background before encoding for better compression
    3. Use quality level based on preset
    """
    import torch
    from compressai.zoo import cheng2020_anchor
    from PIL import Image as PILImage

    quality_levels = {"low": 1, "medium": 3, "high": 4, "max": 6}
    quality = quality_levels.get(preset, 3)

    logger.info(f"CompressAI encoding at quality={quality}")

    # Load model
    model = cheng2020_anchor(quality=quality, pretrained=True)
    model.eval()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = model.to(device)

    # Preprocess: apply selective blur for background, then encode
    blurred_image = _apply_selective_blur(image, quality_map, preset)

    # Convert to tensor: (1, 3, H, W) normalized to [0, 1]
    h, w = blurred_image.shape[:2]
    # Pad to multiple of 64 (required by the model)
    pad_h = (64 - h % 64) % 64
    pad_w = (64 - w % 64) % 64
    if pad_h or pad_w:
        blurred_image = np.pad(
            blurred_image,
            ((0, pad_h), (0, pad_w), (0, 0)),
            mode="reflect",
        )

    x = torch.from_numpy(blurred_image).permute(2, 0, 1).float().unsqueeze(0) / 255.0
    x = x.to(device)

    with torch.no_grad():
        out = model.forward(x)
        reconstructed = out["x_hat"]

    # Convert back to numpy and remove padding
    recon = reconstructed.squeeze(0).permute(1, 2, 0).cpu().numpy()
    recon = np.clip(recon * 255, 0, 255).astype(np.uint8)
    if pad_h or pad_w:
        recon = recon[:h, :w, :]

    # Save as WebP
    result_img = PILImage.fromarray(recon)
    result_img.save(output_path, "WEBP", quality=85, method=4)

    logger.info(f"CompressAI compression complete: {output_path}")


def _validate_and_adjust(
    original_image: np.ndarray,
    output_path: Path,
    quality_map: np.ndarray,
    preset: str,
    regions: list,
    task_guarantees: dict,
    semantic_priorities: dict | None,
    max_iterations: int = 3,
):
    """
    Patent #2: Task-preservation feedback loop.
    Run downstream validators on compressed output. If accuracy is below
    threshold, increase quality for relevant regions and re-compress.
    """
    from app.compression.task_validator import validate_tasks

    for iteration in range(max_iterations):
        # Load the compressed output
        compressed_img = np.array(Image.open(output_path).convert("RGB"))

        # Run validators
        results = validate_tasks(original_image, compressed_img, task_guarantees)

        # Check if all guarantees are met
        all_met = all(r["met"] for r in results.values())
        if all_met:
            logger.info(f"All task guarantees met after iteration {iteration}")
            return

        # Boost quality for failing tasks
        logger.info(f"Task guarantees not met (iteration {iteration}): {results}")
        quality_map = _boost_quality_for_failing_tasks(quality_map, results, regions)

        # Re-compress with boosted quality
        _compress_traditional(original_image, quality_map, "high", output_path)

    logger.warning(f"Could not meet all task guarantees after {max_iterations} iterations")


def _boost_quality_for_failing_tasks(
    quality_map: np.ndarray,
    validation_results: dict,
    regions: list,
) -> np.ndarray:
    """Increase quality in regions relevant to failing tasks."""
    boosted = quality_map.copy()

    for task_name, result in validation_results.items():
        if result["met"]:
            continue

        # Boost relevant regions based on task type
        if "ocr" in task_name.lower():
            # Boost all text-like regions
            for r in regions:
                if r.class_name in ("book", "laptop", "tv", "cell phone"):
                    if r.mask is not None:
                        boosted[r.mask] = np.minimum(boosted[r.mask] + 0.2, 1.0)
        elif "face" in task_name.lower():
            for r in regions:
                if r.class_name == "person":
                    if r.mask is not None:
                        boosted[r.mask] = np.minimum(boosted[r.mask] + 0.2, 1.0)
        else:
            # Generic boost: increase overall quality
            boosted = np.minimum(boosted + 0.1, 1.0)

    return boosted
