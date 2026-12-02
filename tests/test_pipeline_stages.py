"""Pipeline stages: the review checkpoints and subtitles of the user in place of the recognition; offline."""
import os

import pandas as pd
import pytest


def _words():
    return pd.DataFrame({
        "text": ["Hello", "world.", "How", "are", "you?"],
        "start": [0.0, 0.5, 2.0, 2.4, 2.8],
        "end": [0.4, 1.0, 2.3, 2.7, 3.2],
    })


# ------------------------------------------------------------------
# Checkpoint before the translation and transcription only (#175, #255, #483)
# ------------------------------------------------------------------

def _wait_for(condition, timeout=3):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def _checkpoint(monkeypatch, tmp_path, enabled=True, terminology='{"theme": "t", "terms": []}'):
    from core import pipeline
    from core.task_runner import TaskRunner
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    with open("output/log/terminology.json", "w", encoding="utf-8") as f:
        f.write(terminology)
    monkeypatch.setattr(pipeline, "load_key", lambda key: {"pause_before_translate": enabled}[key])
    calls = []
    runner = TaskRunner()
    runner.start([("Summarization and multi-step translation", pipeline.review_terminology),
                  ("after", lambda: calls.append("translated"))])
    return pipeline, runner, calls


def _finish_runner(runner):
    runner._thread.join(3)
    assert not runner._thread.is_alive()


def test_task_waits_at_the_checkpoint_until_it_is_resumed(monkeypatch, tmp_path):
    pipeline, runner, calls = _checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
        assert runner.pause_message == pipeline.REVIEW_TERMINOLOGY
        assert calls == []
        runner.resume()
        assert runner.pause_message == ""
    finally:
        runner.resume()
        _finish_runner(runner)
    assert runner.state == "completed" and calls == ["translated"]


def test_checkpoint_waits_again_when_the_edit_cannot_be_read(monkeypatch, tmp_path):
    pipeline, runner, calls = _checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
        with open("output/log/terminology.json", "w", encoding="utf-8") as f:
            f.write('{"terms": [{"src": "a", "tgt": "b", "note": "c"},]}')
        runner.resume()
        assert _wait_for(lambda: runner.pause_message == pipeline.INVALID_TERMINOLOGY)
        assert runner.state == "paused" and calls == []
        with open("output/log/terminology.json", "w", encoding="utf-8") as f:
            f.write('{"terms": [{"src": "a", "tgt": "b", "note": "c"}]}')
        runner.resume()
    finally:
        runner.resume()
        _finish_runner(runner)
    assert runner.state == "completed" and calls == ["translated"]


def test_checkpoint_can_be_stopped(monkeypatch, tmp_path):
    _, runner, calls = _checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
    finally:
        runner.stop()
        _finish_runner(runner)
    assert runner.state == "stopped" and runner.pause_message == "" and calls == []


def test_no_checkpoint_when_it_is_switched_off(monkeypatch, tmp_path):
    _, runner, calls = _checkpoint(monkeypatch, tmp_path, enabled=False)
    _finish_runner(runner)
    assert runner.state == "completed" and calls == ["translated"]


def test_no_checkpoint_when_the_translation_exists(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    open("output/log/translation_results.xlsx", "w").close()
    from core.utils.models import _4_2_TRANSLATION
    assert _4_2_TRANSLATION == "output/log/translation_results.xlsx"
    from core import pipeline
    from core.task_runner import TaskRunner
    monkeypatch.setattr(pipeline, "load_key", lambda key: True)
    runner = TaskRunner()
    runner.start([("one", pipeline.review_terminology)])
    _finish_runner(runner)
    assert runner.state == "completed"


def test_checkpoint_does_nothing_outside_a_task(monkeypatch, tmp_path):
    from core import pipeline
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pipeline, "load_key", lambda key: True)
    pipeline.review_terminology()


@pytest.mark.parametrize("content,valid", [
    ('{"theme": "t", "terms": [{"src": "a", "tgt": "b", "note": "c"}]}', True),
    ('{"terms": []}', True),
    ('{"terms": [{"src": "a", "tgt": "b"}]}', False),
    ('{"terms": {"src": "a"}}', False),
    ('[]', False),
    ('not json', False),
])
def test_terminology_error(monkeypatch, tmp_path, content, valid):
    from core import pipeline
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    with open("output/log/terminology.json", "w", encoding="utf-8") as f:
        f.write(content)
    assert (pipeline.terminology_error() is None) == valid


def test_edited_terminology_is_kept_on_a_retry(monkeypatch, tmp_path):
    import core._4_1_summarize as module
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    with open("output/log/terminology.json", "w", encoding="utf-8") as f:
        f.write('{"terms": [{"src": "edited", "tgt": "b", "note": "c"}]}')
    monkeypatch.setattr(module, "ask_gpt", lambda *args, **kwargs: pytest.fail("summarized again"))

    module.get_summary()

    with open("output/log/terminology.json", encoding="utf-8") as f:
        assert "edited" in f.read()


def test_transcribe_stage_stops_before_the_translation(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core import pipeline
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(pipeline, "import_module", lambda name: SimpleNamespace(**{
        function: lambda call=f"{name}.{function}": calls.append(call)
        for function in ("import_subtitles", "transcribe", "split_by_spacy", "split_sentences_by_meaning",
                         "gen_source_subtitles")}))

    steps = pipeline.get_steps("transcribe")
    for _, step in steps:
        step()

    assert [label for label, _ in steps] == [
        "Word-level transcription and alignment", "Sentence segmentation using NLP and LLM", "Generate subtitle files"]
    assert calls == ["core._2_import_subtitles.import_subtitles", "core._2_asr.transcribe",
                     "core._3_1_split_nlp.split_by_spacy",
                     "core._3_2_split_meaning.split_sentences_by_meaning", "core._6_gen_sub.gen_source_subtitles"]
    assert not os.path.exists("output/.subtitle_done")


def test_source_subtitles_without_a_translation(monkeypatch, tmp_path):
    import core._5_split_sub as split_sub
    import core._6_gen_sub as module
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    _words().to_excel("output/log/cleaned_chunks.xlsx", index=False)
    with open("output/log/split_by_meaning.txt", "w", encoding="utf-8") as f:
        f.write("Hello world.\nHow are you?\n")
    settings = {"subtitle": {"max_length": 8, "target_multiplier": 1.2}, "max_workers": 2}
    monkeypatch.setattr(split_sub, "load_key", lambda key: settings[key])
    split = {"Hello world.": "Hello\nworld.", "How are you?": "How are\nyou?"}
    monkeypatch.setattr(split_sub, "split_sentence", lambda sentence, num_parts: split.get(sentence, sentence))

    module.gen_source_subtitles()

    assert [name for name in os.listdir("output") if name != "log"] == ["src.srt"]
    with open("output/src.srt", encoding="utf-8") as f:
        assert f.read() == (
            "1\n00:00:00,000 --> 00:00:00,500\nHello\n\n\n"
            "2\n00:00:00,500 --> 00:00:01,000\nworld.\n\n\n"
            "3\n00:00:02,000 --> 00:00:02,800\nHow are\n\n\n"
            "4\n00:00:02,800 --> 00:00:03,200\nyou?"
        )


# ------------------------------------------------------------------
# Checkpoint after the translation (#355, #483, #571)
# ------------------------------------------------------------------

def _translation_results(translation, source=("Hello world.", "...", "How are you?")):
    pd.DataFrame({"Source": list(source), "Translation": list(translation),
                  "timestamp": ["00:00:00,000 --> 00:00:01,000"] * len(source), "duration": [1.0] * len(source),
                  }).to_excel("output/log/translation_results.xlsx", index=False)


def _translation_checkpoint(monkeypatch, tmp_path, enabled=True):
    from core import pipeline
    from core.task_runner import TaskRunner
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    _translation_results(["你好，世界。", None, "你好吗？"])
    monkeypatch.setattr(pipeline, "load_key_or", lambda key, default: {"pause_after_translate": enabled}[key])
    calls = []
    runner = TaskRunner()
    runner.start([("Summarization and multi-step translation", pipeline.review_translation),
                  ("after", lambda: calls.append("subtitles"))])
    return pipeline, runner, calls


def test_task_waits_after_the_translation_and_uses_the_edit(monkeypatch, tmp_path):
    pipeline, runner, calls = _translation_checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
        assert runner.pause_message == pipeline.REVIEW_TRANSLATION
        assert calls == []
        _translation_results(["大家好。", None, "你好吗？"])
        runner.resume()
    finally:
        runner.resume()
        _finish_runner(runner)
    assert runner.state == "completed" and calls == ["subtitles"]
    assert pipeline.read_translation() == [["Hello world.", "...", "How are you?"], ["大家好。", "", "你好吗？"]]


@pytest.mark.parametrize("edit", [
    lambda: _translation_results(["你好，世界。", None], source=["Hello world.", "..."]),
    lambda: _translation_results(["你好，世界。", None, "你好吗？"], source=["Hello, world.", "...", "How are you?"]),
    lambda: _translation_results(["你好，世界。", None, " "]),
    lambda: pd.DataFrame({"Source": ["Hello world.", "...", "How are you?"]}).to_excel(
        "output/log/translation_results.xlsx", index=False),
    lambda: open("output/log/translation_results.xlsx", "w").close(),
    lambda: os.remove("output/log/translation_results.xlsx"),
])
def test_checkpoint_waits_again_when_the_translation_cannot_be_used(monkeypatch, tmp_path, edit):
    pipeline, runner, calls = _translation_checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
        edit()
        runner.resume()
        assert _wait_for(lambda: runner.pause_message == pipeline.INVALID_TRANSLATION)
        assert runner.state == "paused" and calls == []
        _translation_results(["你好，世界。", "……", "你好吗？"])
        runner.resume()
    finally:
        runner.resume()
        _finish_runner(runner)
    assert runner.state == "completed" and calls == ["subtitles"]


def test_checkpoint_after_the_translation_can_be_stopped(monkeypatch, tmp_path):
    _, runner, calls = _translation_checkpoint(monkeypatch, tmp_path)
    try:
        assert _wait_for(lambda: runner.state == "paused")
    finally:
        runner.stop()
        _finish_runner(runner)
    assert runner.state == "stopped" and calls == []


def test_no_checkpoint_after_the_translation_when_it_is_switched_off(monkeypatch, tmp_path):
    _, runner, calls = _translation_checkpoint(monkeypatch, tmp_path, enabled=False)
    _finish_runner(runner)
    assert runner.state == "completed" and calls == ["subtitles"]


def test_no_checkpoint_when_the_subtitles_are_cut_already(monkeypatch, tmp_path):
    from core import pipeline
    from core.task_runner import TaskRunner
    from core.utils.models import _5_SPLIT_SUB
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    open(_5_SPLIT_SUB, "w").close()
    monkeypatch.setattr(pipeline, "load_key_or", lambda key, default: True)
    runner = TaskRunner()
    runner.start([("one", pipeline.review_translation)])
    _finish_runner(runner)
    assert runner.state == "completed"


def test_checkpoint_after_the_translation_is_off_without_the_key(monkeypatch, tmp_path):
    from core import pipeline
    from core.task_runner import TaskRunner
    monkeypatch.chdir(tmp_path)
    with open("config.yaml", "w", encoding="utf-8") as f:
        f.write("pause_before_translate: true\n")
    runner = TaskRunner()
    runner.start([("one", pipeline.review_translation)])
    _finish_runner(runner)
    assert runner.state == "completed"
    pipeline.review_translation()


def test_translation_is_reviewed_before_the_subtitles_are_cut():
    from core import pipeline
    calls = [call for _, calls in pipeline.SUBTITLE_STEPS for call in calls]
    assert calls[calls.index("_4_2_translate.translate_all") + 1:][:2] == [
        "pipeline.review_translation", "_5_split_sub.split_for_sub_main"]


# ------------------------------------------------------------------
# Subtitles of the user instead of the recognition (#255, #457, #476)
# ------------------------------------------------------------------

SRT = """1
00:00:01,000 --> 00:00:03,000
<i>Hello</i> world.

2
00:00:03,500 --> 00:00:05,000
{\\an8}- How are you?
- Fine, <font color="#ffff00">thanks</font>.

3
00:00:05,000 --> 00:00:06,000
♪♪

4
00:01:00.250 --> 01:00:02.5
2024

5
00:00:07,000 --> 00:00:08,000
Pneumonoultramicroscopicsilicovolcanoconiosis 你好，世界
"""
CUES = [
    (1.0, 3.0, "Hello world."),
    (3.5, 5.0, "- How are you? - Fine, thanks."),
    (7.0, 8.0, "Pneumonoultramicroscopicsilicovolcanoconiosis 你好，世界"),
    (60.25, 3602.5, "2024"),
]


@pytest.mark.parametrize("content", [
    SRT.encode("utf-8"),
    SRT.replace("\n", "\r\n").encode("utf-8-sig"),
    SRT.encode("utf-16"),
    SRT.replace("\n\n", "\n").encode("utf-8"),
])
def test_subtitles_of_an_srt_file(content):
    from core._2_import_subtitles import read_cues
    assert read_cues(content) == CUES


@pytest.mark.parametrize("content", [
    b"", b"Hello world.", "1\n00:00:01,000 --> 00:00:02,000\n♪\n".encode("utf-8"),
    "1\n00:00:01,000 --> 00:00:02,000\n你好\n".encode("gbk"),
    "1\n00:00:02,000 --> 00:00:02,000\nHello\n".encode("utf-8"),
])
def test_file_without_subtitles_is_refused(content):
    from core._2_import_subtitles import read_cues
    with pytest.raises(ValueError):
        read_cues(content)


def _input_subtitles(monkeypatch, tmp_path, video=False, language="en"):
    import core._2_import_subtitles as module
    from core._1_ytdlp import write_input_manifest
    monkeypatch.chdir(tmp_path)
    with open("config.yaml", "w", encoding="utf-8") as f:
        f.write(f"allowed_video_formats: [mp4]\nallowed_audio_formats: [mp3]\ndemucs: false\n"
                f"whisper:\n  language: {language}\n")
    os.makedirs("output")
    if video:
        open("output/talk.mp4", "w").close()
        write_input_manifest("output/talk.mp4", "video")
    return module


def test_subtitles_are_the_input_without_a_media_file(monkeypatch, tmp_path):
    from core import _1_ytdlp
    module = _input_subtitles(monkeypatch, tmp_path)

    subtitle_file = module.add_input_subtitles("my: talk.srt", SRT.encode("utf-8"))

    assert subtitle_file == os.path.join("output", "input", "my talk.srt")
    # The input manifest keeps forward slashes, on Windows too
    assert _1_ytdlp.find_media_file() == ("output/input/my talk.srt", "subtitle")
    assert _1_ytdlp.find_subtitle_file() == "output/input/my talk.srt"
    assert _1_ytdlp.is_audio_only_input()


def test_subtitles_go_with_the_video(monkeypatch, tmp_path):
    from core import _1_ytdlp
    module = _input_subtitles(monkeypatch, tmp_path, video=True)
    assert _1_ytdlp.find_subtitle_file() is None

    subtitle_file = module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))

    assert _1_ytdlp.find_media_file() == ("output/talk.mp4", "video")
    assert _1_ytdlp.find_subtitle_file() == subtitle_file.replace(os.sep, "/")
    assert not _1_ytdlp.is_audio_only_input()


def test_file_without_subtitles_is_not_added(monkeypatch, tmp_path):
    module = _input_subtitles(monkeypatch, tmp_path)
    with pytest.raises(ValueError):
        module.add_input_subtitles("talk.srt", b"Hello world.")
    assert os.listdir("output") == []


def test_subtitles_take_the_place_of_the_recognition(monkeypatch, tmp_path):
    from core._6_gen_sub import get_sentence_timestamps
    module = _input_subtitles(monkeypatch, tmp_path)
    module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))

    module.import_subtitles()

    sentences = [text for _, _, text in CUES]
    for name in ("split_by_nlp.txt", "split_by_meaning.txt"):
        with open(f"output/log/{name}", encoding="utf-8") as f:
            assert f.read().split("\n") == sentences
    words = pd.read_excel("output/log/cleaned_chunks.xlsx")
    assert list(words.columns) == ["text", "start", "end", "speaker_id"]
    assert list(words["text"][:2]) == ['"Hello"', '"world."'] and len(words) == 12
    assert list(words["start"][:3]) == [1.0, 2.0, 3.5] and list(words["end"][:3]) == [2.0, 3.0, 3.5]
    # The lines get the times of their subtitles back
    words["text"] = words["text"].str.strip('"')
    stamps = get_sentence_timestamps(words, pd.DataFrame({"Source": sentences}))
    assert stamps == [(start, end) for start, end, _ in CUES]


def test_subtitles_with_a_video_prepare_the_audio_of_the_dubbing(monkeypatch, tmp_path):
    import core._2_asr as asr
    module = _input_subtitles(monkeypatch, tmp_path, video=True)
    module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))
    calls = []
    monkeypatch.setattr(asr, "prepare_audio", lambda *args: calls.append(args))

    module.import_subtitles()

    assert calls == [("output/talk.mp4", "video", False)]
    assert os.path.exists("output/log/cleaned_chunks.xlsx")


def test_subtitles_without_a_video_need_no_audio(monkeypatch, tmp_path):
    import core._2_asr as asr
    module = _input_subtitles(monkeypatch, tmp_path)
    module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))
    monkeypatch.setattr(asr, "prepare_audio", lambda *args: pytest.fail("there is no audio"))

    module.import_subtitles()

    assert os.path.exists("output/log/cleaned_chunks.xlsx")


def test_subtitles_need_their_language(monkeypatch, tmp_path):
    module = _input_subtitles(monkeypatch, tmp_path, language="auto")
    module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))
    with pytest.raises(ValueError, match="language"):
        module.import_subtitles()
    assert not os.path.exists("output/log")


def test_recognition_is_kept_without_subtitles_of_the_user(monkeypatch, tmp_path):
    module = _input_subtitles(monkeypatch, tmp_path, video=True)
    module.import_subtitles()
    assert not os.path.exists("output/log")

    # A retry keeps the words that are there
    module.add_input_subtitles("talk.srt", SRT.encode("utf-8"))
    os.makedirs("output/log")
    _words().to_excel("output/log/cleaned_chunks.xlsx", index=False)
    module.import_subtitles()
    assert len(pd.read_excel("output/log/cleaned_chunks.xlsx")) == 5
    assert os.listdir("output/log") == ["cleaned_chunks.xlsx"]


def test_subtitles_of_the_user_are_not_cut(monkeypatch, tmp_path):
    import core._5_split_sub as module
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    _translation_results(["大家好。" * 30, "……", "你好吗？"])
    monkeypatch.setattr(module, "find_subtitle_file", lambda: "output/input/talk.srt")
    monkeypatch.setattr(module, "split_align_subs", lambda *args: pytest.fail("the lines are kept"))

    module.split_for_sub_main()

    for name in ("translation_results_for_subtitles.xlsx", "translation_results_remerged.xlsx"):
        df = pd.read_excel(f"output/log/{name}")
        assert list(df["Source"]) == ["Hello world.", "...", "How are you?"]
        assert list(df["Translation"]) == ["大家好。" * 30, "……", "你好吗？"]


def test_source_subtitles_of_the_user_are_not_cut(monkeypatch, tmp_path):
    import core._1_ytdlp as ytdlp
    import core._5_split_sub as split_sub
    import core._6_gen_sub as module
    monkeypatch.chdir(tmp_path)
    os.makedirs("output/log")
    _words().to_excel("output/log/cleaned_chunks.xlsx", index=False)
    with open("output/log/split_by_meaning.txt", "w", encoding="utf-8") as f:
        f.write("Hello world.\nHow are you?")
    monkeypatch.setattr(ytdlp, "find_subtitle_file", lambda: "output/input/talk.srt")
    monkeypatch.setattr(split_sub, "split_source_lines", lambda lines: pytest.fail("the lines are kept"))

    module.gen_source_subtitles()

    with open("output/src.srt", encoding="utf-8") as f:
        assert f.read() == ("1\n00:00:00,000 --> 00:00:01,000\nHello world.\n\n\n"
                            "2\n00:00:02,000 --> 00:00:03,200\nHow are you?")


def test_subtitles_are_imported_before_the_recognition():
    from core import pipeline
    assert pipeline.SUBTITLE_STEPS[0][1] == ("_2_import_subtitles.import_subtitles", "_2_asr.transcribe")
    assert pipeline.TRANSCRIBE_STEPS[0] == pipeline.SUBTITLE_STEPS[0]
