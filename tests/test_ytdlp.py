import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from core import _1_ytdlp


class FindVideoFilesTests(unittest.TestCase):
    @patch.object(_1_ytdlp, "load_key", return_value=["mp4"])
    def test_keeps_output_prefixed_inputs_and_ignores_generated_videos(self, _):
        for input_name in ("output.mp4", "output tutorial.mp4", "OUTPUT.MP4", "output_sub tutorial.mp4"):
            with self.subTest(input_name=input_name), tempfile.TemporaryDirectory() as temp_dir:
                previous_cwd = os.getcwd()
                try:
                    os.chdir(temp_dir)
                    output_dir = Path("output")
                    output_dir.mkdir()
                    for filename in (input_name, "output_sub.mp4", "output_sub.mkv", "output_dub.mp4"):
                        (output_dir / filename).touch()

                    result = _1_ytdlp.find_video_files()

                    self.assertEqual(Path(result).name, input_name)
                finally:
                    os.chdir(previous_cwd)

    @patch.object(_1_ytdlp, "load_key", return_value=["mp4"])
    def test_absolute_directory_and_case_insensitive_generated_names(self, _):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "custom output"
            output.mkdir()
            for filename in ("output tutorial.MP4", "OUTPUT_SUB.MP4", "Output_Dub.mp4"):
                (output / filename).touch()
            (output / "folder.mp4").mkdir()
            self.assertEqual(Path(_1_ytdlp.find_video_files(str(output))).name, "output tutorial.MP4")

    @patch.object(_1_ytdlp, "load_key", return_value=["mp4"])
    def test_multiple_real_inputs_remain_ambiguous(self, _):
        with tempfile.TemporaryDirectory() as temp_dir:
            for filename in ("output.mp4", "other.mp4"):
                (Path(temp_dir) / filename).touch()
            with self.assertRaisesRegex(ValueError, "found 2"):
                _1_ytdlp.find_video_files(temp_dir)

    @patch.object(_1_ytdlp, "load_key", return_value=["mp4", "mkv"])
    def test_generated_videos_are_not_treated_as_inputs(self, _):
        with tempfile.TemporaryDirectory() as temp_dir:
            previous_cwd = os.getcwd()
            try:
                os.chdir(temp_dir)
                output_dir = Path("output")
                output_dir.mkdir()
                (output_dir / "output_sub.mp4").touch()
                (output_dir / "output_sub.mkv").touch()
                (output_dir / "output_dub.mp4").touch()

                with self.assertRaisesRegex(ValueError, "found 0"):
                    _1_ytdlp.find_video_files()
            finally:
                os.chdir(previous_cwd)


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------------
# YouTube cookies (#525)
# ------------------------------------------------------------------

def _ytdlp_options(monkeypatch, tmp_path, youtube):
    import core._1_ytdlp as module

    recorded = {}

    class Download:
        def __init__(self, opts): recorded.update(opts)
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def download(self, urls): pass

    monkeypatch.setattr(module, "load_key", lambda key: youtube)
    monkeypatch.setattr(module, "update_ytdlp", lambda: Download)
    monkeypatch.setattr(module, "find_video_files", lambda path: "synthetic.mp4")
    monkeypatch.setattr(module, "write_input_manifest", lambda *args: None)
    module.download_video_ytdlp("https://video.example.com/item", str(tmp_path))
    return recorded


def test_cookies_file_is_passed_to_the_downloader(monkeypatch, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    opts = _ytdlp_options(monkeypatch, tmp_path, {"cookies_path": f' "{cookies}" '})

    assert opts["cookiefile"] == str(cookies)


@pytest.mark.parametrize("youtube", [{}, {"cookies_path": None}, {"cookies_path": ""}, {"cookies_path": "  "}])
def test_download_without_cookies(monkeypatch, tmp_path, youtube):
    assert "cookiefile" not in _ytdlp_options(monkeypatch, tmp_path, youtube)


def test_missing_cookies_file_is_reported(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="Cookies file not found"):
        _ytdlp_options(monkeypatch, tmp_path, {"cookies_path": str(tmp_path / "nothing.txt")})


@pytest.mark.parametrize("message,expected", [
    ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser or --cookies", True),
    ("ERROR: [youtube] abc: Sign in to confirm your age.", True),
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", False),
])
def test_needs_cookies(message, expected):
    from core._1_ytdlp import needs_cookies

    assert needs_cookies(Exception(message)) is expected
