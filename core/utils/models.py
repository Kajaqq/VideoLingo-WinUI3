# ------------------------------------------
# 定义中间产出文件
# ------------------------------------------

_2_CLEANED_CHUNKS = "output/log/cleaned_chunks.xlsx"
_3_1_SPLIT_BY_NLP = "output/log/split_by_nlp.txt"
_3_2_SPLIT_BY_MEANING = "output/log/split_by_meaning.txt"
_4_1_TERMINOLOGY = "output/log/terminology.json"
_4_2_TRANSLATION = "output/log/translation_results.xlsx"
_5_SPLIT_SUB = "output/log/translation_results_for_subtitles.xlsx"
_5_REMERGED = "output/log/translation_results_remerged.xlsx"

_8_1_AUDIO_TASK = "output/audio/tts_tasks.xlsx"
_10_DUB_TRUNCATED = "output/log/dub_truncated.json"


# ------------------------------------------
# 定义音频文件
# ------------------------------------------
_OUTPUT_DIR = "output"
_AUDIO_DIR = "output/audio"
_RAW_AUDIO_FILE = "output/audio/raw.mp3"
_VOCAL_AUDIO_FILE = "output/audio/vocal.mp3"
# The audio stream of the input, copied without re-encoding (Matroska holds any codec)
_SOURCE_AUDIO_FILE = "output/audio/source_audio.mka"
_BACKGROUND_AUDIO_FILE = "output/audio/background.mp3"
_AUDIO_REFERS_DIR = "output/audio/refers"
_AUDIO_SEGS_DIR = "output/audio/segs"
_AUDIO_TMP_DIR = "output/audio/tmp"

# ------------------------------------------
# Done markers (written by the shared pipeline after a stage finishes
# cleanly; absence implies the stage did not complete).
# ------------------------------------------
_TEXT_DONE_MARKER = "output/.subtitle_done"
_AUDIO_DONE_MARKER = "output/.dubbing_done"

# ------------------------------------------
# The subtitle video: an MP4 (burned or soft subtitles) or an MKV (soft subtitles)
# ------------------------------------------
_SUB_VIDEO_MP4 = "output/output_sub.mp4"
_SUB_VIDEO_MKV = "output/output_sub.mkv"
_SUB_VIDEO_FILES = (_SUB_VIDEO_MP4, _SUB_VIDEO_MKV)

# ------------------------------------------
# 导出
# ------------------------------------------

__all__ = [
    "_2_CLEANED_CHUNKS",
    "_3_1_SPLIT_BY_NLP",
    "_3_2_SPLIT_BY_MEANING",
    "_4_1_TERMINOLOGY",
    "_4_2_TRANSLATION",
    "_5_SPLIT_SUB",
    "_5_REMERGED",
    "_8_1_AUDIO_TASK",
    "_10_DUB_TRUNCATED",
    "_OUTPUT_DIR",
    "_AUDIO_DIR",
    "_RAW_AUDIO_FILE",
    "_VOCAL_AUDIO_FILE",
    "_SOURCE_AUDIO_FILE",
    "_BACKGROUND_AUDIO_FILE",
    "_AUDIO_REFERS_DIR",
    "_AUDIO_SEGS_DIR",
    "_AUDIO_TMP_DIR",
    "_TEXT_DONE_MARKER",
    "_AUDIO_DONE_MARKER",
    "_SUB_VIDEO_MP4",
    "_SUB_VIDEO_MKV",
    "_SUB_VIDEO_FILES",
]
