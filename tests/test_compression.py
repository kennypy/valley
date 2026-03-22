"""Tests for compression modules (unit tests that don't need ML models)."""

import numpy as np
import pytest

from app.compression.quality_map import (
    DEFAULT_CLASS_IMPORTANCE,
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
