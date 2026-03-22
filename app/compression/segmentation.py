"""
Semantic segmentation module using YOLO for object detection and SAM for
pixel-precise mask refinement.

YOLO detects bounding boxes + class labels. SAM refines these into pixel masks
when needed (images only; video uses YOLO bboxes directly).
"""

import logging
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger(__name__)

# Lazy-loaded models (singletons)
_yolo_model = None
_sam_model = None


@dataclass
class DetectedRegion:
    bbox: tuple[int, int, int, int]  # x1, y1, x2, y2
    mask: np.ndarray | None  # H x W boolean mask (None for video mode)
    class_name: str
    confidence: float


def get_yolo_model():
    global _yolo_model
    if _yolo_model is None:
        from ultralytics import YOLO

        from app.config import settings

        logger.info(f"Loading YOLO model: {settings.YOLO_MODEL}")
        _yolo_model = YOLO(settings.YOLO_MODEL)
    return _yolo_model


def get_sam_model():
    global _sam_model
    if _sam_model is None:
        from ultralytics import SAM

        from app.config import settings

        logger.info(f"Loading SAM model: {settings.SAM_MODEL}")
        _sam_model = SAM(settings.SAM_MODEL)
    return _sam_model


def detect_regions(image: np.ndarray) -> list[DetectedRegion]:
    """
    Full detection pipeline for images: YOLO + SAM.
    Returns regions with pixel-precise masks.
    """
    yolo = get_yolo_model()
    results = yolo(image, verbose=False)

    if not results or len(results[0].boxes) == 0:
        return []

    detections = results[0]
    regions = []
    bboxes_for_sam = []

    for i, box in enumerate(detections.boxes):
        x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().astype(int)
        class_id = int(box.cls[0])
        class_name = detections.names[class_id]
        confidence = float(box.conf[0])

        if confidence < 0.3:
            continue

        region = DetectedRegion(
            bbox=(int(x1), int(y1), int(x2), int(y2)),
            mask=None,
            class_name=class_name,
            confidence=confidence,
        )
        regions.append(region)
        bboxes_for_sam.append([x1, y1, x2, y2])

    # Run SAM to get pixel masks for high-importance regions
    if bboxes_for_sam:
        try:
            sam = get_sam_model()
            sam_results = sam(image, bboxes=bboxes_for_sam, verbose=False)
            if sam_results and sam_results[0].masks is not None:
                masks = sam_results[0].masks.data.cpu().numpy()
                for i, region in enumerate(regions):
                    if i < len(masks):
                        region.mask = masks[i].astype(bool)
        except Exception as e:
            logger.warning(f"SAM refinement failed, using bbox masks: {e}")
            # Fallback: create rectangular masks from bboxes
            h, w = image.shape[:2]
            for region in regions:
                mask = np.zeros((h, w), dtype=bool)
                x1, y1, x2, y2 = region.bbox
                mask[y1:y2, x1:x2] = True
                region.mask = mask

    # Ensure all regions have masks (fallback to bbox)
    h, w = image.shape[:2]
    for region in regions:
        if region.mask is None:
            mask = np.zeros((h, w), dtype=bool)
            x1, y1, x2, y2 = region.bbox
            mask[y1:y2, x1:x2] = True
            region.mask = mask

    return regions


def detect_regions_video_frame(image: np.ndarray) -> list[DetectedRegion]:
    """
    Lightweight detection for video keyframes: YOLO only, no SAM.
    Returns bounding boxes without pixel masks.
    """
    yolo = get_yolo_model()
    results = yolo(image, verbose=False)

    if not results or len(results[0].boxes) == 0:
        return []

    detections = results[0]
    regions = []

    for box in detections.boxes:
        x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().astype(int)
        class_id = int(box.cls[0])
        class_name = detections.names[class_id]
        confidence = float(box.conf[0])

        if confidence < 0.3:
            continue

        regions.append(
            DetectedRegion(
                bbox=(int(x1), int(y1), int(x2), int(y2)),
                mask=None,
                class_name=class_name,
                confidence=confidence,
            )
        )

    return regions


def summarize_regions(regions: list[DetectedRegion]) -> dict:
    """Summarize detected regions into a count-by-class dict."""
    summary = {}
    for r in regions:
        summary[r.class_name] = summary.get(r.class_name, 0) + 1
    return summary
