"""Subtitle lines are split by how wide they are drawn (core/_5_split_sub.py), not by how many characters they have."""
import pandas as pd
import pytest

import core._5_split_sub as split_sub
from core._5_split_sub import SOURCE, TRANSLATION, line_width, uses_cjk_font


def _settings(monkeypatch, max_length=80, multiplier=1.0):
    settings = {"subtitle": {"max_length": max_length, "target_multiplier": multiplier}, "max_workers": 2}
    monkeypatch.setattr(split_sub, "load_key", lambda key: settings[key])


def _too_long(src, tr):
    return split_sub.length_check([src], [tr])(src, tr)


# ------------------------------------------------------------------
# How wide a line is drawn
# ------------------------------------------------------------------

def test_a_row_is_80_latin_letters_wide():
    for row in (TRANSLATION, SOURCE):
        assert line_width("a" * 80, row, cjk_font=False) == 80


@pytest.mark.parametrize("text,translation,source", [
    ("中文字幕", 4 * 2.84, 4 * 2.27),
    ("ひらがなカタカナ", 8 * 2.79, 8 * 2.27),
    ("한국어자막", 5 * 2.57, 5 * 2.11),
    ("ภาษาไทย", 7 * 1.13, 7 * 1.05),
    ("Русский", 7 * 1.14, 7 * 1.13),
    ("हिन्दी", 6 * 1.15, 6 * 1.05),
])
def test_each_script_has_its_own_width(text, translation, source):
    cjk_font = uses_cjk_font([text])
    assert line_width(text, TRANSLATION, cjk_font) == pytest.approx(translation)
    assert line_width(text, SOURCE, cjk_font) == pytest.approx(source)


def test_latin_in_a_cjk_font_is_wider_and_its_spaces_narrower():
    assert line_width("Brendan Eich", TRANSLATION, cjk_font=False) == 12
    assert line_width("Brendan Eich", TRANSLATION, cjk_font=True) == pytest.approx(11 * 1.5 + 0.85)
    assert line_width("Brendan Eich", SOURCE, cjk_font=True) == pytest.approx(11 * 1.2 + 0.7)


@pytest.mark.parametrize("lines,expected", [
    (["JavaScript 是在十天之内创造出来的", "由 Brendan Eich 设计"], True),
    (["The word 你好 means hello in Chinese."], False),
    (["1995년 브렌던 아이크가 단 열흘 만에 만들었습니다"], True),
    (["1995 年にブレンダン・アイクが作りました"], True),
    (["Сегодня он работает на миллиардах устройств"], False),
    (["123 !?", "♪♪"], False),
    ([], False),
])
def test_a_track_is_in_a_cjk_font_when_most_of_what_it_says_is_cjk(lines, expected):
    assert uses_cjk_font(lines) is expected


def test_the_split_and_the_typesetter_agree_on_the_font():
    typeset = pytest.importorskip("core.utils.typeset")
    for lines in (
        ["JavaScript 是在十天之内创造出来的", "由 Brendan Eich 设计"],
        ["The word 你好 means hello in Chinese."],
        ["1995년 브렌던 아이크가 단 열흘 만에 만들었습니다"],
        ["1995 年にブレンダン・アイクが作りました"],
        ["佢係 Brendan Eich 喺 1995 年淨係用咗十日整出嚟嘅"],
        ["มันถูกสร้างขึ้นในปี 1995 โดยเบรนแดน ไอค์"],
    ):
        assert uses_cjk_font(lines) == (typeset.classify(lines) in {"zh", "ja", "ko"}), lines


def _drawn_width(typeset, text, role):
    """Width of `text` on one row as the typesetter draws it, in units of 1/80 of a landscape row."""
    wide = typeset.geometry(40000, 480)  # the same type size, and room enough that nothing is broken or tightened
    block = typeset.typeset_cue(typeset.Cue(0, 1000, text), typeset.plan_track(role, [text]), wide)
    (line,) = block.lines
    factor, scale = block.squeeze
    width = 0.0
    for index, token in enumerate(line):
        if index and token.space_before:
            width += scale * (token.gap_glyphs + factor * token.gap_spacing)
        width += scale * (token.glyphs + factor * token.spacing)
    return width * wide.unit / (typeset.geometry(854, 480).max_width / 80)


@pytest.mark.parametrize("text", [
    "如今它运行在全世界数十亿台各种各样的设备上从网页浏览器到服务器甚至再到我们每个人口袋里的智能手机",
    "如今它運行在全世界數十億台各式各樣的裝置上從網頁瀏覽器到伺服器甚至再到我們每個人口袋裡的智慧型手機",
    "いまではせかいじゅうのウェブブラウザからサーバーそしてわたしたちのポケットのなかのスマートフォンまで",
    "오늘날에는전세계의웹브라우저부터서버그리고우리주머니속스마트폰까지수십억대의다양한기기에서실행되고있습니다",
])
def test_the_widths_are_those_the_typesetter_draws(text):
    typeset = pytest.importorskip("core.utils.typeset")
    from core.utils import subtitle_fonts

    if subtitle_fonts.missing([typeset.track_family(typeset.MAIN, [text])]):
        pytest.skip("the Chinese and Japanese faces are downloaded on first use")
    cjk_font = uses_cjk_font([text])
    for row, role in ((TRANSLATION, typeset.MAIN), (SOURCE, typeset.SECONDARY)):
        assert line_width(text, row, cjk_font) == pytest.approx(_drawn_width(typeset, text, role), rel=0.02)


# ------------------------------------------------------------------
# Which lines are split
# ------------------------------------------------------------------

@pytest.mark.parametrize("src,tr,expected", [
    ("a" * 80, "短", False),
    ("a" * 81, "短", True),
    ("中" * 35, "short", False),                  # a Chinese source row holds 35 ideographs
    ("中" * 36, "short", True),
    ("한" * 37, "short", False),
    ("한" * 38, "short", True),
    ("short", "中" * 46, False),                  # a Chinese translation reads well as two rows of 23
    ("short", "中" * 47, True),
    ("short", "中" * 46 + "。", False),           # shown without the full stop
    ("short", "中" * 23 + "，" + "中" * 23, False),  # nor its commas: a narrow space instead
    ("short", "か" * 47, False),
    ("short", "か" * 48, True),
    ("short", "a" * 130, False),
    ("short", "a" * 135, True),
])
def test_a_line_is_split_when_it_is_drawn_too_wide(monkeypatch, src, tr, expected):
    _settings(monkeypatch)
    assert _too_long(src, tr) is expected


def test_max_length_and_target_multiplier_still_apply(monkeypatch):
    _settings(monkeypatch, max_length=40)
    assert _too_long("a" * 40, "短") is False
    assert _too_long("a" * 41, "短") is True
    _settings(monkeypatch, multiplier=1.2)
    assert _too_long("a" * 80, "中" * 38) is False  # the multiplier is for the translation only
    assert _too_long("a" * 80, "中" * 39) is True


def test_source_lines_without_a_translation_are_split_by_width(monkeypatch):
    _settings(monkeypatch)
    monkeypatch.setattr(split_sub, "check_cancel", lambda: None)
    asked = []

    def split_sentence(sentence, num_parts):
        asked.append(sentence)
        words = sentence.split(" ") if " " in sentence else list(sentence)
        joiner, middle = (" " if " " in sentence else ""), len(words) // 2
        return joiner.join(words[:middle]) + "\n" + joiner.join(words[middle:])

    monkeypatch.setattr(split_sub, "split_sentence", split_sentence)

    assert split_sub.split_source_lines(["中" * 35, "中" * 36]) == ["中" * 35, "中" * 18, "中" * 18]
    assert asked == ["中" * 36]

    english = " ".join(["word"] * 16)  # 79 letters and spaces
    assert split_sub.split_source_lines([english]) == [english]
    longer = english + " x"
    assert split_sub.split_source_lines([longer]) == [" ".join(["word"] * 8), " ".join(["word"] * 8 + ["x"])]

    # A very long line is split again until it fits, three times at most
    lines = split_sub.split_source_lines(["中" * 150])
    assert "".join(lines) == "中" * 150
    assert all(line_width(line, SOURCE, cjk_font=True) <= 80 for line in lines)
    assert len(lines) == 8


# ------------------------------------------------------------------
# _6_gen_sub: punctuation-only subtitle lines (#459, #471)
# ------------------------------------------------------------------

def _words():
    return pd.DataFrame({
        "text": ["Hello", "world.", "How", "are", "you?"],
        "start": [0.0, 0.5, 2.0, 2.4, 2.8],
        "end": [0.4, 1.0, 2.3, 2.7, 3.2],
    })


@pytest.mark.parametrize("sentences,expected", [
    (["...", "Hello world.", "How are you?"], [(0.0, 0.0), (0.0, 1.0), (2.0, 3.2)]),
    (["Hello world.", "——", "How are you?"], [(0.0, 1.0), (1.0, 2.0), (2.0, 3.2)]),
    (["Hello world.", "How are you?", "!"], [(0.0, 1.0), (2.0, 3.2), (3.2, 3.2)]),
    (["Hello world.", "…", "。", "How are you?"], [(0.0, 1.0), (1.0, 2.0), (2.0, 2.0), (2.0, 3.2)]),
])
def test_punctuation_only_lines_get_a_timestamp(sentences, expected):
    from core._6_gen_sub import get_sentence_timestamps

    stamps = get_sentence_timestamps(_words(), pd.DataFrame({"Source": sentences}))

    assert stamps == expected
    assert all(start <= end for start, end in stamps)


def test_unmatched_sentence_still_raises():
    from core._6_gen_sub import get_sentence_timestamps

    with pytest.raises(ValueError):
        get_sentence_timestamps(_words(), pd.DataFrame({"Source": ["Hello world.", "Something else"]}))


# ------------------------------------------------------------------
# _5_split_sub: re-merged translation follows the target script (#359)
# ------------------------------------------------------------------

@pytest.mark.parametrize("source_language,parts,expected", [
    ("en", ["今天我们来聊一聊", "人工智能的未来"], "今天我们来聊一聊人工智能的未来"),
    ("en", ["我们用 Python", "写了 3 个脚本"], "我们用 Python写了 3 个脚本"),
    ("zh", ["Today we talk about", "the future of AI"], "Today we talk about the future of AI"),
    ("ja", ["It shipped in 2024", "5 people built it"], "It shipped in 2024 5 people built it"),
    ("en", ["오늘은 인공지능의", "미래를 이야기합니다"], "오늘은 인공지능의 미래를 이야기합니다"),
])
def test_remerged_translation_uses_target_script_joiner(monkeypatch, source_language, parts, expected):
    import core._5_split_sub as split_sub

    align = [{f"target_part_{i + 1}": part} for i, part in enumerate(parts)]
    monkeypatch.setattr(split_sub, "ask_gpt", lambda *args, **kwargs: {"align": align})
    monkeypatch.setattr(split_sub, "load_key", lambda key: source_language if key.startswith("whisper") else None)

    _, tr_parts, remerged = split_sub.align_subs("src", "tr", "src part 1\nsrc part 2")

    assert tr_parts == parts
    assert remerged == expected


# ------------------------------------------------------------------
# A subtitle line is split on both sides or not at all (#369, #339)
# ------------------------------------------------------------------

def _split_sub(monkeypatch, split, align, max_length=20):
    import core._5_split_sub as module

    def fake_ask_gpt(prompt, resp_type=None, valid_def=None, log_title="default"):
        reply = align(prompt) if callable(align) else align
        if isinstance(reply, Exception):
            raise reply
        check = valid_def(reply)
        if check["status"] != "success":
            raise ValueError(check["message"])
        return reply

    settings = {"subtitle": {"max_length": max_length, "target_multiplier": 1.2}, "max_workers": 2}
    monkeypatch.setattr(module, "load_key", lambda key: settings[key])
    monkeypatch.setattr(module, "split_sentence", lambda sentence, num_parts: split(sentence) if callable(split) else split)
    monkeypatch.setattr(module, "get_align_prompt", lambda src, tr, part: tr)
    monkeypatch.setattr(module, "ask_gpt", fake_ask_gpt)
    return module


LONG_SRC = "this is a long source line that has to be split"
LONG_TR = "这是一行需要被切分的很长的译文字幕内容"


def test_split_sub_splits_both_sides(monkeypatch):
    module = _split_sub(
        monkeypatch,
        split="this is a long source line\nthat has to be split",
        align={"align": [{"target_part_1": "这是一行需要被切分的"}, {"target_part_2": "很长的译文字幕内容"}]},
    )

    src, tr, remerged = module.split_align_subs(["short", LONG_SRC], ["短", LONG_TR])

    assert src == ["short", "this is a long source line", "that has to be split"]
    assert tr == ["短", "这是一行需要被切分的", "很长的译文字幕内容"]
    assert remerged == ["短", "这是一行需要被切分的很长的译文字幕内容"]


@pytest.mark.parametrize("align", [
    {"align": [{"target_part_1": "这是"}, {"target_part_2": "一行"}, {"target_part_3": "译文"}]},
    {"align": [{"target_part_1": "这是一行需要被切分的很长的译文字幕内容"}, {"target_part_2": " "}]},
    {"align": [{"target_part_1": "这是一行"}, {"part_2": "译文"}]},
    {"align": "这是一行"},
    RuntimeError("connection reset"),
])
def test_split_sub_keeps_the_line_when_the_parts_do_not_match(monkeypatch, align):
    module = _split_sub(monkeypatch, split="this is a long source line\nthat has to be split", align=align)

    src, tr, remerged = module.split_align_subs(["short", LONG_SRC], ["短", LONG_TR])

    assert src == ["short", LONG_SRC]
    assert tr == ["短", LONG_TR]
    assert remerged == ["短", LONG_TR]


def test_split_sub_keeps_the_line_when_the_source_has_one_part(monkeypatch):
    module = _split_sub(
        monkeypatch,
        split=LONG_SRC,
        align={"align": [{"target_part_1": "这是一行"}, {"target_part_2": "译文"}]},
    )

    src, tr, _ = module.split_align_subs([LONG_SRC], [LONG_TR])

    assert (src, tr) == ([LONG_SRC], [LONG_TR])


def test_split_sub_stops_when_the_task_is_cancelled(monkeypatch):
    from core.task_runner import StopTask

    module = _split_sub(monkeypatch, split="this is a long source line\nthat has to be split", align=StopTask())

    with pytest.raises(StopTask):
        module.split_align_subs([LONG_SRC], [LONG_TR])


def test_split_sub_main_writes_lines_of_equal_length(monkeypatch, tmp_path):
    def align(prompt):
        if prompt == LONG_TR:
            return {"align": [{"target_part_1": "这是"}, {"target_part_2": "一行"}, {"target_part_3": "译文"}]}
        return {"align": [{"target_part_1": "第二行需要切分的"}, {"target_part_2": "比较长的译文字幕"}]}

    def split(sentence):
        if sentence == LONG_SRC:
            return "this is a long source line\nthat has to be split"
        return "another long source line\nthat is split in two"

    module = _split_sub(monkeypatch, split=split, align=align, max_length=30)
    translation, split_sub, remerged = (str(tmp_path / name) for name in ("t.xlsx", "s.xlsx", "r.xlsx"))
    pd.DataFrame({
        "Source": [LONG_SRC, "another long source line that is split in two"],
        "Translation": [LONG_TR, "第二行需要切分的比较长的译文字幕"],
    }).to_excel(translation, index=False)
    monkeypatch.setattr(module, "_4_2_TRANSLATION", translation)
    monkeypatch.setattr(module, "_5_SPLIT_SUB", split_sub)
    monkeypatch.setattr(module, "_5_REMERGED", remerged)

    module.split_for_sub_main()

    result = pd.read_excel(split_sub)
    assert result["Source"].tolist() == [LONG_SRC, "another long source line", "that is split in two"]
    assert result["Translation"].tolist() == [LONG_TR, "第二行需要切分的", "比较长的译文字幕"]
    assert not result.isna().any().any()
    assert not pd.read_excel(remerged).isna().any().any()
