"""Soft subtitles: SRT tracks muxed into an MP4 or MKV with the video copied (core/utils/soft_subtitles.py)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.utils import soft_subtitles, subtitle_style

SOURCE_SRT = "1\n00:00:00,000 --> 00:00:02,000\nJavaScript was created in just ten days.\n"
TRANSLATION_SRT = "1\n00:00:00,000 --> 00:00:02,000\nJavaScript se creó en solo diez días.\n"
BILINGUAL_SRT = ("1\n00:00:00,000 --> 00:00:02,000\nJavaScript was created in just ten days.\n"
                 "JavaScript se creó en solo diez días.\n")


def _settings(monkeypatch, **values):
    settings = {"target_language": "Spanish", **values}
    getter = lambda key, default: settings.get(key, default)
    monkeypatch.setattr(subtitle_style, "load_key_or", getter)
    monkeypatch.setattr(soft_subtitles, "load_key_or", getter)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("output").mkdir()
    Path("output/src.srt").write_text(SOURCE_SRT, encoding="utf-8")
    Path("output/trans.srt").write_text(TRANSLATION_SRT, encoding="utf-8")
    Path("output/src_trans.srt").write_text(BILINGUAL_SRT, encoding="utf-8")
    return tmp_path


# ------------
# The setting and the tracks
# ------------

def test_soft_mp4_is_the_default(monkeypatch):
    _settings(monkeypatch)
    assert subtitle_style.get_video_output() == "mp4"


def test_an_unknown_video_output_falls_back_to_mp4(monkeypatch):
    _settings(monkeypatch, **{"subtitle.video_output": "avi"})
    assert subtitle_style.get_video_output() == "mp4"


def test_bilingual_puts_the_combined_track_first(workspace, monkeypatch):
    _settings(monkeypatch)
    tracks = soft_subtitles.subtitle_tracks("subtitle", "output/src.srt", "output/trans.srt", "output/src_trans.srt")
    assert tracks == [("output/src_trans.srt", "Bilingual"), ("output/trans.srt", "Spanish"), ("output/src.srt", "Original")]


@pytest.mark.parametrize("mode, expected", [("translation", "output/trans.srt"), ("source", "output/src.srt")])
def test_a_single_language_is_one_track(workspace, monkeypatch, mode, expected):
    _settings(monkeypatch, **{"subtitle.sub_video_subtitles": mode})
    tracks = soft_subtitles.subtitle_tracks("subtitle", "output/src.srt", "output/trans.srt", "output/src_trans.srt")
    assert [srt for srt, _ in tracks] == [expected]


def test_the_first_track_is_the_default_one():
    args = soft_subtitles.subtitle_outputs([("a.srt", "A"), ("b.srt", "B")], 2, "mkv")
    assert args[:4] == ["-map", "2:0", "-map", "3:0"]
    assert args[args.index("-c:s") + 1] == "srt"
    assert args[args.index("-disposition:s:0") + 1] == "default"
    assert args[args.index("-disposition:s:1") + 1] == "0"


# ------------
# Muxing them with ffmpeg
# ------------

def _probe(path):
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
                           check=True, capture_output=True, text=True)
    return json.loads(probe.stdout)["streams"]


def _mux(monkeypatch, video_output, codec="mpeg4", container="mp4"):
    """Run core/_7_sub_into_vid.py on a black clip with a tone; returns the written file."""
    from core import _1_ytdlp, _7_sub_into_vid as merge

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required")
    source = f"output/source.{container}"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=320x240:r=25:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-c:v", codec, "-c:a", "mp3" if container == "avi" else "aac", source], check=True)
    monkeypatch.setattr(_1_ytdlp, "is_audio_only_input", lambda: False)
    monkeypatch.setattr(merge, "find_video_files", lambda: source)
    monkeypatch.setattr(merge, "load_key", {"burn_subtitles": True, "ffmpeg_gpu": False}.__getitem__)
    monkeypatch.setattr(merge, "get_video_output", lambda: video_output)
    monkeypatch.setattr(merge, "check_cancel", lambda: None)
    merge.merge_subtitles_to_video()
    written = [path for path in merge.SUB_VIDEOS.values() if Path(path).exists()]
    assert len(written) == 1
    return written[0]


@pytest.mark.parametrize("video_output, subtitle_codec", [("mp4", "mov_text"), ("mkv", "subrip")])
def test_the_tracks_are_muxed_and_the_video_is_copied(workspace, monkeypatch, video_output, subtitle_codec):
    _settings(monkeypatch)
    written = _mux(monkeypatch, video_output)
    assert written.endswith(f".{video_output}")
    streams = _probe(written)
    video = [s for s in streams if s["codec_type"] == "video"]
    subtitles = [s for s in streams if s["codec_type"] == "subtitle"]
    assert [s["codec_name"] for s in video] == ["mpeg4"]  # not encoded again
    assert [s["codec_name"] for s in streams if s["codec_type"] == "audio"] == ["aac"]
    assert [s["codec_name"] for s in subtitles] == [subtitle_codec] * 3
    name = "title" if video_output == "mkv" else "handler_name"
    assert [s["tags"].get(name) for s in subtitles] == ["Bilingual", "Spanish", "Original"]
    assert [s["disposition"]["default"] for s in subtitles] == [1, 0, 0]


def test_a_stale_video_of_the_other_container_is_removed(workspace, monkeypatch):
    _settings(monkeypatch)
    Path("output/output_sub.mp4").write_bytes(b"stale")
    assert _mux(monkeypatch, "mkv").endswith(".mkv")
    assert not Path("output/output_sub.mp4").exists()


def test_a_video_mp4_can_not_hold_goes_into_mkv(workspace, monkeypatch):
    _settings(monkeypatch, **{"subtitle.sub_video_subtitles": "translation"})
    # MP4 has no tag for Windows Media Video 8
    written = _mux(monkeypatch, "mp4", codec="wmv2", container="avi")
    assert written.endswith(".mkv")
    streams = _probe(written)
    assert [s["codec_name"] for s in streams if s["codec_type"] == "video"] == ["wmv2"]
    assert [s["codec_name"] for s in streams if s["codec_type"] == "subtitle"] == ["subrip"]


def test_the_dubbed_video_gets_soft_tracks(tmp_path, monkeypatch):
    from core import _1_ytdlp, _12_dub_to_vid as merge

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required")
    monkeypatch.chdir(tmp_path)
    Path("output").mkdir()
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "color=c=black:s=320x240:r=25:d=2", "-c:v", "mpeg4", "output/source.mp4"], check=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=2", "output/dub.mp3"], check=True)
    Path("output/dub.srt").write_text(TRANSLATION_SRT, encoding="utf-8")
    _settings(monkeypatch)
    monkeypatch.setattr(_1_ytdlp, "is_audio_only_input", lambda: False)
    monkeypatch.setattr(merge, "find_video_files", lambda: "output/source.mp4")
    monkeypatch.setattr(merge, "_BACKGROUND_AUDIO_FILE", "output/background.wav")
    monkeypatch.setattr(merge, "load_key", {"burn_subtitles": True, "ffmpeg_gpu": False}.__getitem__)
    monkeypatch.setattr(merge, "get_video_output", lambda: "mkv")
    monkeypatch.setattr(merge, "check_cancel", lambda: None)
    merge.merge_video_audio()
    streams = _probe("output/output_dub.mp4")
    assert [s["codec_name"] for s in streams if s["codec_type"] == "video"] == ["mpeg4"]
    subtitles = [s for s in streams if s["codec_type"] == "subtitle"]
    assert [s["codec_name"] for s in subtitles] == ["mov_text"]
    assert subtitles[0]["tags"].get("handler_name") == "Spanish"


@pytest.mark.parametrize("video_output", ["mp4", "mkv"])
def test_a_late_first_cue_keeps_its_time(workspace, monkeypatch, video_output):
    _settings(monkeypatch, **{"subtitle.sub_video_subtitles": "translation"})
    Path("output/trans.srt").write_text("1\n00:00:01,500 --> 00:00:02,000\nLate\n", encoding="utf-8")
    written = _mux(monkeypatch, video_output)

    def times(stream):
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "packet=pts_time",
                                "-of", "json", written], check=True, capture_output=True, text=True)
        return [float(packet["pts_time"]) for packet in json.loads(probe.stdout)["packets"]]

    # Matroska shifts every stream by the AAC priming delay; MP4 fills the gap before the cue with an empty sample
    start = min(times("v:0"))
    assert any(abs(time - start - 1.5) < 0.01 for time in times("s:0"))
