"""Which ffmpeg filter burns the subtitles (core/utils/subtitle_style.py), and the plain one when the typesetter can not be used."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

import core.utils
from core.utils import subtitle_style

SOURCE_SRT = "1\n00:00:00,000 --> 00:00:02,000\nJavaScript was created in just ten days.\n"
# Latin on both rows: set in the fonts of the repository, nothing is downloaded
TRANSLATION_SRT = "1\n00:00:00,000 --> 00:00:02,000\nJavaScript se creó en solo diez días.\n"


def _config(monkeypatch, font_name=""):
    style = {kind: dict(values, font_name=font_name) for kind, values in subtitle_style.DEFAULT_STYLE.items()}
    settings = {"subtitle.style": style}
    monkeypatch.setattr(subtitle_style, "load_key_or", lambda key, default: settings.get(key, default))


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("output").mkdir()
    Path("output/src.srt").write_text(SOURCE_SRT, encoding="utf-8")
    Path("output/trans.srt").write_text(TRANSLATION_SRT, encoding="utf-8")
    return tmp_path


def _candidates():
    return subtitle_style.get_subtitle_filter_candidates("subtitle", "output/src.srt", "output/trans.srt", 1920, 1080)


def _plain():
    return subtitle_style.get_subtitle_filters("subtitle", "output/src.srt", "output/trans.srt", width=1920, height=1080)


def _typesetter():
    pytest.importorskip("uharfbuzz", reason="the subtitle typesetter needs uharfbuzz (pyproject.toml)")
    from core.utils import typeset

    if os.path.splitdrive(os.getcwd())[0].lower() != os.path.splitdrive(typeset.FONTS_DIR)[0].lower():
        pytest.skip("fonts/ is on another drive than the temporary folder")
    return typeset


# ------------
# The filters
# ------------

def test_without_a_font_name_the_typesetter_burns_them_first(workspace, monkeypatch):
    typeset = _typesetter()
    _config(monkeypatch)
    stale = Path("output/ass/subtitle/stale.ass")
    stale.parent.mkdir(parents=True)
    stale.write_text("", encoding="utf-8")

    typeset_filters, plain_filters = _candidates()
    assert plain_filters == _plain()
    assert not stale.exists()  # the scripts of an earlier run are not burnt in
    parts = re.split(r"(?<!\\),", typeset_filters)
    assert parts
    for part in parts:
        match = re.fullmatch(r"ass=(output/ass/subtitle/[\w.-]+\.ass):fontsdir=((?:\\.|[^:\\])+):shaping=\w+", part)
        assert match, part
        assert Path(match[1]).is_file()
        fonts_dir = re.sub(r"\\(.)", r"\1", re.sub(r"\\(.)", r"\1", match[2]))  # graph, then option escaping
        assert Path(fonts_dir).resolve() == Path(typeset.FONTS_DIR).resolve()


def test_a_font_of_the_users_choice_is_burnt_with_the_subtitles_filter(workspace, monkeypatch):
    _config(monkeypatch, font_name="Arial")
    assert _candidates() == [_plain()]
    assert "FontName=Arial" in _plain()
    assert not Path("output/ass").exists()


def test_without_the_typesetting_libraries_the_subtitles_filter_burns_them(workspace, monkeypatch):
    _config(monkeypatch)
    for name in ("typeset", "subtitle_fonts"):
        monkeypatch.delattr(core.utils, name, raising=False)
        monkeypatch.setitem(sys.modules, f"core.utils.{name}", None)  # makes the import raise ImportError
    assert _candidates() == [_plain()]


def test_a_font_that_can_not_be_downloaded_falls_back_to_the_subtitles_filter(workspace, monkeypatch):
    _typesetter()
    from core.utils import subtitle_fonts

    _config(monkeypatch)
    asked = []
    monkeypatch.setattr(subtitle_fonts, "ensure", lambda families: asked.append(families) or False)
    assert _candidates() == [_plain()]
    assert asked == [["VL Roboto Cond Sub", "VL Noto Sans XCond Main"]]


def test_a_typesetter_error_falls_back_to_the_subtitles_filter(workspace, monkeypatch):
    typeset = _typesetter()

    def broken(*args, **kwargs):
        raise RuntimeError("broken")

    _config(monkeypatch)
    monkeypatch.setattr(typeset, "build_scripts", broken)
    assert _candidates() == [_plain()]


def test_a_frame_of_unknown_size_is_burnt_with_the_plain_filter_as_it_is(workspace, monkeypatch):
    _config(monkeypatch)
    filters = subtitle_style.get_subtitle_filter_candidates("subtitle", "output/src.srt", "output/trans.srt", 0, 0)
    assert filters == [subtitle_style.get_subtitle_filters("subtitle", "output/src.srt", "output/trans.srt")]
    assert "subtitles=output/trans.srt:" in filters[0]
    assert not Path("output/ass").exists()


def test_stopping_the_task_while_a_font_downloads_stops_it(workspace, monkeypatch):
    _typesetter()
    from core.task_runner import StopTask
    from core.utils import subtitle_fonts

    def stopped(families):
        raise StopTask()

    _config(monkeypatch)
    monkeypatch.setattr(subtitle_fonts, "ensure", stopped)
    with pytest.raises(StopTask):
        _candidates()


# ------------
# The plain filter
# ------------

LONG_TRANSLATION = "如今它运行在全世界数十亿台设备上，从网页浏览器、服务器，一直到你口袋里的智能手机。"


def test_the_plain_filter_burns_long_chinese_lines_broken(workspace, monkeypatch):
    _config(monkeypatch, font_name="Arial")
    Path("output/trans.srt").write_text("\ufeff" + TRANSLATION_SRT.replace("JavaScript se creó en solo diez días.", LONG_TRANSLATION),
                                        encoding="utf-8")
    [filters] = _candidates()
    assert filters.startswith("subtitles=output/src.srt:")  # the English line is left to the filter
    assert ",subtitles=output/ass/subtitle/plain_translation.srt:" in filters
    lines = Path("output/ass/subtitle/plain_translation.srt").read_text(encoding="utf-8").split("\n")
    assert lines[:2] == ["1", "00:00:00,000 --> 00:00:02,000"]
    assert lines[2:4] == ["如今它运行在全世界数十亿台设备上，", "从网页浏览器、服务器，一直到你口袋里的智能手机。"]


def test_a_portrait_frame_breaks_them_into_more_rows(workspace, monkeypatch):
    _config(monkeypatch, font_name="Arial")
    Path("output/trans.srt").write_text(TRANSLATION_SRT.replace("JavaScript se creó en solo diez días.", LONG_TRANSLATION),
                                        encoding="utf-8")
    subtitle_style.get_subtitle_filter_candidates("subtitle", "output/src.srt", "output/trans.srt", 1080, 1920)
    text = Path("output/ass/subtitle/plain_translation.srt").read_text(encoding="utf-8").split("\n")[2:]
    assert len([line for line in text if line]) >= 4


def test_an_srt_that_can_not_be_read_is_burnt_as_it_is(workspace, monkeypatch):
    _config(monkeypatch, font_name="Arial")
    Path("output/trans.srt").write_bytes(b"\xff\xfe\x00broken")
    assert subtitle_style.get_plain_srt("subtitle", "translation", "output/trans.srt", 1920, 1080) == "output/trans.srt"


# ------------
# Burning them with ffmpeg
# ------------

def _burn(monkeypatch, candidates=None):
    """Run core/_7_sub_into_vid.py on a black clip; returns the -vf of every ffmpeg run."""
    from core import _1_ytdlp, _7_sub_into_vid as merge

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", "color=c=black:s=320x240:r=25:d=2", "-c:v", "mpeg4", "output/source.mp4"], check=True)
    monkeypatch.setattr(_1_ytdlp, "is_audio_only_input", lambda: False)
    monkeypatch.setattr(merge, "find_video_files", lambda: "output/source.mp4")
    monkeypatch.setattr(merge, "load_key", {"burn_subtitles": True, "ffmpeg_gpu": False}.__getitem__)
    monkeypatch.setattr(merge, "get_video_output", lambda: "burn")
    monkeypatch.setattr(merge, "check_cancel", lambda: None)
    if candidates is not None:
        monkeypatch.setattr(merge, "get_subtitle_filter_candidates", lambda *args: candidates)
    filters, popen = [], subprocess.Popen

    def recording_popen(command, *args, **kwargs):
        if "-vf" in command:  # subprocess.run starts its processes through Popen too
            filters.append(command[command.index("-vf") + 1].decode("utf-8"))
        return popen(command, *args, **kwargs)

    monkeypatch.setattr(merge.subprocess, "Popen", recording_popen)
    merge.merge_subtitles_to_video()
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", merge.OUTPUT_VIDEO],
                           check=True, capture_output=True, text=True)
    assert [stream["codec_type"] for stream in json.loads(probe.stdout)["streams"]] == ["video"]
    return filters


def test_an_ffmpeg_that_can_not_burn_the_typeset_subtitles_burns_the_plain_ones(workspace, monkeypatch):
    plain = "null"  # stands in for the subtitles filter, which needs libass as well
    # As an ffmpeg that can not run the `ass` filter answers
    filters = _burn(monkeypatch, ["vl_no_such_filter=output/x.ass", plain])
    assert [f.split(",")[-1] for f in filters] == ["vl_no_such_filter=output/x.ass", plain]


def test_a_failure_of_every_filter_is_reported(workspace, monkeypatch):
    with pytest.raises(subprocess.CalledProcessError):
        _burn(monkeypatch, ["vl_no_such_filter=a", "vl_no_such_filter=b"])


def test_the_typeset_subtitles_are_burnt_with_real_ffmpeg(workspace, monkeypatch):
    _typesetter()
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is required")
    listed = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    if not re.search(r"^\s*\S+\s+ass\s", listed, re.MULTILINE):
        pytest.skip("needs an ffmpeg with libass (uv run start.py installs one)")
    _config(monkeypatch)
    filters = _burn(monkeypatch)
    assert len(filters) == 1 and ",ass=output/ass/subtitle/" in filters[0]


# ------------------------------------------------------------------
# The style of the burned-in subtitles is configurable (#460)
# ------------------------------------------------------------------

def _style(monkeypatch, configured):
    import core.utils.subtitle_style as module
    monkeypatch.setattr(module, "load_key_or", lambda key, default: configured if key == "subtitle.style" else default)
    monkeypatch.setattr(module, "default_font", lambda: "Arial")
    return module


@pytest.mark.parametrize("configured", [None, {}, {"source": None}, "bold"])
def test_default_subtitle_style(monkeypatch, configured):
    module = _style(monkeypatch, configured)

    assert module.get_force_style("source") == (
        "FontSize=15,FontName=Arial,PrimaryColour=&HFFFFFF,OutlineColour=&H000000,Outline=1,BorderStyle=1")
    assert module.get_force_style("translation") == (
        "FontSize=17,FontName=Arial,PrimaryColour=&H00FFFF,OutlineColour=&H000000,Outline=1,"
        "BackColour=&H33000000,Alignment=2,MarginV=27,BorderStyle=4")


def test_configured_subtitle_style(monkeypatch):
    module = _style(monkeypatch, {"translation": {
        "font_name": "Noto Sans CJK SC", "font_size": 22, "font_color": "#ff8000",
        "outline_width": 2.5, "back_color": "&h80000000", "margin_v": 40}})

    assert module.get_force_style("translation") == (
        "FontSize=22,FontName=Noto Sans CJK SC,PrimaryColour=&H0080FF,OutlineColour=&H000000,Outline=2.5,"
        "BackColour=&H80000000,Alignment=2,MarginV=40,BorderStyle=4")
    assert module.get_force_style("source").startswith("FontSize=15,FontName=Arial,")


@pytest.mark.parametrize("key,value", [
    ("font_name", "Arial',drawtext=text=x"), ("font_name", "a:b"), ("font_name", 3),
    ("font_size", "big"), ("font_size", -1), ("font_size", True),
    ("font_color", "red"), ("font_color", "&HFFF"), ("font_color", "#ff80001"),
    ("margin_v", None),
])
def test_unusable_style_value_falls_back_to_the_default(monkeypatch, key, value):
    module = _style(monkeypatch, {"translation": {key: value}})

    assert module.get_subtitle_style("translation") == module.DEFAULT_STYLE["translation"]


@pytest.mark.parametrize("value,ass,hex_color", [
    ("&H00FFFF", "&H00FFFF", "#ffff00"),
    ("&h3300ff80", "&H3300FF80", "#80ff00"),
    ("#FF8000", "&H0080FF", "#ff8000"),
])
def test_subtitle_colors(value, ass, hex_color):
    from core.utils.subtitle_style import to_ass_color, to_hex_color
    assert to_ass_color(value) == ass
    assert to_hex_color(ass) == hex_color


def test_style_is_read_from_a_config_without_the_key(monkeypatch, tmp_path):
    import core.utils.config_utils as config_utils
    import core.utils.subtitle_style as module
    (tmp_path / "config.yaml").write_text("subtitle:\n  max_length: 75\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(tmp_path / "config.yaml"))

    assert module.get_subtitle_style("source") == module.DEFAULT_STYLE["source"]
    assert config_utils.update_key("subtitle.style", {"source": {"font_size": 20}}, add_missing=True)
    assert module.get_subtitle_style("source")["font_size"] == 20
    assert module.get_subtitle_style("translation") == module.DEFAULT_STYLE["translation"]


def test_saving_the_style_keeps_the_comments(monkeypatch, tmp_path):
    import core.utils.config_utils as config_utils
    import core.utils.subtitle_style as module
    config = tmp_path / "config.yaml"
    config.write_text(
        "subtitle:\n  style:\n    source:\n      font_size: 15\n    translation:\n      # below the video\n"
        "      margin_v: 27\n\n# *Summary length\nsummary_length: 8000\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(config))

    style = {kind: module.get_subtitle_style(kind) for kind in ("source", "translation")}
    style["source"]["font_size"] = 20
    style["translation"]["font_name"] = "Helvetica"
    module.save_subtitle_style(style)

    text = config.read_text(encoding="utf-8")
    assert "# *Summary length" in text and "# below the video" in text
    assert module.get_subtitle_style("source")["font_size"] == 20
    assert module.get_subtitle_style("translation") == {**module.DEFAULT_STYLE["translation"], "font_name": "Helvetica"}
    assert "outline_width" not in text  # only the changed values are written


@pytest.mark.parametrize("content", ["subtitle:\n  max_length: 75\n", "subtitle:\n  style:\n    source: big\n"])
def test_saving_the_style_without_a_usable_one(monkeypatch, tmp_path, content):
    import core.utils.config_utils as config_utils
    import core.utils.subtitle_style as module
    (tmp_path / "config.yaml").write_text(content, encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(tmp_path / "config.yaml"))

    style = {kind: module.get_subtitle_style(kind) for kind in ("source", "translation")}
    style["source"]["font_size"] = 20
    module.save_subtitle_style(style)

    assert module.get_subtitle_style("source") == {**module.DEFAULT_STYLE["source"], "font_size": 20}
    assert module.get_subtitle_style("translation") == module.DEFAULT_STYLE["translation"]


# ------------------------------------------------------------------
# Which subtitles are burned into the two videos (#338, #348, #464)
# ------------------------------------------------------------------

def _filter_config(monkeypatch, tmp_path, configured, files=("src.srt", "trans.srt")):
    import core.utils.subtitle_style as module
    monkeypatch.chdir(tmp_path)
    for name in files:
        open(name, "w").close()
    monkeypatch.setattr(module, "load_key_or", lambda key, default: configured.get(key, default))
    monkeypatch.setattr(module, "get_force_style", lambda kind: kind.upper())
    return module


@pytest.mark.parametrize("video,configured,expected", [
    ("subtitle", {}, "subtitles=src.srt:force_style='SOURCE',subtitles=trans.srt:force_style='TRANSLATION'"),
    ("dubbed", {}, "subtitles=trans.srt:force_style='TRANSLATION'"),
    ("subtitle", {"subtitle.sub_video_subtitles": "translation"}, "subtitles=trans.srt:force_style='TRANSLATION'"),
    ("subtitle", {"subtitle.sub_video_subtitles": "source"}, "subtitles=src.srt:force_style='SOURCE'"),
    ("dubbed", {"subtitle.dub_video_subtitles": "bilingual"},
     "subtitles=src.srt:force_style='SOURCE',subtitles=trans.srt:force_style='TRANSLATION'"),
    ("dubbed", {"subtitle.sub_video_subtitles": "source"}, "subtitles=trans.srt:force_style='TRANSLATION'"),
    ("subtitle", {"subtitle.sub_video_subtitles": "both"},
     "subtitles=src.srt:force_style='SOURCE',subtitles=trans.srt:force_style='TRANSLATION'"),
    ("dubbed", {"subtitle.dub_video_subtitles": None}, "subtitles=trans.srt:force_style='TRANSLATION'"),
])
def test_subtitle_filters(monkeypatch, tmp_path, video, configured, expected):
    module = _filter_config(monkeypatch, tmp_path, configured)

    assert module.get_subtitle_filters(video, "src.srt", "trans.srt") == expected


@pytest.mark.parametrize("mode", ["bilingual", "source"])
def test_dub_without_source_subtitles_burns_the_translation(monkeypatch, tmp_path, mode):
    module = _filter_config(monkeypatch, tmp_path, {"subtitle.dub_video_subtitles": mode}, files=("trans.srt",))

    assert module.get_subtitle_filters("dubbed", "src.srt", "trans.srt") == "subtitles=trans.srt:force_style='TRANSLATION'"


def test_default_subtitle_filter_is_the_one_from_before(monkeypatch, tmp_path):
    module = _style(monkeypatch, None)
    monkeypatch.chdir(tmp_path)
    os.makedirs("output")
    for name in ("src.srt", "trans.srt", "dub.srt"):
        open(f"output/{name}", "w").close()

    assert module.get_subtitle_filters("subtitle", "output/src.srt", "output/trans.srt") == (
        f"subtitles=output/src.srt:force_style='{module.get_force_style('source')}',"
        f"subtitles=output/trans.srt:force_style='{module.get_force_style('translation')}'")
    assert module.get_subtitle_filters("dubbed", "output/dub_src.srt", "output/dub.srt") == (
        f"subtitles=output/dub.srt:force_style='{module.get_force_style('translation')}'")


def _dub_subtitle_tasks(tmp_path, monkeypatch, **columns):
    import core._11_merge_audio as module
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/audio")
    pd.DataFrame({
        "number": [1, 2],
        "lines": [str(["你好。", "最近好吗？"]), str(["再见。"])],
        "new_sub_times": [str([[0.0, 1.5], [1.5, 3.25]]), str([[3661.5, 3663.0]])],
        **columns,
    }).to_excel("output/audio/tts_tasks.xlsx", index=False)
    return module


def test_dub_subtitles_in_both_languages(monkeypatch, tmp_path):
    module = _dub_subtitle_tasks(tmp_path, monkeypatch, src_lines=[str(["Hello.", "How are you?"]), str(["Bye."])])

    module.create_srt_subtitle()

    with open("output/dub.srt", encoding="utf-8") as f:
        assert f.read() == (
            "1\n00:00:00,000 --> 00:00:01,500\n你好。\n\n"
            "2\n00:00:01,500 --> 00:00:03,250\n最近好吗？\n\n"
            "3\n01:01:01,500 --> 01:01:03,000\n再见。\n\n")
    with open("output/dub_src.srt", encoding="utf-8") as f:
        assert f.read() == (
            "1\n00:00:00,000 --> 00:00:01,500\nHello.\n\n"
            "2\n00:00:01,500 --> 00:00:03,250\nHow are you?\n\n"
            "3\n01:01:01,500 --> 01:01:03,000\nBye.\n\n")


@pytest.mark.parametrize("columns", [
    {},
    {"src_lines": [str(["Hello."]), str(["Bye."])]},
    {"src_lines": [None, None]},
])
def test_no_source_subtitles_of_the_dub_when_they_do_not_match(monkeypatch, tmp_path, columns):
    module = _dub_subtitle_tasks(tmp_path, monkeypatch, **columns)
    open("output/dub_src.srt", "w").close()

    module.create_srt_subtitle()

    assert sorted(os.listdir("output")) == ["audio", "dub.srt"]
