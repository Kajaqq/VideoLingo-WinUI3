"""Contracts at the Azure MAI transport and response boundary."""

import base64
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from core.asr_backend import audio_preprocess, mai_asr
from core.utils import config_utils


RESPONSE = {
    "phrases": [{
        "text": "Hello world.", "locale": "en-US",
        "words": [
            {"text": "Hello", "offsetMilliseconds": 200, "durationMilliseconds": 300},
            {"text": "world.", "offsetMilliseconds": 600, "durationMilliseconds": 400},
        ],
    }],
}


class MaiAsrTests(unittest.TestCase):
    def test_word_timestamps_and_language_survive_conversion(self):
        converted = mai_asr.mai2whisper(RESPONSE, offset=30)
        self.assertEqual(converted["language"], "en")
        self.assertEqual(
            [(word["word"], word["start"], word["end"])
             for word in converted["segments"][0]["words"]],
            [("Hello", 30.2, 30.5), ("world.", 30.6, 31.0)],
        )

    def test_definition_requests_clean_word_timestamps(self):
        definition = mai_asr.request_definition("auto")
        self.assertNotIn("locales", definition)
        self.assertEqual(definition["enhancedMode"], {
            "enabled": True,
            "model": "MAI-Transcribe-2",
            "modelOptions": {"timestamps": "word", "transcribeStyle": "clean"},
        })
        self.assertEqual(mai_asr.request_definition("ja")["locales"], ["ja"])

    def test_resource_endpoint_cannot_send_audio_and_key_to_another_host(self):
        self.assertEqual(
            mai_asr.transcription_url("https://example.cognitiveservices.azure.com/"),
            "https://example.cognitiveservices.azure.com/speechtotext/transcriptions:transcribe?api-version=2025-10-15",
        )
        for endpoint in ("https://example.com", "https://example.cognitiveservices.azure.com.evil.test",
                         "https://example.cognitiveservices.azure.com/path"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                mai_asr.transcription_url(endpoint)

    def test_legacy_config_detects_region_and_retries_transient_errors(self):
        class Reply:
            def __init__(self, status, body=None):
                self.status_code = status
                self.ok = status == 200
                self.text = "unavailable" if status != 200 else ""
                self.body = body

            def json(self):
                return self.body

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            config.write_text("whisper:\n  language: en\n  mai_api_key: test-key\n", encoding="utf-8")
            responses = [requests.ConnectionError("dropped"), Reply(503), Reply(200, RESPONSE)]
            with patch.object(config_utils, "CONFIG_PATH", str(config)), patch.object(
                mai_asr, "detect_region", return_value="westus2"
            ), patch.object(mai_asr, "audio_slice_wav", return_value=b"RIFF"), patch.object(
                mai_asr, "check_cancel"
            ), patch.object(mai_asr.time, "sleep"), patch.object(
                mai_asr.requests, "post", side_effect=responses
            ) as post:
                converted = mai_asr.transcribe_audio_mai("raw", "vocal", 30, 35)
            self.assertEqual(converted["segments"][0]["words"][0]["start"], 30.2)
            self.assertEqual(config_utils.yaml.load(config.read_text())["whisper"]["mai_region"], "westus2")
            self.assertEqual(post.call_count, 3)
            self.assertTrue(all("westus2.api.cognitive.microsoft.com" in call.args[0]
                                for call in post.call_args_list))
            submitted = json.loads(post.call_args.kwargs["files"]["definition"][1])
            self.assertEqual(submitted["locales"], ["en"])

    def test_openrouter_key_uses_its_endpoint_and_preserves_word_timing(self):
        class Reply:
            ok = True
            status_code = 200

            def json(self):
                return {
                    "text": "Hello world.", "language": "en", "words": [
                        {"word": "Hello", "start": 0.2, "end": 0.5},
                        {"word": "world.", "start": 0.6, "end": 1.0},
                    ],
                }

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            config.write_text(
                "whisper:\n  mai_provider: openrouter\n  mai_openrouter_api_key: test-openrouter-key\n  language: auto\n",
                encoding="utf-8",
            )
            with patch.object(config_utils, "CONFIG_PATH", str(config)), patch.object(
                mai_asr, "audio_codec", return_value="opus"
            ), patch.object(
                mai_asr, "audio_slice_copy", return_value=b"OggS"
            ) as copy, patch.object(
                mai_asr, "check_cancel"
            ), patch.object(mai_asr.requests, "post", return_value=Reply()) as post:
                converted = mai_asr.transcribe_audio_mai("raw", "vocal", 30, 35)

        copy.assert_called_once_with("vocal", "ogg", 30, 35, "copy")
        self.assertEqual(post.call_args.args[0], mai_asr.OPENROUTER_URL)
        options = post.call_args.kwargs
        self.assertEqual(options["headers"]["Authorization"], "Bearer test-openrouter-key")
        self.assertEqual(options["json"]["model"], "microsoft/mai-transcribe-2")
        self.assertEqual(base64.b64decode(options["json"]["input_audio"]["data"]), b"OggS")
        self.assertEqual(options["json"]["input_audio"]["format"], "ogg")
        self.assertEqual(options["json"]["timestamp_granularities"], ["word"])
        self.assertEqual(options["json"]["response_format"], "verbose_json")
        self.assertNotIn("language", options["json"])
        self.assertEqual(converted["language"], "en")
        self.assertEqual(converted["segments"][0]["words"][0]["start"], 30.2)

    def test_openrouter_text_without_word_timing_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "without word timestamps"):
            mai_asr.openrouter2whisper({"text": "Hello", "words": []})

    def test_openrouter_audio_copies_accepted_codecs_and_encodes_the_rest_to_opus(self):
        cases = [
            ("mp3", b"ID3", ("ID3", "mp3")),
            ("opus", b"OggS", ("OggS", "ogg")),
            ("pcm_s16le", b"RIFF", ("RIFF", "wav")),
            ("aac", None, ("OPUS", "ogg")),  # rejected by MAI-Transcribe, see OPENROUTER_COPY_FORMATS
            ("alac", None, ("OPUS", "ogg")),  # not accepted by OpenRouter
            (None, None, ("OPUS", "ogg")),  # no audio codec found
        ]
        for codec, copied, expected in cases:
            with self.subTest(codec=codec), patch.object(mai_asr, "audio_codec", return_value=codec), \
                    patch.object(mai_asr, "audio_slice_copy", return_value=copied), \
                    patch.object(mai_asr, "audio_slice_opus", return_value=b"OPUS"):
                audio, audio_format = mai_asr.openrouter_audio("input.mkv", 0, 120)
                self.assertEqual((audio.decode(), audio_format), expected)

    def test_openrouter_audio_falls_back_to_opus_when_the_copy_is_too_large_or_fails(self):
        failure = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"broken")
        for copy in ({"return_value": b"x" * (mai_asr.OPENROUTER_MAX_COPY_BYTES + 1)}, {"side_effect": failure}):
            with self.subTest(copy=list(copy)), patch.object(mai_asr, "audio_codec", return_value="flac"), \
                    patch.object(mai_asr, "audio_slice_copy", **copy), \
                    patch.object(mai_asr, "audio_slice_opus", return_value=b"OPUS"):
                self.assertEqual(mai_asr.openrouter_audio("input.flac", 0, 120), (b"OPUS", "ogg"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg and ffprobe")
class OpenRouterAudioWithFfmpegTests(unittest.TestCase):
    """Real ffmpeg: the codec of the input decides whether its audio is copied or encoded."""

    def make(self, directory, name, *codec):
        path = Path(directory) / name
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                        *codec, str(path)], check=True)
        return str(path)

    def test_mp3_is_copied_and_aac_is_encoded_to_opus_both_cut_to_the_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, codec, expected in (("input.mp3", "libmp3lame", "mp3"), ("input.m4a", "aac", "ogg")):
                with self.subTest(codec=codec):
                    source = self.make(directory, name, "-c:a", codec)
                    audio, audio_format = mai_asr.openrouter_audio(source, 1.0, 3.0)
                    self.assertEqual(audio_format, expected)
                    sliced = Path(directory) / f"slice.{expected}"
                    sliced.write_bytes(audio)
                    self.assertAlmostEqual(audio_preprocess.get_audio_duration(str(sliced)), 2.0, delta=0.1)

    def test_opus_of_a_video_is_cut_at_the_interval_not_at_a_video_keyframe(self):
        if not audio_preprocess._has_libopus():
            self.skipTest("needs ffmpeg with libopus")
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "video.mp4"
            # One video keyframe, at 0: a copy straight from the video would start there
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=8", "-f", "lavfi",
                            "-i", "color=s=64x64:d=8", "-c:a", "libopus", "-c:v", "mpeg4", "-g", "1000",
                            "-shortest", str(video)], check=True)
            source = audio_preprocess.extract_audio_stream(video, str(Path(directory) / "audio" / "source.mka"))
            audio, audio_format = mai_asr.openrouter_audio(source, 2.0, 5.0)
            self.assertEqual((audio[:4], audio_format), (b"OggS", "ogg"))
            sliced = Path(directory) / "slice.ogg"
            sliced.write_bytes(audio)
            decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", str(sliced), "-f", "s16le", "-ac", "1",
                                      "-ar", "48000", "-"], check=True, capture_output=True).stdout
            self.assertAlmostEqual(len(decoded) / 96000, 3.0, delta=0.1)

    def test_every_slice_opens_in_libsndfile_like_mai_transcribe_reads_it(self):
        # MAI-Transcribe answered `invalid_audio` with libsndfile's messages ("Format not
        # recognised", "file is malformed") for the slices it could not read
        try:
            import soundfile
        except ImportError:
            self.skipTest("needs soundfile")
        import io
        sources = [("input.m4a", "-c:a", "aac"), ("input.mp3", "-c:a", "libmp3lame"),
                   ("input.flac", "-c:a", "flac"), ("input.wav", "-c:a", "pcm_s16le")]
        if audio_preprocess._has_libopus():
            sources.append(("input.webm", "-c:a", "libopus"))
        with tempfile.TemporaryDirectory() as directory:
            for name, *codec in sources:
                source = audio_preprocess.extract_audio_stream(
                    self.make(directory, name, *codec), str(Path(directory) / f"{name}.mka"))
                for start in (0, 1.3):
                    with self.subTest(source=name, start=start):
                        audio, _ = mai_asr.openrouter_audio(source, start, start + 3)
                        data, rate = soundfile.read(io.BytesIO(audio))
                        self.assertAlmostEqual(len(data) / rate, 3.0, delta=0.1)

    def test_wav_is_copied_and_alac_is_encoded_to_opus(self):
        with tempfile.TemporaryDirectory() as directory:
            wav = self.make(directory, "input.wav", "-c:a", "pcm_s16le")
            audio, audio_format = mai_asr.openrouter_audio(wav, 0, 2)
            self.assertEqual((audio[:4], audio_format), (b"RIFF", "wav"))
            alac = self.make(directory, "input_alac.m4a", "-c:a", "alac")
            audio, audio_format = mai_asr.openrouter_audio(alac, 0, 2)
            self.assertEqual((audio[:4], audio_format), (b"OggS", "ogg"))


if __name__ == "__main__":
    unittest.main()
