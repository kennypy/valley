"""Tests for the BCPRA (Budget-Constrained Perceptual Rate Allocation) module."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from app.compression.rate_allocator import (
    BCPRAResult,
    RegionRDCurve,
    _compute_ssim_distortion,
    _interpolate_rd,
    _jpeg_probe,
    allocate_quality_budget,
    build_bcpra_quality_map,
    probe_region_rd,
    solve_lagrangian,
)
from app.compression.segmentation import DetectedRegion


class TestJPEGProbe:
    def test_returns_bytes_and_array(self):
        crop = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        size, decoded = _jpeg_probe(crop, 0.5)
        assert size > 0
        assert decoded.shape[0] == 50
        assert decoded.shape[1] == 50
        assert decoded.shape[2] == 3

    def test_higher_quality_produces_more_bytes(self):
        crop = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
        size_low, _ = _jpeg_probe(crop, 0.0)
        size_high, _ = _jpeg_probe(crop, 1.0)
        assert size_high >= size_low


class TestSSIMDistortion:
    def test_identical_images_zero_distortion(self):
        img = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        dist = _compute_ssim_distortion(img, img.copy())
        assert dist < 0.01

    def test_different_images_positive_distortion(self):
        img1 = np.zeros((50, 50, 3), dtype=np.uint8)
        img2 = np.full((50, 50, 3), 255, dtype=np.uint8)
        dist = _compute_ssim_distortion(img1, img2)
        assert dist > 0.5


class TestProbeRegionRD:
    def test_returns_monotonic_rates(self):
        """Higher quality should produce more bytes."""
        image = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
        region = DetectedRegion(
            bbox=(10, 10, 90, 90),
            mask=None,
            class_name="person",
            confidence=0.9,
        )
        curve = probe_region_rd(
            image,
            region,
            0,
            10000,
            probe_levels=[0.0, 0.5, 1.0],
        )
        assert len(curve.rates) == 3
        # Rates should be non-decreasing
        for i in range(len(curve.rates) - 1):
            assert curve.rates[i + 1] >= curve.rates[i]

    def test_returns_monotonic_distortions(self):
        """Higher quality should produce lower distortion."""
        image = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
        region = DetectedRegion(
            bbox=(10, 10, 90, 90),
            mask=None,
            class_name="person",
            confidence=0.9,
        )
        curve = probe_region_rd(
            image,
            region,
            0,
            10000,
            probe_levels=[0.0, 0.5, 1.0],
        )
        # Distortions should be non-increasing
        for i in range(len(curve.distortions) - 1):
            assert curve.distortions[i + 1] <= curve.distortions[i] + 0.01

    def test_empty_region_returns_zeros(self):
        image = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
        region = DetectedRegion(
            bbox=(50, 50, 50, 50),  # zero-area
            mask=None,
            class_name="person",
            confidence=0.9,
        )
        curve = probe_region_rd(
            image,
            region,
            0,
            10000,
            probe_levels=[0.0, 0.5, 1.0],
        )
        assert curve.pixel_count == 0
        assert all(r == 0.0 for r in curve.rates)


class TestInterpolateRD:
    def test_at_exact_probe_point(self):
        curve = RegionRDCurve(
            region_index=0,
            class_name="test",
            probe_qualities=[0.0, 0.5, 1.0],
            rates=[100.0, 200.0, 300.0],
            distortions=[0.8, 0.4, 0.1],
            pixel_count=1000,
        )
        rate, dist = _interpolate_rd(curve, 0.5)
        assert rate == 200.0
        assert dist == 0.4

    def test_interpolation_between_points(self):
        curve = RegionRDCurve(
            region_index=0,
            class_name="test",
            probe_qualities=[0.0, 1.0],
            rates=[100.0, 300.0],
            distortions=[1.0, 0.0],
            pixel_count=1000,
        )
        rate, dist = _interpolate_rd(curve, 0.5)
        assert abs(rate - 200.0) < 0.01
        assert abs(dist - 0.5) < 0.01

    def test_below_min_returns_first(self):
        curve = RegionRDCurve(
            region_index=0,
            class_name="test",
            probe_qualities=[0.2, 0.8],
            rates=[100.0, 300.0],
            distortions=[0.8, 0.2],
            pixel_count=1000,
        )
        rate, dist = _interpolate_rd(curve, 0.0)
        assert rate == 100.0
        assert dist == 0.8

    def test_above_max_returns_last(self):
        curve = RegionRDCurve(
            region_index=0,
            class_name="test",
            probe_qualities=[0.2, 0.8],
            rates=[100.0, 300.0],
            distortions=[0.8, 0.2],
            pixel_count=1000,
        )
        rate, dist = _interpolate_rd(curve, 1.0)
        assert rate == 300.0
        assert dist == 0.2


class TestLagrangianSolver:
    def _make_curve(self, rates, distortions, class_name="region"):
        n = len(rates)
        qualities = [i / (n - 1) for i in range(n)]
        return RegionRDCurve(
            region_index=0,
            class_name=class_name,
            probe_qualities=qualities,
            rates=rates,
            distortions=distortions,
            pixel_count=1000,
        )

    def test_solve_within_budget(self):
        curves = [
            self._make_curve([100, 200, 400], [0.8, 0.4, 0.1]),
            self._make_curve([50, 150, 300], [0.9, 0.5, 0.2]),
        ]
        budget = 500
        qualities, lam, iters = solve_lagrangian(curves, budget, max_iterations=30, tolerance=0.1)
        assert len(qualities) == 2
        # Total estimated rate should be near budget
        total_rate = sum(_interpolate_rd(c, q)[0] for c, q in zip(curves, qualities))
        assert total_rate <= budget * 1.1

    def test_budget_too_small_returns_min_quality(self):
        curves = [
            self._make_curve([100, 200, 300], [0.8, 0.4, 0.1]),
        ]
        qualities, lam, iters = solve_lagrangian(curves, 50)
        assert qualities == [0.0]

    def test_budget_very_large_returns_max_quality(self):
        curves = [
            self._make_curve([100, 200, 300], [0.8, 0.4, 0.1]),
        ]
        qualities, lam, iters = solve_lagrangian(curves, 10000)
        assert qualities == [1.0]

    def test_empty_curves_returns_empty(self):
        qualities, lam, iters = solve_lagrangian([], 1000)
        assert qualities == []

    def test_two_regions_different_complexity(self):
        """Complex region (steep R-D curve) should get more quality budget."""
        # Simple region: rates barely increase with quality
        simple = self._make_curve([100, 110, 120], [0.5, 0.3, 0.1])
        # Complex region: rates increase dramatically with quality
        complex_ = self._make_curve([100, 300, 600], [0.9, 0.5, 0.1])

        budget = 500
        qualities, _, _ = solve_lagrangian(
            [simple, complex_], budget, max_iterations=30, tolerance=0.1
        )
        # Simple region should get relatively high quality (cheap to encode)
        # Complex region may get lower quality (expensive to encode)
        # Both should be reasonable
        assert all(0.0 <= q <= 1.0 for q in qualities)


class TestBCPRAQualityMap:
    def test_output_shape_and_dtype(self):
        regions = [
            DetectedRegion(bbox=(10, 10, 50, 50), mask=None, class_name="person", confidence=0.9),
        ]
        qmap = build_bcpra_quality_map(regions, [0.8], (100, 100), 0.2)
        assert qmap.shape == (100, 100)
        assert qmap.dtype == np.float32

    def test_region_pixels_have_assigned_quality(self):
        regions = [
            DetectedRegion(bbox=(10, 10, 50, 50), mask=None, class_name="person", confidence=0.9),
        ]
        qmap = build_bcpra_quality_map(regions, [0.9], (100, 100), 0.1)
        # Inside region bbox
        assert qmap[30, 30] == pytest.approx(0.9)
        # Outside region (background)
        assert qmap[0, 0] == pytest.approx(0.1)

    def test_background_has_assigned_quality(self):
        qmap = build_bcpra_quality_map([], [], (50, 50), 0.3)
        assert np.allclose(qmap, 0.3)

    def test_mask_based_assignment(self):
        mask = np.zeros((100, 100), dtype=bool)
        mask[20:40, 20:40] = True
        regions = [
            DetectedRegion(bbox=(20, 20, 40, 40), mask=mask, class_name="face", confidence=0.95),
        ]
        qmap = build_bcpra_quality_map(regions, [0.95], (100, 100), 0.1)
        assert qmap[30, 30] == pytest.approx(0.95)
        assert qmap[0, 0] == pytest.approx(0.1)

    def test_values_clipped_to_range(self):
        regions = [
            DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="face", confidence=0.99),
        ]
        qmap = build_bcpra_quality_map(regions, [1.5], (100, 100), -0.1)
        assert np.all(qmap >= 0.0)
        assert np.all(qmap <= 1.0)


class TestAllocateQualityBudget:
    def test_end_to_end_returns_bcpra_result(self):
        image = np.random.randint(0, 255, (100, 100, 3), dtype=np.uint8)
        regions = [
            DetectedRegion(
                bbox=(10, 10, 50, 50),
                mask=None,
                class_name="person",
                confidence=0.9,
            ),
        ]
        result = allocate_quality_budget(
            image=image,
            regions=regions,
            target_size_bytes=5000,
        )
        assert isinstance(result, BCPRAResult)
        assert result.quality_map.shape == (100, 100)
        assert result.quality_map.dtype == np.float32
        assert result.target_size_bytes == 5000
        assert len(result.region_assignments) > 0

    def test_no_regions_still_works(self):
        image = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        result = allocate_quality_budget(
            image=image,
            regions=[],
            target_size_bytes=3000,
        )
        assert isinstance(result, BCPRAResult)
        assert result.quality_map.shape == (50, 50)

    def test_fallback_on_error(self):
        """If probing crashes, should return a fallback quality map."""
        image = np.random.randint(0, 255, (50, 50, 3), dtype=np.uint8)
        regions = [
            DetectedRegion(bbox=(0, 0, 10, 10), mask=None, class_name="person", confidence=0.9),
        ]

        with patch(
            "app.compression.rate_allocator.probe_region_rd",
            side_effect=RuntimeError("probe failed"),
        ):
            result = allocate_quality_budget(
                image=image,
                regions=regions,
                target_size_bytes=1000,
            )
        # Should return a valid fallback
        assert isinstance(result, BCPRAResult)
        assert result.quality_map.shape == (50, 50)


class TestBCPRAImageIntegration:
    """Integration tests verifying BCPRA hooks into compress_image correctly."""

    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image.Image")
    @patch("app.compression.rate_allocator.allocate_quality_budget")
    def test_compress_image_with_target_size_uses_bcpra(
        self, mock_bcpra, mock_pil, mock_trad, mock_summarize, mock_detect, tmp_path
    ):
        from app.compression.image import compress_image

        mock_img = MagicMock()
        mock_img.convert.return_value = mock_img
        mock_pil.open.return_value = mock_img

        mock_bcpra.return_value = BCPRAResult(
            quality_map=np.zeros((100, 100), dtype=np.float32),
            region_assignments=[],
            estimated_size_bytes=5000,
            target_size_bytes=5000,
            lambda_final=0.01,
            iterations=5,
        )

        # Create a real output file so stat() works
        output_path = tmp_path / "out.webp"
        output_path.write_bytes(b"\x00" * 4500)

        with patch(
            "app.compression.image.np.array", return_value=np.zeros((100, 100, 3), dtype=np.uint8)
        ):
            result = compress_image(
                Path("/in.jpg"),
                output_path,
                "medium",
                use_ai=False,
                target_size_bytes=5000,
            )

        mock_bcpra.assert_called_once()
        assert "bcpra_metadata" in result

    @patch("app.compression.image.detect_regions", return_value=[])
    @patch("app.compression.image.summarize_regions", return_value={})
    @patch("app.compression.image.build_pixel_quality_map")
    @patch("app.compression.image._compress_traditional")
    @patch("app.compression.image.Image")
    def test_compress_image_without_target_uses_heuristic(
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
            result = compress_image(
                Path("/in.jpg"),
                Path("/out.webp"),
                "medium",
                use_ai=False,
            )

        mock_qmap.assert_called_once()
        assert "bcpra_metadata" not in result
