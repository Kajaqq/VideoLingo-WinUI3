"""Downstream language handling: joiners, code-switched joining and spaCy fallbacks (offline)."""
import re
import shutil
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from core.asr_backend.qwen_asr_local import ISO_TO_QWEN
from core.spacy_utils import load_nlp_model as nlp_loader
from core import prompts
from core.utils import config_utils
from core.utils.config_utils import get_joiner, join_words

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------
# get_joiner: every language auto detection can return has a joiner
# ------------------------------------------------------------------

@pytest.mark.parametrize("language", sorted(ISO_TO_QWEN))
def test_every_qwen_language_has_a_joiner(language):
    assert get_joiner(language) in ("", " ")


@pytest.mark.parametrize("language,joiner", [
    ("en", " "), ("zh", ""), ("ja", ""),                    # config.yaml lists
    ("ko", " "), ("vi", " "), ("pt", " "), ("ar", " "),     # built-in: spaced scripts
    ("th", ""), ("yue", ""), ("lo", ""), ("ZH", ""),        # built-in: unspaced scripts
])
def test_joiner_values(language, joiner):
    assert get_joiner(language) == joiner


def test_config_lists_override_built_in_rule():
    lists = {"language_split_with_space": ["th"], "language_split_without_space": ["ko"]}
    with patch.object(config_utils, "load_key_or", lambda key, default: lists.get(key, default)):
        assert get_joiner("th") == " " and get_joiner("ko") == ""


@pytest.mark.parametrize("language", [None, "", "auto"])
def test_unknown_language_still_raises(language):
    with pytest.raises(ValueError, match="Unsupported language code"):
        get_joiner(language)


# ------------------------------------------------------------------
# join_words: code-switched words keep their spaces in unspaced languages
# ------------------------------------------------------------------

@pytest.mark.parametrize("words,expected", [
    (["Hello", "Fiona"], "Hello Fiona"),                       # Mini: HelloFiona
    (["call", "me", "Lisa"], "call me Lisa"),                  # Mini: callmeLisa
    (["See", "you", "See", "you"], "See you See you"),
    (["Microsoft", "Global"], "Microsoft Global"),
    (["Hello，", "Fiona", "呀"], "Hello，Fiona呀"),            # full-width punctuation: no space
    (["Hello,", "Fiona"], "Hello, Fiona"),                     # ASCII punctuation before a word
    (["有", "个", "meeting", "啊"], "有个meeting啊"),          # CJK next to Latin: unspaced as before
    (["你", "好，", "世", "界。"], "你好，世界。"),              # CJK next to CJK
    (["iPhone", "15"], "iPhone 15"), (["2025", "年"], "2025年"), (["第", "3", "章"], "第3章"),
    (["don", "'t"], "don't"), (["3.", "5"], "3.5"),
    (["今日", "は", "Zoom", "で", "ミーティング"], "今日はZoomでミーティング"),
    (["コーヒー", "々"], "コーヒー々"),
    (["สวัสดี", "ครับ"], "สวัสดีครับ"),
    (["", "Hello", "", "world"], "Hello world"),
])
def test_join_words_without_space(words, expected):
    assert join_words(words, "") == expected


def test_join_words_with_space_is_plain_join():
    assert join_words(["Hello,", "world", "你好"], " ") == "Hello, world 你好"
    assert join_words([1, 2], " ") == "1 2"


# ------------------------------------------------------------------
# spaCy pipeline selection
# ------------------------------------------------------------------

def test_spacy_model_selection():
    assert nlp_loader.get_spacy_model("en") == "en_core_web_md"
    assert nlp_loader.get_spacy_model("ko") == "ko_core_news_md"
    assert nlp_loader.get_spacy_model("yue") == "zh_core_web_md"
    for language in ("ar", "th", "vi", "id", "tr", "hi", "fa"):
        assert nlp_loader.get_spacy_model(language) is None
    # Every Qwen language gets either a pipeline or the punctuation fallback, never the English model by accident.
    for language in ISO_TO_QWEN:
        model = nlp_loader.get_spacy_model(language)
        assert model is None or model.startswith(language if language != "yue" else "zh")


def _source(language):
    return patch.object(nlp_loader, "get_source_language", return_value=language)


def test_language_without_pipeline_uses_punctuation_splitting():
    with _source("ar"), patch.object(nlp_loader.spacy, "load", side_effect=AssertionError("no model")):
        nlp = nlp_loader.init_nlp()
    doc = nlp("مرحبا بكم. كيف حالكم؟ نحن بخير!")
    assert doc.has_annotation("SENT_START") and len(list(doc.sents)) == 3


def test_default_pipeline_download_failure_falls_back(monkeypatch):
    def fail(model):
        raise SystemExit(1)  # what spacy.cli.download does when it cannot fetch the package
    with _source("ko"), patch.object(nlp_loader.spacy, "load", side_effect=OSError("missing")), \
            patch.object(nlp_loader, "download", side_effect=fail):
        nlp = nlp_loader.init_nlp()
    assert nlp.lang == "xx" and "sentencizer" in nlp.pipe_names


def test_configured_pipeline_download_failure_still_fails():
    # A model the user configured (or the stock ones: en, zh, ja, ...) must not silently degrade.
    with _source("en"), patch.object(nlp_loader.spacy, "load", side_effect=OSError("missing")), \
            patch.object(nlp_loader, "download", side_effect=RuntimeError("offline")):
        with pytest.raises(RuntimeError, match="offline"):
            nlp_loader.init_nlp()


# ------------------------------------------------------------------
# The whole spaCy split stage runs for newly supported languages
# ------------------------------------------------------------------

@pytest.fixture
def project(tmp_path, monkeypatch):
    """A working directory with config.yaml (auto -> detected language) and cleaned_chunks.xlsx."""
    def make(language, words):
        text = (ROOT / "config.yaml.example").read_text(encoding="utf-8")
        text, count = re.subn(r"^  language: .*\n  detected_language: .*$",
                              f"  language: 'auto'\n  detected_language: '{language}'",
                              text, count=1, flags=re.M)
        assert count == 1
        (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
        (tmp_path / "output/log").mkdir(parents=True)
        pd.DataFrame({"text": words}).to_excel(tmp_path / "output/log/cleaned_chunks.xlsx", index=False)
        monkeypatch.chdir(tmp_path)
        return tmp_path
    return make


def run_split_stage(nlp):
    from core.spacy_utils.split_by_mark import split_by_mark
    from core.spacy_utils.split_by_comma import split_by_comma_main
    from core.spacy_utils.split_by_connector import split_sentences_main
    from core.spacy_utils.split_long_by_root import split_long_by_root_main
    from core.utils.models import _3_1_SPLIT_BY_NLP
    split_by_mark(nlp)
    split_by_comma_main(nlp)
    split_sentences_main(nlp)
    split_long_by_root_main(nlp)
    return Path(_3_1_SPLIT_BY_NLP).read_text(encoding="utf-8").splitlines()


KO_WORDS = "안녕하세요. 저는 오늘 인생을 다시 시작한 이야기를 하려고 합니다. 여러분, 끈기가 중요합니다! 감사합니다.".split()


def test_korean_split_stage_runs_without_a_downloaded_model(project):
    # Mini: auto detected 'ko' and get_joiner raised "Unsupported language code: ko".
    project("ko", KO_WORDS)
    assert config_utils.get_source_language() == "ko"
    lines = run_split_stage(nlp_loader.punctuation_nlp())
    assert lines == ["안녕하세요.", "저는 오늘 인생을 다시 시작한 이야기를 하려고 합니다.",
                     "여러분, 끈기가 중요합니다!", "감사합니다."]


def test_thai_uses_unspaced_joiner_in_split_stage(project):
    project("th", ["สวัสดี", "ครับ", "วันนี้", "อากาศ", "ดี"])
    assert run_split_stage(nlp_loader.punctuation_nlp()) == ["สวัสดีครับวันนี้อากาศดี"]


def test_code_switched_chinese_keeps_english_spaces_in_split_stage(project):
    project("zh", ["Hello，", "Fiona", "呀", "，", "有", "个", "meeting", "啊", "。",
                   "call", "me", "Lisa", "就", "好", "。"])
    lines = run_split_stage(nlp_loader.punctuation_nlp())
    text = "".join(lines)
    assert "Hello，Fiona呀" in text and "有个meeting啊" in text and "call me Lisa就好" in text


def test_split_positions_use_the_same_join(project):
    # _3_2_split_meaning compares the LLM split (spaces between words) with the joined original.
    project("zh", ["x"])
    from core._3_2_split_meaning import find_split_positions
    original = "我们call me Lisa就好然后开会"
    assert find_split_positions(original, "我们 call me Lisa 就好[br]然后 开会") == [len("我们call me Lisa就好")]


@pytest.mark.parametrize("tokens,expected", [
    (["2", "0", "2", "5", "年"], "2025年"),
    (["２", "０", "２", "６", "年"], "２０２６年"),
    (["1,", "2", "3", "4", ".", "5", "円"], "1,234.5円"),
])
def test_unspaced_numeric_tokens_stay_contiguous(tokens, expected):
    assert join_words(tokens, "") == expected


@pytest.mark.parametrize("text", ["2025年に行きます。", "今日は２０２６年です。", "①テストです。", "ｶﾞｯﾂです。"])
def test_japanese_aligner_tokens_preserve_text(text):
    pytest.importorskip("qwen_asr")
    from qwen_asr.inference.qwen3_forced_aligner import Qwen3ForceAlignProcessor
    from core.asr_backend.qwen_asr_local import attach_words
    tokens, _ = Qwen3ForceAlignProcessor().encode_timestamp(text, "Japanese")
    aligned = attach_words(text, [(token, i, i + 1) for i, token in enumerate(tokens)])
    assert join_words([item["word"] for item in aligned], "") == text


# ------------------------------------------------------------------
# sidebar: recognition language dropdown (#395, #264, #280, #394, #408, #475)
# ------------------------------------------------------------------

def test_recognition_languages_cover_every_qwen_language():
    from core.asr_backend.qwen_asr_local import ISO_TO_QWEN
    from core.st_utils.sidebar_setting import LANGUAGE_LABELS, recognition_languages

    langs = recognition_languages("en")

    assert list(langs.values())[:9] == ["auto", "en", "zh", "es", "ru", "fr", "de", "it", "ja"]
    assert set(langs.values()) == {"auto", *ISO_TO_QWEN}
    assert len(langs) == len(ISO_TO_QWEN) + 1
    assert set(LANGUAGE_LABELS) == set(ISO_TO_QWEN)


@pytest.mark.parametrize("configured", ["uk", "he", None])
def test_hand_configured_language_does_not_break_the_dropdown(configured):
    from core.st_utils.sidebar_setting import recognition_languages

    langs = recognition_languages(configured)

    assert list(langs.values()).index(configured) == len(langs) - 1


# ------------------------------------------------------------------
# split_by_mark: long videos are tokenized in batches (#238)
# ------------------------------------------------------------------

def test_batch_words_stays_below_the_byte_limit_and_cuts_after_sentences():
    from core.spacy_utils.split_by_mark import batch_words

    words = [word for i in range(300) for word in ("これは", "とても", "長い", f"文{i}", "です。")]

    batches = batch_words(words, max_bytes=1000)

    assert [word for batch in batches for word in batch] == words
    assert len(batches) > 1
    assert all(sum(len(word.encode("utf-8")) + 1 for word in batch) <= 1000 for batch in batches)
    assert all(batch[-1].endswith("。") for batch in batches)


def test_batch_words_without_punctuation_and_short_input():
    from core.spacy_utils.split_by_mark import batch_words

    words = ["word"] * 1000

    assert batch_words(["short", "text."]) == [["short", "text."]]
    assert batch_words([]) == []
    batches = batch_words(words, max_bytes=100)
    assert [word for batch in batches for word in batch] == words
    assert all(len(batch) == 20 for batch in batches)


def test_split_by_mark_handles_text_longer_than_the_tokenizer_limit(tmp_path, monkeypatch):
    import sys
    import spacy
    import core.spacy_utils.split_by_mark  # noqa: F401  (the package re-exports the function under this name)
    module = sys.modules["core.spacy_utils.split_by_mark"]

    nlp = spacy.blank("en")
    nlp.add_pipe("sentencizer")
    seen = []

    def limited_nlp(text):
        seen.append(len(text.encode("utf-8")))
        assert seen[-1] <= 49149
        return nlp(text)

    words = [word for i in range(6000) for word in ("This", "is", "sentence", "number", f"{i}.")]
    output = tmp_path / "split_by_mark.txt"
    monkeypatch.setattr(module, "SPLIT_BY_MARK_FILE", str(output))
    monkeypatch.setattr(module, "load_key", lambda key: "en")
    monkeypatch.setattr(module.pd, "read_excel", lambda path: pd.DataFrame({"text": words}))

    module.split_by_mark(limited_nlp)

    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(seen) > 1
    assert lines == [f"This is sentence number {i}." for i in range(6000)]


# ------------------------------------------------------------------
# _3_2_split_meaning: tolerant of the split reply, mechanical fallback (#340)
# ------------------------------------------------------------------

@pytest.mark.parametrize("response,expected", [
    ({"split1": "a b[br]c d", "split2": "a[br]b c d", "choice": "2"}, "a[br]b c d"),
    ({"split1": "a b[br]c d", "split2": "a[br]b c d", "choice": 1}, "a b[br]c d"),
    ({"split1": "a b[br]c d", "split2": "a[br]b c d", "choice": "split2"}, "a[br]b c d"),
    ({"split1": "a b[br]c d", "split2": "a[br]b c d", "choice": "1 or 2"}, "a b[br]c d"),
    ({"split1": "a b[br]c d", "split2": "a[br]b c d"}, "a b[br]c d"),
    ({"split1": "a b<br>c d", "choice": "1"}, "a b[br]c d"),
    ({"split1": "a b <br/> c d", "choice": "1"}, "a b [br] c d"),
    ({"split1": "a b[BR]c d", "choice": "1"}, "a b[br]c d"),
    ({"split1": "a b c d", "split2": "a b<BR />c d", "choice": "1"}, "a b[br]c d"),
    ({"split1": "a b c d[br]", "split2": "a b c d", "choice": "1"}, None),
    ({"choice": "3"}, None),
])
def test_pick_split(response, expected):
    from core._3_2_split_meaning import pick_split

    assert pick_split(response) == expected


def _split_meaning(monkeypatch, language, ask_gpt):
    import core._3_2_split_meaning as module

    monkeypatch.setattr(module, "get_split_prompt", lambda *args: "prompt")
    monkeypatch.setattr(module, "get_source_language", lambda: language)
    monkeypatch.setattr(module, "load_key", lambda key: language)
    monkeypatch.setattr(module, "ask_gpt", ask_gpt)
    return module


def test_split_sentence_accepts_html_br_and_missing_choice(monkeypatch):
    sentence = "This is the first half of the sentence, and this is the second half of it."
    reply = {"split1": "This is the first half of the sentence,<br>and this is the second half of it."}
    module = _split_meaning(monkeypatch, "en", lambda *args, valid_def, **kwargs: reply if valid_def(reply)["status"] == "success" else None)

    assert module.split_sentence(sentence, 2) == \
        "This is the first half of the sentence,\n and this is the second half of it."


@pytest.mark.parametrize("language,sentence,num_parts,expected", [
    ("en", "This is the first half of the sentence, and this is the second half of it.", 2,
     ["This is the first half of the sentence,", "and this is the second half of it."]),
    ("en", "one two three four five six seven eight nine ten eleven twelve", 3,
     ["one two three four", "five six seven eight", "nine ten eleven twelve"]),
    ("zh", "今天我们来聊一聊人工智能的未来，以及它会怎样改变每个人的生活", 2,
     ["今天我们来聊一聊人工智能的未来，", "以及它会怎样改变每个人的生活"]),
    ("zh", "今天我们来聊一聊人工智能的未来以及它会怎样改变每个人的生活", 2,
     ["今天我们来聊一聊人工智能的未", "来以及它会怎样改变每个人的生活"]),
    ("en", "Supercalifragilisticexpialidocious", 2, ["Supercalifragilisticexpialidocious"]),
])
def test_split_falls_back_to_a_mechanical_split(monkeypatch, language, sentence, num_parts, expected):
    def failing_ask_gpt(*args, **kwargs):
        raise ValueError("❎ API response error: Split failed, no [br] found")

    module = _split_meaning(monkeypatch, language, failing_ask_gpt)

    result = module.split_sentence(sentence, num_parts).split("\n")

    assert result == expected
    assert "".join(result).replace(" ", "") == sentence.replace(" ", "")


def test_split_does_not_swallow_a_stop_request(monkeypatch):
    from core.task_runner import StopTask

    def stopped(*args, **kwargs):
        raise StopTask()

    module = _split_meaning(monkeypatch, "en", stopped)

    with pytest.raises(StopTask):
        module.split_sentence("some long sentence that was being split", 2)


# ------------
# Source language: the selection, the detection and spaCy
# ------------

def _source_config(monkeypatch, tmp_path, language, detected):
    path = tmp_path / "config.yaml"
    path.write_text(f"whisper:\n  language: {language}\n  detected_language: {detected}\n", encoding="utf-8")
    monkeypatch.setattr(config_utils, "CONFIG_PATH", str(path))


def test_manual_selection_updates_both_fields(monkeypatch, tmp_path):
    _source_config(monkeypatch, tmp_path, "en", "en")
    config_utils.update_key("whisper.language", "ja")
    assert config_utils.load_key("whisper.detected_language") == "ja"
    config_utils.update_key("whisper.language", "auto")
    assert config_utils.load_key("whisper.detected_language") == "ja"
    config_utils.update_key("whisper.detected_language", "fr")
    assert config_utils.load_key("whisper.language") == "auto"
    assert config_utils.get_source_language() == "fr"


def test_nlp_uses_explicit_non_english_language_despite_stale_detection(monkeypatch, tmp_path):
    _source_config(monkeypatch, tmp_path, "ja", "en")
    with patch.object(nlp_loader.spacy, "load") as load:
        nlp_loader.init_nlp()
    load.assert_called_once_with(nlp_loader.get_spacy_model("ja"))
    assert "**ja**" in prompts.get_split_prompt("Example")


def test_unknown_auto_language_requires_transcription(monkeypatch):
    monkeypatch.setattr(config_utils, "load_key", lambda key: {"language": "auto", "detected_language": "auto"})
    with pytest.raises(ValueError, match="Run transcription"):
        config_utils.get_source_language()
