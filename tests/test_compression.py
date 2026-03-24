"""Tests for compression modules (unit tests that don't need ML models)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from app.compression.quality_map import (
    DEFAULT_CLASS_IMPORTANCE,
    DEFAULT_IMPORTANCE,
    PRESET_MULTIPLIERS,
    _get_importance,
    build_pixel_quality_map,
    quality_map_to_jpeg_quality,
    regions_to_ffmpeg_addroi,
)
from app.compression.segmentation import DetectedRegion, summarize_regions


class TestQualityMap:
    def test_quality_map_to_jpeg_quality_range(self):
        assert quality_map_to_jpeg_quality(0.0) == 20
        assert quality_map_to_jpeg_quality(1.0) == 95
        assert 20 <= quality_map_to_jpeg_quality(0.5) <= 95

    def test_build_pixel_quality_map_no_regions(self):
        qmap = build_pixel_quality_map([], (100, 100), "medium")
        assert qmap.shape == (100, 100)
        assert qmap.dtype == np.float32
        # Should be background importance * medium multiplier
        expected = 0.15 * 0.7
        assert np.allclose(qmap, expected, atol=0.01)

    def test_build_pixel_quality_map_with_region(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[20:50, 30:70] = True
        regions = [
            DetectedRegion(
                bbox=(30, 20, 70, 50),
                mask=mask,
                class_name="person",
                confidence=0.9,
            )
        ]
        qmap = build_pixel_quality_map(regions, (100, 100), "medium")
        # Region should have higher quality than background
        assert qmap[35, 50] > qmap[0, 0]

    def test_build_pixel_quality_map_custom_priorities(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[20:50, 30:70] = True
        regions = [
            DetectedRegion(
                bbox=(30, 20, 70, 50),
                mask=mask,
                class_name="product",
                confidence=0.9,
            )
        ]
        # Custom priority for "product" class
        priorities = {"product": 0.99, "background": 0.05}
        qmap = build_pixel_quality_map(regions, (100, 100), "max", priorities)
        # Product region should be near max quality
        assert qmap[35, 50] > 0.9
        # Background should be very low
        assert qmap[0, 0] < 0.1

    def test_regions_to_ffmpeg_addroi_empty(self):
        result = regions_to_ffmpeg_addroi([], "medium", 1920, 1080)
        assert result == ""

    def test_regions_to_ffmpeg_addroi_with_regions(self):
        regions = [
            DetectedRegion(
                bbox=(100, 50, 300, 250),
                mask=None,
                class_name="person",
                confidence=0.9,
            )
        ]
        result = regions_to_ffmpeg_addroi(regions, "medium", 1920, 1080)
        assert "addroi" in result
        assert "x=100" in result
        assert "y=50" in result
        assert "qoffset" in result

    def test_get_importance_user_override(self):
        assert _get_importance("person", {"person": 0.5}) == 0.5

    def test_get_importance_default_class(self):
        assert _get_importance("person") == DEFAULT_CLASS_IMPORTANCE["person"]

    def test_get_importance_unknown_class(self):
        assert _get_importance("alien_spaceship") == DEFAULT_IMPORTANCE

    def test_preset_multipliers_values(self):
        assert PRESET_MULTIPLIERS["low"] < PRESET_MULTIPLIERS["max"]
        assert len(PRESET_MULTIPLIERS) == 4

    def test_regions_to_ffmpeg_addroi_low_importance_skipped(self):
        """Regions with importance < 0.3 after multiplier should be skipped."""
        regions = [
            DetectedRegion(
                bbox=(0, 0, 100, 100),
                mask=None,
                class_name="chair",  # 0.30 default importance
                confidence=0.9,
            )
        ]
        # "low" preset multiplier is 0.50, so 0.30 * 0.50 = 0.15 < 0.3 → skipped
        result = regions_to_ffmpeg_addroi(regions, "low", 1920, 1080)
        assert result == ""

    def test_regions_to_ffmpeg_addroi_multiple_regions(self):
        regions = [
            DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="person", confidence=0.9),
            DetectedRegion(bbox=(200, 200, 400, 400), mask=None, class_name="cat", confidence=0.8),
        ]
        result = regions_to_ffmpeg_addroi(regions, "high", 1920, 1080)
        # Should have comma-separated addroi filters
        assert result.count("addroi") == 2
        assert "," in result

    def test_build_pixel_quality_map_bbox_fallback(self):
        """When mask is None, bbox is used as fallback."""
        regions = [
            DetectedRegion(
                bbox=(10, 20, 50, 60),
                mask=None,
                class_name="person",
                confidence=0.9,
            )
        ]
        qmap = build_pixel_quality_map(regions, (100, 100), "medium")
        # Inside bbox should have higher quality
        assert qmap[40, 30] > qmap[0, 0]

    def test_build_pixel_quality_map_preset_comparison(self):
        """Higher preset should produce higher quality values."""
        regions = [
            DetectedRegion(bbox=(10, 10, 50, 50), mask=None, class_name="person", confidence=0.9)
        ]
        qmap_low = build_pixel_quality_map(regions, (100, 100), "low")
        qmap_max = build_pixel_quality_map(regions, (100, 100), "max")
        # Max should have higher average quality than low
        assert np.mean(qmap_max) > np.mean(qmap_low)


class TestSegmentation:
    def test_summarize_regions_empty(self):
        assert summarize_regions([]) == {}

    def test_summarize_regions(self):
        regions = [
            DetectedRegion(bbox=(0, 0, 10, 10), mask=None, class_name="person", confidence=0.9),
            DetectedRegion(bbox=(0, 0, 10, 10), mask=None, class_name="person", confidence=0.8),
            DetectedRegion(bbox=(0, 0, 10, 10), mask=None, class_name="car", confidence=0.7),
        ]
        summary = summarize_regions(regions)
        assert summary == {"person": 2, "car": 1}


# --- Image compression pipeline tests ---


class TestCompressImage:
    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image.build_pixel_quality_map")
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image.Image")
    def test_use_ai_false_skips_compressai(
        self, mock_pil, mock_trad, mock_qmap, mock_summarize, mock_detect
    ):
        from app.compression.image import compress_image

        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img
        mock_qmap.return_value = np.zeros((100, 100), dtype=np.float32)

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((100, 100, 3), dtype=np.uint8)
        ):
            result = compress_image(Path("/in.jpg"), Path("/out.webp"), "medium", use_ai=False)

        mock_trad.assert_called_once()
        assert result == {"regions_detected": {}}

    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image.build_pixel_quality_map")
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image._compress_with_compressai", side_effect=Exception("No GPU"))
    @patch("app.compression.image.Image")
    def test_compressai_failure_falls_back(
        self, mock_pil, mock_compressai, mock_trad, mock_qmap, mock_summarize, mock_detect
    ):
        from app.compression.image import compress_image

        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img
        mock_qmap.return_value = np.zeros((100, 100), dtype=np.float32)

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((100, 100, 3), dtype=np.uint8)
        ):
            compress_image(Path("/in.jpg"), Path("/out.webp"), "medium", use_ai=True)

        # CompressAI failed, should fall back to traditional
        mock_compressai.assert_called_once()
        mock_trad.assert_called_once()

    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image.build_pixel_quality_map")
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image._validate_and_adjust")
    @patch("app.compression.image.Image")
    def test_task_guarantees_triggers_validation(
        self, mock_pil, mock_validate, mock_trad, mock_qmap, mock_summarize, mock_detect
    ):
        from app.compression.image import compress_image

        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img
        mock_qmap.return_value = np.zeros((100, 100), dtype=np.float32)

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((100, 100, 3), dtype=np.uint8)
        ):
            compress_image(
                Path("/in.jpg"),
                Path("/out.webp"),
                "medium",
                use_ai=False,
                task_guarantees={"ocr_accuracy": 0.9},
            )

        mock_validate.assert_called_once()

    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image.build_pixel_quality_map")
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image.Image")
    def test_semantic_priorities_passed_through(
        self, mock_pil, mock_trad, mock_qmap, mock_summarize, mock_detect
    ):
        from app.compression.image import compress_image

        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img
        mock_qmap.return_value = np.zeros((100, 100), dtype=np.float32)

        priorities = {"face": 0.99}
        with patch(
            "app.compression.image.np.array", return_value=np.zeros((100, 100, 3), dtype=np.uint8)
        ):
            compress_image(
                Path("/in.jpg"),
                Path("/out.webp"),
                "medium",
                use_ai=False,
                semantic_priorities=priorities,
            )

        # build_pixel_quality_map should receive semantic_priorities
        call_args = mock_qmap.call_args
        assert call_args[0][3] == priorities


class TestApplySelectiveBlur:
    def test_with_cv2_blends_images(self):
        from app.compression.image import _apply_selective_blur

        image = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        quality_map = np.ones((50, 50), dtype=np.float32)  # All max quality
        result = _apply_selective_blur(image, quality_map, "medium")
        # With all-1.0 quality map, result should be close to original
        assert result.shape == image.shape
        assert np.allclose(result, image, atol=1)

    def test_without_cv2_returns_original(self):
        from app.compression.image import _apply_selective_blur

        image = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        quality_map = np.zeros((50, 50), dtype=np.float32)

        with patch.dict("sys.modules", {"cv2": None}):
            result = _apply_selective_blur(image, quality_map, "medium")
        # When cv2 import fails, returns image unchanged
        assert np.array_equal(result, image)


class TestBoostQualityForFailingTasks:
    def test_ocr_failure_boosts_text_regions(self):
        from app.compression.image import _boost_quality_for_failing_tasks

        quality_map = np.full((100, 100), 0.5, dtype=np.float32)
        mask = np.zeros((100, 100), dtype=bool)
        mask[10:30, 10:30] = True
        regions = [
            DetectedRegion(bbox=(10, 10, 30, 30), mask=mask, class_name="laptop", confidence=0.9),
        ]
        results = {"ocr_accuracy": {"met": False, "score": 0.5, "threshold": 0.9}}
        boosted = _boost_quality_for_failing_tasks(quality_map, results, regions)
        # Laptop region should be boosted
        assert boosted[20, 20] > quality_map[20, 20]
        # Non-region area should be unchanged
        assert boosted[0, 0] == quality_map[0, 0]

    def test_face_failure_boosts_person_regions(self):
        from app.compression.image import _boost_quality_for_failing_tasks

        quality_map = np.full((100, 100), 0.5, dtype=np.float32)
        mask = np.zeros((100, 100), dtype=bool)
        mask[40:60, 40:60] = True
        regions = [
            DetectedRegion(bbox=(40, 40, 60, 60), mask=mask, class_name="person", confidence=0.9),
        ]
        results = {"face_quality": {"met": False, "score": 0.3, "threshold": 0.8}}
        boosted = _boost_quality_for_failing_tasks(quality_map, results, regions)
        assert boosted[50, 50] > quality_map[50, 50]

    def test_unknown_task_generic_boost(self):
        from app.compression.image import _boost_quality_for_failing_tasks

        quality_map = np.full((50, 50), 0.5, dtype=np.float32)
        results = {"custom_task": {"met": False, "score": 0.4, "threshold": 0.8}}
        boosted = _boost_quality_for_failing_tasks(quality_map, results, [])
        # Generic boost adds 0.1 everywhere
        assert np.allclose(boosted, 0.6, atol=0.01)

    def test_met_tasks_not_boosted(self):
        from app.compression.image import _boost_quality_for_failing_tasks

        quality_map = np.full((50, 50), 0.5, dtype=np.float32)
        results = {"ocr_accuracy": {"met": True, "score": 0.95, "threshold": 0.9}}
        boosted = _boost_quality_for_failing_tasks(quality_map, results, [])
        assert np.array_equal(boosted, quality_map)


class TestValidateAndAdjust:
    @patch("app.compression.task_validator.validate_tasks")
    @patch("app.compression.image.Image")
    def test_all_met_returns_early(self, mock_pil, mock_validate):
        from app.compression.image import _validate_and_adjust

        mock_validate.return_value = {"ocr": {"met": True, "score": 0.95, "threshold": 0.9}}
        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((50, 50, 3), dtype=np.uint8)
        ):
            _validate_and_adjust(
                np.zeros((50, 50, 3), dtype=np.uint8),
                Path("/out.webp"),
                np.zeros((50, 50), dtype=np.float32),
                "medium",
                [],
                {"ocr": 0.9},
                None,
            )

        # Should only call validate once (met on first iteration)
        assert mock_validate.call_count == 1

    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image._boost_quality_for_failing_tasks")
    @patch("app.compression.task_validator.validate_tasks")
    @patch("app.compression.image.Image")
    def test_failing_task_retries(self, mock_pil, mock_validate, mock_boost, mock_trad):
        from app.compression.image import _validate_and_adjust

        # First call: not met, second call: met
        mock_validate.side_effect = [
            {"ocr": {"met": False, "score": 0.5, "threshold": 0.9}},
            {"ocr": {"met": True, "score": 0.95, "threshold": 0.9}},
        ]
        mock_boost.return_value = np.zeros((50, 50), dtype=np.float32)
        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((50, 50, 3), dtype=np.uint8)
        ):
            _validate_and_adjust(
                np.zeros((50, 50, 3), dtype=np.uint8),
                Path("/out.webp"),
                np.zeros((50, 50), dtype=np.float32),
                "medium",
                [],
                {"ocr": 0.9},
                None,
            )

        assert mock_validate.call_count == 2
        mock_boost.assert_called_once()
        mock_trad.assert_called_once()
