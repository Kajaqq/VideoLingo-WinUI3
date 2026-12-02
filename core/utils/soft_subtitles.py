"""Soft subtitles: SRT files muxed into the video as subtitle tracks, the picture copied as it is.

A player shows one subtitle track at a time and the viewer can switch or hide it. Unlike burning
(subtitle_style.py, typeset.py) nothing is encoded again, so this takes seconds instead of minutes.
"""
import os

from .config_utils import load_key_or
from .subtitle_style import get_shown_kinds

# The subtitle codec of each container: MP4 only holds 3GPP timed text, Matroska holds SRT as it is
SUBTITLE_CODECS = {"mp4": "mov_text", "mkv": "srt"}

BILINGUAL_TITLE = "Bilingual"
SOURCE_TITLE = "Original"


def subtitle_tracks(video, source_srt, translation_srt, bilingual_srt=None):
    """(srt file, title) of every track, the default one first.

    `video` is `subtitle` or `dubbed`, whose setting chooses bilingual, translation or source.
    Bilingual puts the file with both lines of each cue first, so the default track looks like
    the burned video, and the single languages after it.
    """
    translation_title = str(load_key_or("target_language", "Translation") or "Translation")
    tracks = {"source": (source_srt, SOURCE_TITLE), "translation": (translation_srt, translation_title)}
    kinds = get_shown_kinds(video, source_srt)
    if len(kinds) == 1:
        return [tracks[kinds[0]]]
    shown = [tracks["translation"], tracks["source"]]
    if bilingual_srt and os.path.exists(bilingual_srt):
        shown.insert(0, (bilingual_srt, BILINGUAL_TITLE))
    return shown


def subtitle_inputs(tracks):
    """The `-i` arguments of the SRT files."""
    args = []
    for srt, _ in tracks:
        args += ["-i", srt]
    return args


def subtitle_outputs(tracks, first_input, container):
    """`-map`, codec and metadata arguments of the tracks, whose files are inputs `first_input`, `first_input + 1`..."""
    args = []
    for index in range(len(tracks)):
        args += ["-map", f"{first_input + index}:0"]
    args += ["-c:s", SUBTITLE_CODECS[container]]
    for index, (_, title) in enumerate(tracks):
        args += [f"-metadata:s:s:{index}", f"title={title}",
                 f"-disposition:s:{index}", "default" if index == 0 else "0"]
        if container == "mp4":  # MP4 players show the handler name as the name of the track
            args += [f"-metadata:s:s:{index}", f"handler_name={title}"]
    return args
