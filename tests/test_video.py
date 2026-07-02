"""Tests for the video compression pipeline."""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.compression.segmentation import DetectedRegion
from app.compression.video import (
    CRF_PRESETS,
    _deduplicate_regions,
    _encode_video,
    _extract_keyframes,
    _ffprobe,
    _monitor_progress,
    _parse_fps,
    compress_video,
)


class TestParseFps:
    def test_fraction(self):
        assert _parse_fps("30/1") == 30.0

    def test_decimal(self):
        assert _parse_fps("29.97") == 29.97

    def test_zero_denominator(self):
        assert _parse_fps("30/0") == 30.0

    def test_fraction_non_integer(self):
        assert abs(_parse_fps("30000/1001") - 29.97) < 0.01


class TestFfprobe:
    @patch("app.compression.video.subprocess.run")
    def test_parses_video_metadata(self, mock_run):
        probe_output = {
            "format": {"duration": "120.5"},
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "r_frame_rate": "24/1",
                    "codec_name": "h264",
                }
            ],
        }
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(probe_output))

        result = _ffprobe(Path("/fake/video.mp4"))

        assert result["duration"] == "120.5"
        assert result["width"] == 1920
        assert result["height"] == 1080
        assert result["fps"] == 24.0
        assert result["codec"] == "h264"

    @patch("app.compression.video.subprocess.run")
    def test_failure_raises(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1, stderr="error details")
        with pytest.raises(RuntimeError, match="ffprobe failed"):
            _ffprobe(Path("/fake/video.mp4"))

    @patch("app.compression.video.subprocess.run")
    def test_no_video_stream_uses_defaults(self, mock_run):
        probe_output = {
            "format": {"duration": "10.0"},
            "streams": [{"codec_type": "audio"}],
        }
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(probe_output))
        result = _ffprobe(Path("/fake/audio.mp4"))
        assert result["duration"] == "10.0"
        assert "width" not in result  # No video stream found


class TestExtractKeyframes:
    @patch("app.compression.video.subprocess.run")
    def test_success(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        _extract_keyframes(Path("/fake/video.mp4"), Path("/tmp/kf"), fps=1)

        args = mock_run.call_args[0][0]
        assert "ffmpeg" in args
        assert "-vf" in args
        idx = args.index("-vf")
        assert args[idx + 1] == "fps=1"

    @patch("app.compression.video.subprocess.run")
    def test_failure_raises(self, mock_run):
        mock_run.return_value = MagicMock(returncode=1, stderr="extraction error")
        with pytest.raises(RuntimeError, match="Keyframe extraction failed"):
            _extract_keyframes(Path("/fake/video.mp4"), Path("/tmp/kf"))


class TestEncodeVideo:
    @patch("app.compression.video.subprocess.Popen")
    def test_encode_without_addroi(self, mock_popen):
        proc = MagicMock()
        proc.returncode = 0
        proc.wait.return_value = None
        mock_popen.return_value = proc

        _encode_video(Path("/in.mp4"), Path("/out.mp4"), "medium", "", 60.0, None)

        cmd = mock_popen.call_args[0][0]
        assert "-vf" not in cmd
        assert "-crf" in cmd
        idx = cmd.index("-crf")
        assert cmd[idx + 1] == "28"  # medium preset

    @patch("app.compression.video.subprocess.Popen")
    def test_encode_with_addroi(self, mock_popen):
        proc = MagicMock()
        proc.returncode = 0
        proc.wait.return_value = None
        mock_popen.return_value = proc

        addroi = "addroi=x=0:y=0:w=100:h=100:qoffset=-3/10"
        _encode_video(Path("/in.mp4"), Path("/out.mp4"), "high", addroi, 60.0, None)

        cmd = mock_popen.call_args[0][0]
        assert "-vf" in cmd
        vf_idx = cmd.index("-vf")
        assert cmd[vf_idx + 1] == addroi
        # -vf should be before -c:v
        cv_idx = cmd.index("-c:v")
        assert vf_idx < cv_idx

    @patch("app.compression.video.subprocess.Popen")
    def test_crf_preset_mapping(self, mock_popen):
        proc = MagicMock()
        proc.returncode = 0
        proc.wait.return_value = None
        mock_popen.return_value = proc

        for preset, expected_crf in CRF_PRESETS.items():
            _encode_video(Path("/in.mp4"), Path("/out.mp4"), preset, "", 60.0, None)
            cmd = mock_popen.call_args[0][0]
            idx = cmd.index("-crf")
            assert cmd[idx + 1] == str(expected_crf), (
                f"Preset {preset} should use CRF {expected_crf}"
            )

    @patch("app.compression.video.subprocess.Popen")
    def test_unknown_preset_defaults_to_28(self, mock_popen):
        proc = MagicMock()
        proc.returncode = 0
        proc.wait.return_value = None
        mock_popen.return_value = proc

        _encode_video(Path("/in.mp4"), Path("/out.mp4"), "unknown", "", 60.0, None)
        cmd = mock_popen.call_args[0][0]
        idx = cmd.index("-crf")
        assert cmd[idx + 1] == "28"

    @patch("app.compression.video.subprocess.Popen")
    def test_failure_raises(self, mock_popen):
        proc = MagicMock()
        proc.returncode = 1
        proc.wait.return_value = None
        mock_popen.return_value = proc

        with pytest.raises(RuntimeError, match="FFmpeg encoding failed"):
            _encode_video(Path("/in.mp4"), Path("/out.mp4"), "medium", "", 60.0, None)

    @patch("app.compression.video.subprocess.Popen")
    def test_stderr_goes_to_file_not_pipe(self, mock_popen):
        """stderr must not be a pipe — an undrained pipe can deadlock ffmpeg."""
        proc = MagicMock()
        proc.returncode = 0
        proc.wait.return_value = None
        mock_popen.return_value = proc

        _encode_video(Path("/in.mp4"), Path("/out.mp4"), "medium", "", 60.0, None)

        stderr_arg = mock_popen.call_args[1]["stderr"]
        assert stderr_arg is not subprocess.PIPE
        # No progress callback: stdout should be discarded, not an undrained pipe
        assert mock_popen.call_args[1]["stdout"] is subprocess.DEVNULL


class TestMonitorProgress:
    def test_progress_parsing(self):
        proc = MagicMock()
        # Simulate FFmpeg progress output
        proc.stdout = iter(
            [
                "frame=10\n",
                "out_time_us=30000000\n",  # 30s
                "frame=20\n",
                "out_time_us=60000000\n",  # 60s
            ]
        )
        proc.wait.return_value = None

        callback = MagicMock()
        _monitor_progress(proc, duration=120.0, callback=callback)

        # 30s / 120s = 25%, 60s / 120s = 50%
        assert callback.call_count == 2
        callback.assert_any_call(25)
        callback.assert_any_call(50)

    def test_progress_caps_at_99(self):
        proc = MagicMock()
        proc.stdout = iter(["out_time_us=130000000\n"])  # 130s > 120s duration
        proc.wait.return_value = None

        callback = MagicMock()
        _monitor_progress(proc, duration=120.0, callback=callback)

        callback.assert_called_once_with(99)


class TestDeduplicateRegions:
    def test_empty(self):
        assert _deduplicate_regions([]) == []

    def test_single(self):
        r = DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="person", confidence=0.9)
        result = _deduplicate_regions([r])
        assert result == [r]

    def test_duplicate_keeps_higher_confidence(self):
        r1 = DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="person", confidence=0.7)
        r2 = DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="person", confidence=0.9)
        result = _deduplicate_regions([r1, r2])
        assert len(result) == 1
        assert result[0].confidence == 0.9

    def test_different_bboxes_kept(self):
        r1 = DetectedRegion(bbox=(0, 0, 100, 100), mask=None, class_name="person", confidence=0.9)
        r2 = DetectedRegion(bbox=(200, 200, 300, 300), mask=None, class_name="car", confidence=0.8)
        result = _deduplicate_regions([r1, r2])
        assert len(result) == 2


class TestCompressVideo:
    @patch("shutil.rmtree")
    @patch("app.compression.video._encode_video")
    @patch("app.compression.video._extract_keyframes")
    @patch("app.compression.video._ffprobe")
    @patch("app.compression.video.tempfile.mkdtemp")
    def test_too_long_raises(
        self, mock_mkdtemp, mock_ffprobe, mock_extract, mock_encode, mock_rmtree
    ):
        mock_mkdtemp.return_value = "/tmp/kf"
        mock_ffprobe.return_value = {"duration": "99999", "width": 1920, "height": 1080}

        with pytest.raises(ValueError, match="Video too long"):
            compress_video(Path("/in.mp4"), Path("/out.mp4"), "medium")

    @patch("shutil.rmtree")
    @patch("app.compression.video._encode_video")
    @patch("app.compression.video._extract_keyframes")
    @patch("app.compression.video._ffprobe")
    @patch("app.compression.video.tempfile.mkdtemp")
    def test_too_high_resolution_raises(
        self, mock_mkdtemp, mock_ffprobe, mock_extract, mock_encode, mock_rmtree
    ):
        mock_mkdtemp.return_value = "/tmp/kf"
        mock_ffprobe.return_value = {"duration": "60", "width": 10000, "height": 5000}

        with pytest.raises(ValueError, match="resolution too high"):
            compress_video(Path("/in.mp4"), Path("/out.mp4"), "medium")

    @patch("shutil.rmtree")
    @patch("app.compression.video._encode_video")
    @patch("app.compression.video._extract_keyframes")
    @patch("app.compression.video._ffprobe")
    @patch("app.compression.video.tempfile.mkdtemp")
    def test_no_keyframes_compresses_without_roi(
        self, mock_mkdtemp, mock_ffprobe, mock_extract, mock_encode, mock_rmtree
    ):
        mock_mkdtemp.return_value = "/tmp/kf"
        mock_ffprobe.return_value = {"duration": "60", "width": 1920, "height": 1080}

        # No keyframe files produced
        with patch("pathlib.Path.glob", return_value=[]):
            result = compress_video(Path("/in.mp4"), Path("/out.mp4"), "medium")

        assert result == {"regions_detected": {}}
        mock_encode.assert_called_once()
        # addroi_filter should be empty string
        assert mock_encode.call_args[0][3] == ""

    @patch("shutil.rmtree")
    @patch("app.compression.video._encode_video")
    @patch(
        "app.compression.video.regions_to_ffmpeg_addroi",
        return_value="addroi=x=0:y=0:w=100:h=100:qoffset=-3/10",
    )
    @patch("app.compression.video.summarize_regions", return_value={"person": 1})
    @patch("app.compression.video.detect_regions_video_frame")
    @patch("app.compression.video._extract_keyframes")
    @patch("app.compression.video._ffprobe")
    @patch("app.compression.video.tempfile.mkdtemp")
    def test_full_pipeline_with_regions(
        self,
        mock_mkdtemp,
        mock_ffprobe,
        mock_extract,
        mock_detect,
        mock_summarize,
        mock_addroi,
        mock_encode,
        mock_rmtree,
    ):
        mock_mkdtemp.return_value = "/tmp/kf"
        mock_ffprobe.return_value = {"duration": "60", "width": 1920, "height": 1080}

        # Mock keyframe files
        mock_kf = MagicMock(spec=Path)
        region = DetectedRegion(
            bbox=(100, 100, 400, 400), mask=None, class_name="person", confidence=0.9
        )
        mock_detect.return_value = [region]

        with patch("pathlib.Path.glob", return_value=[mock_kf]):
            # Mock the PIL Image import inside the function
            mock_img = MagicMock()
            mock_img.convert.return_value = mock_img
            with patch("builtins.__import__", wraps=__import__):
                with patch("app.compression.video.np.array", return_value=MagicMock()):
                    mock_pil_image = MagicMock()
                    mock_pil_image.open.return_value.convert.return_value = MagicMock()
                    with patch.dict(
                        "sys.modules", {"PIL.Image": mock_pil_image, "PIL": MagicMock()}
                    ):
                        result = compress_video(Path("/in.mp4"), Path("/out.mp4"), "medium")

        assert result == {"regions_detected": {"person": 1}}
        mock_encode.assert_called_once()
        # addroi filter should be the non-empty string from mock
        assert mock_encode.call_args[0][3] != ""
