"""
Task validation module for Patent #2: Task-Preservation Guarantees.

Runs downstream task validators (OCR, face detection, object detection) on
compressed output and compares accuracy against the original image.
Returns whether each guarantee threshold is met.
"""

import logging

import numpy as np

logger = logging.getLogger(__name__)


def validate_tasks(
    original: np.ndarray,
    compressed: np.ndarray,
    guarantees: dict[str, float],
) -> dict[str, dict]:
    """
    Run all requested task validations.

    Args:
        original: Original image as numpy array
        compressed: Compressed image as numpy array
        guarantees: Dict of task_name -> accuracy_threshold (0.0 to 1.0)

    Returns:
        Dict of task_name -> {"met": bool, "score": float, "threshold": float}
    """
    results = {}

    for task_name, threshold in guarantees.items():
        task_lower = task_name.lower()

        if "ocr" in task_lower:
            score = _validate_ocr(original, compressed)
        elif "face" in task_lower:
            score = _validate_face_detection(original, compressed)
        elif "object" in task_lower or "detection" in task_lower:
            score = _validate_object_detection(original, compressed)
        else:
            logger.warning(f"Unknown task type: {task_name}, using structural similarity")
            score = _validate_structural_similarity(original, compressed)

        results[task_name] = {
            "met": score >= threshold,
            "score": round(score, 4),
            "threshold": threshold,
        }

    return results


def _validate_structural_similarity(original: np.ndarray, compressed: np.ndarray) -> float:
    """Compute structural similarity as a fallback metric."""
    try:
        import cv2

        gray_orig = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
        gray_comp = cv2.cvtColor(compressed, cv2.COLOR_RGB2GRAY)

        # Resize compressed to match original if needed
        if gray_orig.shape != gray_comp.shape:
            gray_comp = cv2.resize(gray_comp, (gray_orig.shape[1], gray_orig.shape[0]))

        # Simple SSIM approximation
        c1 = 6.5025  # (0.01 * 255)^2
        c2 = 58.5225  # (0.03 * 255)^2

        mu1 = cv2.GaussianBlur(gray_orig.astype(float), (11, 11), 1.5)
        mu2 = cv2.GaussianBlur(gray_comp.astype(float), (11, 11), 1.5)

        mu1_sq = mu1 * mu1
        mu2_sq = mu2 * mu2
        mu1_mu2 = mu1 * mu2

        sigma1_sq = cv2.GaussianBlur(gray_orig.astype(float) ** 2, (11, 11), 1.5) - mu1_sq
        sigma2_sq = cv2.GaussianBlur(gray_comp.astype(float) ** 2, (11, 11), 1.5) - mu2_sq
        sigma12 = (
            cv2.GaussianBlur(
                gray_orig.astype(float) * gray_comp.astype(float), (11, 11), 1.5
            )
            - mu1_mu2
        )

        ssim_map = ((2 * mu1_mu2 + c1) * (2 * sigma12 + c2)) / (
            (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2)
        )

        return float(np.mean(ssim_map))

    except ImportError:
        # Fallback: normalized MSE-based similarity
        mse = np.mean((original.astype(float) - compressed.astype(float)) ** 2)
        return max(0.0, 1.0 - mse / 65025.0)  # 255^2


def _validate_ocr(original: np.ndarray, compressed: np.ndarray) -> float:
    """
    Validate text-region preservation between original and compressed images.

    NOTE: This uses YOLO object detection of text-bearing objects (book, laptop,
    tv, etc.) as a proxy metric. It does NOT perform actual OCR character-level
    accuracy comparison. The returned score represents the ratio of text-region
    detections preserved, not true OCR accuracy.
    """
    try:
        # Try using YOLO for text detection as a proxy
        from app.compression.segmentation import get_yolo_model

        model = get_yolo_model()

        orig_results = model(original, verbose=False)
        comp_results = model(compressed, verbose=False)

        # Count text-related detections in both
        text_classes = {"book", "laptop", "tv", "cell phone", "clock"}
        orig_text = sum(
            1
            for box in orig_results[0].boxes
            if orig_results[0].names[int(box.cls[0])] in text_classes and float(box.conf[0]) > 0.3
        )
        comp_text = sum(
            1
            for box in comp_results[0].boxes
            if comp_results[0].names[int(box.cls[0])] in text_classes and float(box.conf[0]) > 0.3
        )

        if orig_text == 0:
            return 1.0  # No text to preserve
        return min(1.0, comp_text / orig_text)

    except Exception as e:
        logger.warning(f"OCR validation failed: {e}")
        return _validate_structural_similarity(original, compressed)


def _validate_face_detection(original: np.ndarray, compressed: np.ndarray) -> float:
    """
    Compare face/person detection results between original and compressed.
    Returns detection preservation ratio (0.0 to 1.0).
    """
    try:
        from app.compression.segmentation import get_yolo_model

        model = get_yolo_model()

        orig_results = model(original, verbose=False)
        comp_results = model(compressed, verbose=False)

        person_class = "person"
        orig_persons = sum(
            1
            for box in orig_results[0].boxes
            if orig_results[0].names[int(box.cls[0])] == person_class and float(box.conf[0]) > 0.3
        )
        comp_persons = sum(
            1
            for box in comp_results[0].boxes
            if comp_results[0].names[int(box.cls[0])] == person_class and float(box.conf[0]) > 0.3
        )

        if orig_persons == 0:
            return 1.0
        return min(1.0, comp_persons / orig_persons)

    except Exception as e:
        logger.warning(f"Face validation failed: {e}")
        return _validate_structural_similarity(original, compressed)


def _validate_object_detection(original: np.ndarray, compressed: np.ndarray) -> float:
    """
    Compare all object detection results between original and compressed.
    Returns detection preservation ratio (0.0 to 1.0).
    """
    try:
        from app.compression.segmentation import get_yolo_model

        model = get_yolo_model()

        orig_results = model(original, verbose=False)
        comp_results = model(compressed, verbose=False)

        orig_count = sum(
            1 for box in orig_results[0].boxes if float(box.conf[0]) > 0.3
        )
        comp_count = sum(
            1 for box in comp_results[0].boxes if float(box.conf[0]) > 0.3
        )

        if orig_count == 0:
            return 1.0
        return min(1.0, comp_count / orig_count)

    except Exception as e:
        logger.warning(f"Object detection validation failed: {e}")
        return _validate_structural_similarity(original, compressed)
