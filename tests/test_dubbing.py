"""Dubbing: loudness, reference audio, speed and truncation, TTS backends, merging the dub; offline."""
import ast
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd
import pytest
from pydub import AudioSegment
from pydub.generators import Sine

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def normalize():
    if not shutil.which('ffmpeg'):
        pytest.skip('FFmpeg is required')
    path = Path(__file__).resolve().parents[1] / 'core/_12_dub_to_vid.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name == 'normalize_dub_audio']
    namespace = dict(subprocess=subprocess, json=json, math=math, check_cancel=lambda: None)
    exec(compile(tree, str(path), 'exec'), namespace)
    return namespace['normalize_dub_audio']


def render(tmp_path, normalize, name, audio):
    source, target = tmp_path / f'{name}.wav', tmp_path / f'{name}-normalized.wav'
    audio.export(source, format='wav')
    normalize(source, target)
    output = AudioSegment.from_wav(target)
    assert output.frame_count() == audio.frame_count()
    assert output.frame_rate == audio.frame_rate
    assert output.channels == audio.channels
    return output


def test_silence_does_not_drive_speech_gain(tmp_path, normalize):
    voice = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-15)
    silence = AudioSegment.silent(duration=6000, frame_rate=48000)
    continuous = render(tmp_path, normalize, 'continuous', voice)
    padded = render(tmp_path, normalize, 'padded', silence + voice + silence)
    assert abs(continuous[1000:5000].dBFS - padded[7000:11000].dBFS) < 0.3
    assert padded[1000:5000].rms == 0


def test_gain_preserves_sentence_dynamics_and_peak_headroom(tmp_path, normalize):
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=3000)
    source = tone.apply_gain(-12) + tone.apply_gain(-24)
    output = render(tmp_path, normalize, 'dynamics', source)
    assert abs((output[500:2500].dBFS - output[3500:5500].dBFS) - 12) < 0.1
    assert output.max_dBFS <= -0.99


def test_transient_peak_limits_gain(tmp_path, normalize):
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-35)
    transient = Sine(1000, sample_rate=48000).to_audio_segment(duration=10)
    source = tone.overlay(transient, position=3000)
    output = render(tmp_path, normalize, 'transient', source)
    assert output.max_dBFS <= -0.9


def test_silent_audio_remains_silent(tmp_path, normalize):
    output = render(tmp_path, normalize, 'silence', AudioSegment.silent(duration=2000, frame_rate=48000))
    assert output.rms == 0


def test_short_stereo_clip_is_preserved(tmp_path, normalize):
    tone = Sine(440, sample_rate=44100).to_audio_segment(duration=100).apply_gain(-12)
    stereo = AudioSegment.from_mono_audiosegments(tone, tone.apply_gain(-6))
    output = render(tmp_path, normalize, 'short-stereo', stereo)
    assert abs(output.dBFS - stereo.dBFS) < 0.1


def test_ffmpeg_failure_is_reported(tmp_path, normalize):
    with pytest.raises(subprocess.CalledProcessError):
        normalize(tmp_path / 'missing.wav', tmp_path / 'output.wav')


@pytest.mark.parametrize('has_background', [True, False])
def test_final_video_merge_with_real_ffmpeg(tmp_path, monkeypatch, has_background):
    import cv2
    from core import _1_ytdlp, _12_dub_to_vid as merge

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg and FFprobe are required')
    # Every generated file stays in the isolated workspace, including relative paths.
    monkeypatch.chdir(tmp_path)
    Path('output').mkdir()
    source = Path('output/source.mp4')
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                    '-i', 'color=c=black:s=320x240:r=25:d=6', '-c:v', 'mpeg4', str(source)], check=True)
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-18)
    tone.export('output/dub.mp3', format='mp3', bitrate='64k')
    if has_background:
        tone.apply_gain(-12).export('output/background.wav', format='wav')
    Path('output/dub.srt').write_text('1\n00:00:00,000 --> 00:00:06,000\nSynthetic test\n', encoding='utf-8')
    monkeypatch.setattr(_1_ytdlp, 'is_audio_only_input', lambda: False)
    monkeypatch.setattr(merge, 'find_video_files', lambda: str(source))
    monkeypatch.setattr(merge, '_BACKGROUND_AUDIO_FILE', 'output/background.wav')
    monkeypatch.setattr(merge, 'load_key', {'burn_subtitles': True, 'ffmpeg_gpu': False}.__getitem__)
    monkeypatch.setattr(merge, 'get_video_output', lambda: 'burn')
    monkeypatch.setattr(merge, 'check_cancel', lambda: None)
    monkeypatch.setattr(merge, 'get_subtitle_filter_candidates', lambda video, source, translation, width, height: [
        f"subtitles={translation}:force_style='FontSize=17,FontName=Arial'"])
    merge.merge_video_audio()
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json',
                            'output/output_dub.mp4'], check=True, capture_output=True, text=True)
    streams = json.loads(probe.stdout)['streams']
    audio = next(stream for stream in streams if stream['codec_type'] == 'audio')
    video = next(stream for stream in streams if stream['codec_type'] == 'video')
    assert audio['codec_name'] == 'aac'
    assert abs(float(audio['duration']) - 6.0) < 0.1
    assert abs(float(video['duration']) - 6.0) < 0.1
    assert Path('output/normalized_dub.wav').is_file()


def test_reference_audio_uses_raw_track_without_demucs(tmp_path, monkeypatch):
    import pandas as pd
    import soundfile as sf
    from core import _9_refer_audio as references

    if not shutil.which('ffmpeg'):
        pytest.skip('FFmpeg is required')
    raw = tmp_path / 'raw.mp3'
    Sine(440, sample_rate=32000).to_audio_segment(duration=1000).export(raw, format='mp3')
    tasks = tmp_path / 'tasks.xlsx'
    pd.DataFrame([{'number': 1, 'start_time': '00:00:00,000',
                   'end_time': '00:00:00,500'}]).to_excel(tasks, index=False)
    output = tmp_path / 'refers'
    monkeypatch.setattr(references, 'find_spec', lambda name: None)
    monkeypatch.setattr(references, '_RAW_AUDIO_FILE', str(raw))
    monkeypatch.setattr(references, '_8_1_AUDIO_TASK', str(tasks))
    monkeypatch.setattr(references, '_AUDIO_REFERS_DIR', str(output))
    monkeypatch.setattr(references, '_AUDIO_SEGS_DIR', str(tmp_path / 'segs'))

    references.extract_refer_audio_main()

    clip, rate = sf.read(output / '1.wav')
    assert 0.49 <= len(clip) / rate <= 0.51
    assert abs(clip).max() > 0.1


# ------------------------------------------------------------------
# _9_refer_audio: the skip check looks at the reference directory
# ------------------------------------------------------------------

def _refer_audio(monkeypatch, tmp_path):
    import numpy as np
    import core._9_refer_audio as refer

    refers, segs = tmp_path / "refers", tmp_path / "segs"
    segs.mkdir()
    monkeypatch.setattr(refer, "_AUDIO_REFERS_DIR", str(refers))
    monkeypatch.setattr(refer, "_AUDIO_SEGS_DIR", str(segs))
    monkeypatch.setattr(refer, "find_spec", lambda name: None)
    monkeypatch.setattr(refer.pd, "read_excel", lambda path: pd.DataFrame(
        {"number": [1, 2], "start_time": ["00:00:00,000", "00:00:01,000"], "end_time": ["00:00:01,000", "00:00:02,000"]}))
    monkeypatch.setattr(refer.sf, "read", lambda path: (np.zeros(32000, dtype="float32"), 16000))
    return refer, refers, segs


def test_refer_audio_is_extracted_even_when_dub_segments_exist(monkeypatch, tmp_path):
    refer, refers, segs = _refer_audio(monkeypatch, tmp_path)
    (segs / "1.wav").write_bytes(b"left over from an earlier dubbing run")

    refer.extract_refer_audio_main()

    assert sorted(path.name for path in refers.iterdir()) == ["1.wav", "2.wav"]


def test_refer_audio_is_skipped_when_references_exist(monkeypatch, tmp_path):
    refer, refers, _ = _refer_audio(monkeypatch, tmp_path)
    refers.mkdir()
    (refers / "1.wav").write_bytes(b"existing")

    refer.extract_refer_audio_main()

    assert [path.name for path in refers.iterdir()] == ["1.wav"]


# ------------------------------------------------------------------
# tts_settings: follow-ups to PR #613
# ------------------------------------------------------------------

def test_configured_keys_accepts_a_non_string_key():
    from core.st_utils.tts_settings import configured_keys

    config = {"sf_fish_tts.api_key": 1234567890, "sf_cosyvoice2.api_key": ""}

    assert configured_keys("SiliconFlow", "sf_cosyvoice2", config.get) == ("1234567890", False)


def test_removed_dubbing_method_of_an_old_config_is_a_clear_error(monkeypatch):
    from core import pipeline

    monkeypatch.setattr(pipeline, "load_key", lambda key: "azure_tts")
    with pytest.raises(ValueError, match="azure_tts"):
        pipeline.check_tts_method()

    monkeypatch.setattr(pipeline, "load_key", lambda key: "edge_tts")
    pipeline.check_tts_method()


def test_page_reads_the_truncated_lines_of_the_dubbing(monkeypatch, tmp_path):
    from core import pipeline

    log = tmp_path / "dub_truncated.json"
    monkeypatch.setattr(pipeline, "_10_DUB_TRUNCATED", str(log))
    assert pipeline.truncated_dubbing_lines() == []

    log.write_text('[{"number": 3, "line": "Hello", "spoken_seconds": 3.5, "kept_seconds": 2.9}]', encoding="utf-8")
    assert [item["number"] for item in pipeline.truncated_dubbing_lines()] == [3]

    log.write_text("[{", encoding="utf-8")
    assert pipeline.truncated_dubbing_lines() == []


def test_dubbing_checks_the_method_before_anything_else():
    from core import pipeline

    assert pipeline.DUBBING_STEPS[0][1][0] == "pipeline.check_tts_method"


# ------------------------------------------------------------------
# _10_gen_audio: dubbing that does not fit is sped up to the limit, then truncated
# (#436, #453, #351, #536)
# ------------------------------------------------------------------

def _chunk(real_durs, tol_dur=2.0, tolerance=0.0, gap=0.0):
    count = len(real_durs)
    return pd.DataFrame({"real_dur": real_durs, "tol_dur": [tol_dur] * count,
                         "tolerance": [tolerance] * count, "gap": [gap] * count})


@pytest.mark.parametrize("chunk,expected", [
    (_chunk([1.0, 1.0]), (1.0, True)),                       # fits as it is
    (_chunk([2.2, 2.2]), (1.128, True)),                     # a little faster
    (_chunk([5.0, 5.0]), (1.4, False)),                      # used to be 2.564
    (_chunk([87.6], tol_dur=0.2), (1.4, False)),             # used to be atempo=876
    (_chunk([1.0], tol_dur=0.1), (1.4, False)),              # used to divide by zero
    (_chunk([1.0], tol_dur=0.05), (1.4, False)),             # used to be negative
])
def test_speed_factor_is_clamped(chunk, expected):
    from core._10_gen_audio import process_chunk

    assert process_chunk(chunk, accept=1.2, min_speed=1.0, max_speed=1.4) == expected


def _dub_tasks(monkeypatch, tmp_path, durations, lines):
    """Two rows that share one 4 second chunk; adjust_audio_speed writes real wav files."""
    from pydub import AudioSegment
    from pydub.generators import Sine
    from core import _10_gen_audio as audio

    durations = dict(zip(("1_0", "2_0", "2_1"), durations))
    config = {"speed_factor.accept": 1.2, "speed_factor.min": 1.0, "speed_factor.max": 1.4}

    def fake_speed(temp_file, output_file, speed_factor):
        name = os.path.basename(output_file)[:-len(".wav")]
        Sine(440).to_audio_segment(duration=int(durations[name] / speed_factor * 1000)).export(output_file, format="wav")

    monkeypatch.setattr(audio, "load_key", config.get)
    monkeypatch.setattr(audio, "adjust_audio_speed", fake_speed)
    monkeypatch.setattr(audio, "get_audio_duration", lambda path: len(AudioSegment.from_wav(path)) / 1000)
    monkeypatch.setattr(audio, "OUTPUT_FILE_TEMPLATE", str(tmp_path / "{}.wav"))
    monkeypatch.setattr(audio, "TRUNCATED_LOG", str(tmp_path / "log" / "dub_truncated.json"))
    tasks = pd.DataFrame({
        "number": [1, 2], "cut_off": [0, 1], "tol_dur": [2.0, 2.0], "tolerance": [0.0, 0.0], "gap": [0.0, 0.0],
        "real_dur": [durations["1_0"], durations["2_0"] + durations["2_1"]],
        "start_time": ["00:00:10.000", "00:00:12.000"], "end_time": ["00:00:12.000", "00:00:14.000"],
        "lines": [lines[:1], lines[1:]],
    })
    return audio, tasks


def test_overlong_dubbing_is_truncated_and_logged(monkeypatch, tmp_path):
    import json
    from pydub import AudioSegment

    audio, tasks = _dub_tasks(monkeypatch, tmp_path, (2.8, 2.1, 2.8), ["first", "second", "third"])

    result = audio.merge_chunks(tasks)

    # at the 1.4 limit: 2.0s + 1.5s + 2.0s in a 4 second chunk
    assert result.at[0, "new_sub_times"] == [[10.0, 12.0]]
    assert result.at[1, "new_sub_times"] == [[12.0, 13.5], [13.5, 14.0]]
    assert len(AudioSegment.from_wav(tmp_path / "2_1.wav")) == 500
    assert len(AudioSegment.from_wav(tmp_path / "2_0.wav")) == 1500
    log = json.loads((tmp_path / "log" / "dub_truncated.json").read_text(encoding="utf-8"))
    assert log == [{"number": 2, "line": "third", "spoken_seconds": 2.0, "kept_seconds": 0.5, "speed_factor": 1.4}]


def test_line_that_starts_after_the_chunk_end_becomes_silence(monkeypatch, tmp_path):
    import json
    from pydub import AudioSegment

    audio, tasks = _dub_tasks(monkeypatch, tmp_path, (4.2, 2.8, 1.4), ["first", "second", "third"])

    result = audio.merge_chunks(tasks)

    # 3.0s + 2.0s + 1.0s: the second line is cut to 1s, the third has no room at all
    assert result.at[0, "new_sub_times"] == [[10.0, 13.0]]
    assert result.at[1, "new_sub_times"] == [[13.0, 14.0], [14.0, 14.0]]
    assert len(AudioSegment.from_wav(tmp_path / "2_1.wav")) == 10
    assert AudioSegment.from_wav(tmp_path / "2_1.wav").rms == 0
    log = json.loads((tmp_path / "log" / "dub_truncated.json").read_text(encoding="utf-8"))
    assert [(item["line"], item["kept_seconds"]) for item in log] == [("second", 1.0), ("third", 0.0)]


def test_dubbing_that_fits_leaves_no_truncation_log(monkeypatch, tmp_path):
    audio, tasks = _dub_tasks(monkeypatch, tmp_path, (1.5, 1.0, 1.0), ["first", "second", "third"])
    log = tmp_path / "log" / "dub_truncated.json"
    log.parent.mkdir()
    log.write_text("[]", encoding="utf-8")  # left by an earlier run

    result = audio.merge_chunks(tasks)

    assert result.at[1, "new_sub_times"][-1][1] <= 14.0
    assert not log.exists()


def test_abnormal_duration_after_speed_change_is_trimmed(monkeypatch, tmp_path):
    from pydub import AudioSegment
    from pydub.generators import Sine
    from core import _10_gen_audio as audio

    source, output = tmp_path / "in.wav", tmp_path / "out.wav"
    Sine(440).to_audio_segment(duration=4000).export(source, format="wav")

    def fake_ffmpeg(cmd, **kwargs):  # an ffmpeg that ignores atempo
        Sine(440).to_audio_segment(duration=4000).export(cmd[-1], format="wav")

    monkeypatch.setattr(audio.subprocess, "run", fake_ffmpeg)
    monkeypatch.setattr(audio, "get_audio_duration", lambda path: len(AudioSegment.from_wav(path)) / 1000)

    audio.adjust_audio_speed(str(source), str(output), 1.25)

    assert len(AudioSegment.from_wav(output)) == 3200


# ------------------------------------------------------------------
# CosyVoice2 reference audio stays within the limits of the API (#468)
# ------------------------------------------------------------------

def _reference(tmp_path, seconds, frame_rate=44100, channels=2):
    from pydub.generators import Sine

    path = tmp_path / "reference.wav"
    tone = Sine(220, sample_rate=frame_rate).to_audio_segment(duration=seconds * 1000).set_channels(channels)
    tone.export(path, format="wav")
    return path


def _decode_reference(encoded):
    import base64
    import io
    from pydub import AudioSegment

    return AudioSegment.from_file(io.BytesIO(base64.b64decode(encoded)), format="wav")


def test_long_reference_is_cut_with_its_text(tmp_path):
    from core.tts_backend.sf_cosyvoice2 import prepare_reference

    path = _reference(tmp_path, 30)
    text = "one two three four five six seven eight nine ten eleven twelve"

    encoded, prompt_text = prepare_reference(path, text)

    audio = _decode_reference(encoded)
    assert (audio.channels, audio.frame_rate, audio.sample_width) == (1, 24000, 2)
    assert len(audio) == 15000
    assert len(encoded) < os.path.getsize(path) / 4
    assert prompt_text == "one two three four five six"


def test_short_reference_keeps_its_length_and_text(tmp_path):
    from core.tts_backend.sf_cosyvoice2 import prepare_reference

    encoded, prompt_text = prepare_reference(_reference(tmp_path, 4), "这是一句完整的参考文本")

    assert abs(len(_decode_reference(encoded)) - 4000) <= 1
    assert prompt_text == "这是一句完整的参考文本"


def test_long_reference_in_an_unspaced_language(tmp_path):
    from core.tts_backend.sf_cosyvoice2 import prepare_reference

    _, prompt_text = prepare_reference(_reference(tmp_path, 30, 16000, 1), "一二三四五六七八九十")

    assert prompt_text == "一二三四五"


# ------------------------------------------------------------------
# The dub is merged into the video when subtitles are not burned in (#482)
# ------------------------------------------------------------------

def _dub_video(monkeypatch, tmp_path, codec, container, has_background=True):
    import json
    import shutil
    import subprocess
    from pathlib import Path
    from pydub.generators import Sine
    from core import _1_ytdlp, _12_dub_to_vid as merge

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg and FFprobe are required')
    monkeypatch.chdir(tmp_path)
    Path('output').mkdir()
    source = Path(f'output/source.{container}')
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                    '-i', 'color=c=black:s=320x240:r=25:d=6', '-c:v', codec, str(source)], check=True)
    tone = Sine(440, sample_rate=48000).to_audio_segment(duration=6000).apply_gain(-18)
    tone.export('output/dub.mp3', format='mp3', bitrate='64k')
    if has_background:
        tone.apply_gain(-12).export('output/background.wav', format='wav')
    monkeypatch.setattr(_1_ytdlp, 'is_audio_only_input', lambda: False)
    monkeypatch.setattr(merge, 'find_video_files', lambda: str(source))
    monkeypatch.setattr(merge, '_BACKGROUND_AUDIO_FILE', 'output/background.wav')
    monkeypatch.setattr(merge, 'load_key', {'burn_subtitles': False, 'ffmpeg_gpu': False}.__getitem__)
    monkeypatch.setattr(merge, 'check_cancel', lambda: None)
    merge.merge_video_audio()
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json',
                            'output/output_dub.mp4'], check=True, capture_output=True, text=True)
    streams = json.loads(probe.stdout)['streams']
    return {stream['codec_type']: stream for stream in streams}


@pytest.mark.parametrize('has_background', [True, False])
def test_dub_is_merged_without_burning_subtitles(monkeypatch, tmp_path, has_background):
    streams = _dub_video(monkeypatch, tmp_path, 'mpeg4', 'mp4', has_background)

    assert streams['video']['codec_name'] == 'mpeg4'  # copied, not encoded again
    assert streams['audio']['codec_name'] == 'aac'
    assert abs(float(streams['video']['duration']) - 6.0) < 0.1
    assert abs(float(streams['audio']['duration']) - 6.0) < 0.1


def test_video_that_cannot_be_copied_is_encoded_again(monkeypatch, tmp_path):
    streams = _dub_video(monkeypatch, tmp_path, 'flv1', 'flv')

    assert streams['video']['codec_name'] != 'flv1'
    assert abs(float(streams['video']['duration']) - 6.0) < 0.1
    assert streams['audio']['codec_name'] == 'aac'


# ------------------------------------------------------------------
# Dubbing: a failed request is an error, not a silent line
# ------------------------------------------------------------------

class _Refused:
    status_code = 401
    text = '{"error": "invalid key"}'
    content = b'{"error": "invalid key"}'

    def json(self):
        return {"error": "invalid key"}


def test_refused_openai_request_is_an_error(monkeypatch, tmp_path):
    from core.tts_backend import openai_tts

    monkeypatch.setattr(openai_tts, "load_key", lambda key: "alloy" if key.endswith("voice") else "value")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: default)
    monkeypatch.setattr(openai_tts.requests, "post", lambda *args, **kwargs: _Refused())
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    audio = tmp_path / "1.wav"

    with pytest.raises(ValueError, match="401"):
        openai_tts.openai_tts("Hello", str(audio))

    assert not audio.exists()


def test_openai_speech_uses_the_service_and_model_of_the_config(monkeypatch, tmp_path):
    from core.tts_backend import openai_tts

    class Audio:
        status_code = 200
        content = b"RIFF"

    requests = []
    config = {"openai_tts.base_url": "http://localhost:8880/v1/", "openai_tts.model": "kokoro"}
    monkeypatch.setattr(openai_tts, "load_key", lambda key: "nova" if key.endswith("voice") else "value")
    monkeypatch.setattr(openai_tts, "load_key_or", lambda key, default: config.get(key, default))
    monkeypatch.setattr(openai_tts.requests, "post", lambda url, **kwargs: requests.append((url, kwargs["json"])) or Audio())

    openai_tts.openai_tts("Hello", str(tmp_path / "1.wav"))
    config.clear()  # a config.yaml from before these settings
    openai_tts.openai_tts("Hello", str(tmp_path / "2.wav"))

    assert [(url, body["model"], body["voice"]) for url, body in requests] == [
        ("http://localhost:8880/v1/audio/speech", "kokoro", "nova"),
        ("https://api.openlux.ai/v1/audio/speech", "gpt-4o-mini-tts", "nova")]
    assert (tmp_path / "2.wav").read_bytes() == b"RIFF"


def test_dubbing_stops_when_the_service_refuses(monkeypatch, tmp_path):
    from core.tts_backend import tts_main

    def refuse(text, save_as):
        raise ValueError("OpenAI TTS request failed: HTTP 401")

    monkeypatch.setattr(tts_main, "load_key", lambda key: "openai_tts")
    monkeypatch.setattr(tts_main, "openai_tts", refuse)
    monkeypatch.setattr(tts_main, "ask_gpt", lambda *args, **kwargs: {"text": "Hello there"})
    audio = tmp_path / "1.wav"

    with pytest.raises(Exception, match="401"):
        tts_main.tts_main("Hello there", str(audio), 1, None)

    assert not audio.exists()


# ------------------------------------------------------------------
# Dubbing: the duration of Japanese text, hyphens inside words
# ------------------------------------------------------------------

def test_estimator_starts_when_optional_g2p_data_is_unavailable():
    """Duration estimation must work on a fresh install without NLTK corpora."""
    code = """
import sys
import types

g2p = types.ModuleType('g2p_en')
class MissingData:
    def __init__(self):
        raise LookupError('NLTK cmudict is unavailable')
g2p.G2p = MissingData
sys.modules['g2p_en'] = g2p

from core.tts_backend.estimate_duration import init_estimator
estimator = init_estimator()
assert estimator.count_syllables('Hello world', 'en') > 0
assert estimator.count_syllables('你好世界', 'zh') == 4
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr



def test_japanese_text_is_not_estimated_as_chinese():
    from core.tts_backend.estimate_duration import init_estimator, estimate_duration

    estimator = init_estimator()
    # 3 kanji and 17 kana: as Chinese, the kana were left out and the estimate was 1.9 s for 4.9 s
    japanese = estimate_duration("皆さん、こんにちは 新しいエピソードの始まりです", estimator)
    chinese = estimate_duration("大家好，欢迎收看新的一期", estimator)

    assert 4 < japanese < 5.5
    assert chinese == pytest.approx(11 * 0.21 + 0.1)


@pytest.mark.parametrize("line,expected", [
    ("What matters is getting hands-on quickly", "What matters is getting hands-on quickly"),
    ("- Hello. - Hi (laughs)", "Hello.  Hi"),
    ("这是一句台词（笑）", "这是一句台词"),
])
def test_hyphen_of_a_word_is_kept_in_the_dubbing_lines(line, expected):
    from core._8_2_dub_chunks import clean_line

    assert clean_line(line) == expected


# ------------------------------------------------------------------
# _10_gen_audio and edge_tts: durations and timestamps
# ------------------------------------------------------------------

def test_fractional_tts_durations(monkeypatch):
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'process_row', lambda row, tasks: (row['number'], 4.08))
    monkeypatch.setattr(audio, 'load_key', lambda key: 'edge_tts' if key == 'tts_method' else 2)
    tasks = pd.DataFrame({'number': range(7)})
    result = audio.generate_tts_audio(tasks)
    assert result['real_dur'].tolist() == [4.08] * 7


def test_edge_tts_uses_current_interpreter(monkeypatch, tmp_path):
    import sys
    from core.tts_backend import edge_tts as backend
    monkeypatch.setattr(backend, 'load_key', lambda key: {'voice':'en-US-JennyNeural'})
    calls = []
    monkeypatch.setattr(backend.subprocess, 'run', lambda cmd, **kwargs: calls.append(cmd))
    backend.edge_tts('hello', tmp_path / 'speech.mp3')
    assert calls[0][:3] == [sys.executable, '-m', 'edge_tts']


def test_numpy_timestamps_roundtrip(monkeypatch, tmp_path):
    import ast
    import numpy as np
    import pandas as pd
    from core import _10_gen_audio as audio
    monkeypatch.setattr(audio, 'load_key', lambda key: 1.2 if key.endswith('accept') else 1.0)
    monkeypatch.setattr(audio, 'adjust_audio_speed', lambda *args: None)
    monkeypatch.setattr(audio, 'get_audio_duration', lambda path: 0.5)
    tasks = pd.DataFrame({'number':[1,2], 'cut_off':[0,1], 'real_dur':[0.5,0.5], 'tol_dur':[1.0,1.0], 'tolerance':[0.0,0.0], 'gap':[np.float64(0.1),0.0], 'start_time':['00:00:00.000','00:00:01.000'], 'end_time':['00:00:01.000','00:00:02.000'], 'lines':[['hello'],['world']]})
    result = audio.merge_chunks(tasks)
    path = tmp_path / 'tasks.xlsx'
    result.to_excel(path, index=False)
    restored = pd.read_excel(path)
    for value in restored['new_sub_times']:
        assert isinstance(ast.literal_eval(value)[0][0], float)
