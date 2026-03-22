"""Tests for the task validation module (Patent #2: Task-Preservation Guarantees)."""

import numpy as np
from unittest.mock import MagicMock, patch

from app.compression.task_validator import (
    _validate_face_detection,
    _validate_object_detection,
    _validate_ocr,
    _validate_structural_similarity,
    validate_tasks,
)


def _make_mock_yolo_results(names, boxes_data):
    """Helper to create mock YOLO results.

    boxes_data: list of (class_name, confidence) tuples
    """
    results = MagicMock()
    boxes = []
    for cls_name, conf in boxes_data:
        box = MagicMock()
        cls_id = list(names.values()).index(cls_name) if cls_name in names.values() else 0
        box.cls = [cls_id]
        box.conf = [conf]
        boxes.append(box)
    results.boxes = boxes
    results.names = names
    return [results]


class TestValidateTasks:
    @patch("app.compression.task_validator._validate_ocr", return_value=0.95)
    def test_ocr_routing(self, mock_ocr):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = validate_tasks(orig, comp, {"ocr_accuracy": 0.9})
        mock_ocr.assert_called_once()
        assert result["ocr_accuracy"]["met"] is True
        assert result["ocr_accuracy"]["score"] == 0.95
        assert result["ocr_accuracy"]["threshold"] == 0.9

    @patch("app.compression.task_validator._validate_face_detection", return_value=0.8)
    def test_face_routing(self, mock_face):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = validate_tasks(orig, comp, {"face_detection": 0.9})
        mock_face.assert_called_once()
        assert result["face_detection"]["met"] is False

    @patch("app.compression.task_validator._validate_object_detection", return_value=1.0)
    def test_object_detection_routing(self, mock_obj):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = validate_tasks(orig, comp, {"object_detection": 0.8})
        mock_obj.assert_called_once()
        assert result["object_detection"]["met"] is True

    @patch("app.compression.task_validator._validate_structural_similarity", return_value=0.85)
    def test_unknown_task_falls_back_to_ssim(self, mock_ssim):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = validate_tasks(orig, comp, {"custom_metric": 0.7})
        mock_ssim.assert_called_once()
        assert result["custom_metric"]["met"] is True

    def test_result_structure(self):
        with patch("app.compression.task_validator._validate_ocr", return_value=0.95):
            orig = np.zeros((10, 10, 3), dtype=np.uint8)
            comp = np.zeros((10, 10, 3), dtype=np.uint8)
            result = validate_tasks(orig, comp, {"ocr_accuracy": 0.9})
            entry = result["ocr_accuracy"]
            assert isinstance(entry["met"], bool)
            assert isinstance(entry["score"], float)
            assert isinstance(entry["threshold"], float)

    def test_multiple_tasks(self):
        with patch("app.compression.task_validator._validate_ocr", return_value=0.95):
            with patch("app.compression.task_validator._validate_face_detection", return_value=0.5):
                orig = np.zeros((10, 10, 3), dtype=np.uint8)
                comp = np.zeros((10, 10, 3), dtype=np.uint8)
                result = validate_tasks(
                    orig, comp, {"ocr_accuracy": 0.9, "face_quality": 0.8}
                )
                assert result["ocr_accuracy"]["met"] is True
                assert result["face_quality"]["met"] is False


class TestValidateOcr:
    @patch("app.compression.segmentation.get_yolo_model")
    def test_no_text_objects_returns_1(self, mock_get_model):
        names = {0: "person", 1: "car"}
        mock_model = MagicMock()
        mock_model.return_value = _make_mock_yolo_results(names, [("person", 0.9)])
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_ocr(orig, comp) == 1.0

    @patch("app.compression.segmentation.get_yolo_model")
    def test_preserved_text_objects(self, mock_get_model):
        names = {0: "laptop", 1: "person"}
        mock_model = MagicMock()
        # Both calls return same results - 1 laptop detected
        mock_model.return_value = _make_mock_yolo_results(names, [("laptop", 0.9)])
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_ocr(orig, comp) == 1.0

    @patch("app.compression.segmentation.get_yolo_model")
    def test_lost_text_objects(self, mock_get_model):
        names = {0: "laptop", 1: "person"}
        mock_model = MagicMock()
        # First call (original): 2 laptops, second call (compressed): 1 laptop
        mock_model.side_effect = [
            _make_mock_yolo_results(names, [("laptop", 0.9), ("laptop", 0.8)]),
            _make_mock_yolo_results(names, [("laptop", 0.9)]),
        ]
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_ocr(orig, comp) == 0.5

    @patch("app.compression.task_validator._validate_structural_similarity", return_value=0.85)
    @patch("app.compression.segmentation.get_yolo_model", side_effect=Exception("model error"))
    def test_fallback_on_exception(self, mock_model, mock_ssim):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = _validate_ocr(orig, comp)
        assert result == 0.85
        mock_ssim.assert_called_once()


class TestValidateFaceDetection:
    @patch("app.compression.segmentation.get_yolo_model")
    def test_no_persons_returns_1(self, mock_get_model):
        names = {0: "car", 1: "person"}
        mock_model = MagicMock()
        mock_model.return_value = _make_mock_yolo_results(names, [("car", 0.9)])
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_face_detection(orig, comp) == 1.0

    @patch("app.compression.segmentation.get_yolo_model")
    def test_preserved_persons(self, mock_get_model):
        names = {0: "person"}
        mock_model = MagicMock()
        mock_model.return_value = _make_mock_yolo_results(names, [("person", 0.9)])
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_face_detection(orig, comp) == 1.0

    @patch("app.compression.task_validator._validate_structural_similarity", return_value=0.7)
    @patch("app.compression.segmentation.get_yolo_model", side_effect=Exception("model error"))
    def test_fallback_on_exception(self, mock_model, mock_ssim):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = _validate_face_detection(orig, comp)
        assert result == 0.7


class TestValidateObjectDetection:
    @patch("app.compression.segmentation.get_yolo_model")
    def test_no_objects_returns_1(self, mock_get_model):
        names = {0: "person"}
        mock_model = MagicMock()
        # All detections below threshold
        mock_model.return_value = _make_mock_yolo_results(names, [("person", 0.1)])
        mock_get_model.return_value = mock_model

        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        assert _validate_object_detection(orig, comp) == 1.0

    @patch("app.compression.task_validator._validate_structural_similarity", return_value=0.6)
    @patch("app.compression.segmentation.get_yolo_model", side_effect=Exception("model error"))
    def test_fallback_on_exception(self, mock_model, mock_ssim):
        orig = np.zeros((10, 10, 3), dtype=np.uint8)
        comp = np.zeros((10, 10, 3), dtype=np.uint8)
        result = _validate_object_detection(orig, comp)
        assert result == 0.6


class TestValidateStructuralSimilarity:
    def test_identical_images(self):
        img = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        score = _validate_structural_similarity(img, img.copy())
        assert score > 0.95

    def test_different_images(self):
        white = np.full((50, 50, 3), 255, dtype=np.uint8)
        black = np.zeros((50, 50, 3), dtype=np.uint8)
        score = _validate_structural_similarity(white, black)
        assert score < 0.5

    def test_fallback_without_cv2(self):
        """When cv2 is not available, MSE-based fallback is used."""
        import sys

        img = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        # Temporarily remove cv2 from sys.modules to trigger ImportError
        cv2_backup = sys.modules.get("cv2")
        sys.modules["cv2"] = None  # Forces ImportError on import
        try:
            # Re-import won't re-execute but the local import in the function
            # will get None and raise ImportError (TypeError, actually)
            # The function has try/except ImportError
            score = _validate_structural_similarity(img, img.copy())
            # Either path should return a high score for identical images
            assert score > 0.95
        finally:
            if cv2_backup is not None:
                sys.modules["cv2"] = cv2_backup
            else:
                sys.modules.pop("cv2", None)
