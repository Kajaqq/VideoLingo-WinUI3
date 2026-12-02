import os, subprocess, time
from core._1_ytdlp import find_video_files
import cv2
import numpy as np
from core.utils import *
from core.utils.models import _SUB_VIDEO_MP4, _SUB_VIDEO_MKV, _SUB_VIDEO_FILES
from core.utils.subtitle_style import get_subtitle_filter_candidates, get_video_output
from core.utils.soft_subtitles import subtitle_tracks, subtitle_inputs, subtitle_outputs

OUTPUT_DIR = "output"
OUTPUT_VIDEO = _SUB_VIDEO_MP4
SUB_VIDEOS = {"mp4": _SUB_VIDEO_MP4, "mkv": _SUB_VIDEO_MKV}
SRC_SRT = f"{OUTPUT_DIR}/src.srt"
TRANS_SRT = f"{OUTPUT_DIR}/trans.srt"
BILINGUAL_SRT = f"{OUTPUT_DIR}/src_trans.srt"
    
def check_gpu_available():
    try:
        result = subprocess.run(['ffmpeg', '-encoders'], capture_output=True, text=True)
        return 'h264_nvenc' in result.stdout
    except:
        return False

def _remove_sub_videos(keep=None):
    """A subtitle video of an earlier run in the other container would be taken for this one."""
    for path in _SUB_VIDEO_FILES:
        if path != keep and os.path.exists(path):
            os.remove(path)

def _run_ffmpeg(cmd):
    """Run ffmpeg; returns whether it succeeded. Stop kills it."""
    process = subprocess.Popen(cmd)
    try:
        process.wait()
    except BaseException:
        if process.poll() is None:
            process.kill()
        raise
    return process.returncode == 0

def mux_soft_subtitles(video_file, container):
    """Mux the subtitles as tracks into an MP4 or MKV; the video and audio streams are copied."""
    tracks = subtitle_tracks("subtitle", SRC_SRT, TRANS_SRT, BILINGUAL_SRT)
    # Copy everything; an audio codec MP4 can not hold is made AAC; a stream it can not hold at all goes into MKV
    attempts = [(container, ['-c:a', 'copy'])]
    if container == "mp4":
        attempts += [("mp4", ['-c:a', 'aac', '-b:a', '192k']), ("mkv", ['-c:a', 'copy'])]
    rprint(f"🎬 Adding {len(tracks)} subtitle track(s) to the video ({container.upper()}, no re-encoding)...")
    start_time = time.time()
    for attempt, (target, audio_args) in enumerate(attempts):
        output = SUB_VIDEOS[target]
        _remove_sub_videos()
        cmd = ['ffmpeg', '-hide_banner', '-nostdin', '-y', '-i', video_file, *subtitle_inputs(tracks),
               '-map', '0:v:0', '-map', '0:a?', '-c:v', 'copy', *audio_args,
               *subtitle_outputs(tracks, 1, target)]
        if target == "mp4":
            cmd += ['-movflags', '+faststart']
        cmd.append(output)
        if _run_ffmpeg(cmd):
            rprint(f"\n✅ Done! {output} written in {time.time() - start_time:.2f} seconds")
            return output
        check_cancel()
        if attempt + 1 < len(attempts):
            if attempts[attempt + 1][0] != target:
                rprint("[yellow]⚠️ The video stream can not be stored in MP4 without re-encoding, writing an MKV instead...[/yellow]")
            else:
                rprint("[yellow]⚠️ The audio stream can not be copied into MP4, converting the audio to AAC...[/yellow]")
    _remove_sub_videos()
    raise subprocess.CalledProcessError(1, cmd)

def merge_subtitles_to_video():
    from core._1_ytdlp import is_audio_only_input
    if is_audio_only_input():
        rprint("[bold green]🎵 Audio-only input: skipping video merge. Subtitle files are ready in the `output` directory.[/bold green]")
        return

    video_file = find_video_files()
    os.makedirs(os.path.dirname(OUTPUT_VIDEO), exist_ok=True)

    if not load_key("burn_subtitles"):
        rprint("[bold yellow]Warning: A 0-second black video will be generated as a placeholder as the subtitle video is turned off.[/bold yellow]")
        _remove_sub_videos(keep=OUTPUT_VIDEO)

        # Create a black frame
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(OUTPUT_VIDEO, fourcc, 1, (1920, 1080))
        out.write(frame)
        out.release()

        rprint("[bold green]Placeholder video has been generated.[/bold green]")
        return

    if not os.path.exists(SRC_SRT) or not os.path.exists(TRANS_SRT):
        rprint("Subtitle files not found in the 'output' directory.")
        exit(1)

    video_output = get_video_output()
    if video_output != "burn":
        mux_soft_subtitles(video_file, video_output)
        return
    _remove_sub_videos(keep=OUTPUT_VIDEO)

    video = cv2.VideoCapture(video_file)
    TARGET_WIDTH = int(video.get(cv2.CAP_PROP_FRAME_WIDTH))
    TARGET_HEIGHT = int(video.get(cv2.CAP_PROP_FRAME_HEIGHT))
    video.release()
    rprint(f"[bold green]Video resolution: {TARGET_WIDTH}x{TARGET_HEIGHT}[/bold green]")
    ffmpeg_gpu = load_key("ffmpeg_gpu")
    if ffmpeg_gpu:
        rprint("[bold green]will use GPU acceleration.[/bold green]")

    # The built-in typesetting first; the plain subtitles filter if this ffmpeg can not burn it
    subtitle_filters = get_subtitle_filter_candidates('subtitle', SRC_SRT, TRANS_SRT, TARGET_WIDTH, TARGET_HEIGHT)
    for attempt, subtitle_filter in enumerate(subtitle_filters):
        ffmpeg_cmd = [
            'ffmpeg', '-i', video_file,
            '-vf', (
                f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease,"
                f"pad={TARGET_WIDTH}:{TARGET_HEIGHT}:(ow-iw)/2:(oh-ih)/2,"
                f"{subtitle_filter}"
            ).encode('utf-8'),
        ]
        if ffmpeg_gpu:
            ffmpeg_cmd.extend(['-c:v', 'h264_nvenc'])
        ffmpeg_cmd.extend(['-y', OUTPUT_VIDEO])

        rprint("🎬 Start merging subtitles to video...")
        start_time = time.time()
        process = subprocess.Popen(ffmpeg_cmd)

        try:
            process.wait()
            if process.returncode == 0:
                rprint(f"\n✅ Done! Time taken: {time.time() - start_time:.2f} seconds")
                return
            raise subprocess.CalledProcessError(process.returncode, ffmpeg_cmd)
        except subprocess.CalledProcessError as e:
            check_cancel()
            if attempt + 1 < len(subtitle_filters):
                rprint("[yellow]⚠️ Burning the typeset subtitles failed, trying the plain subtitles filter...[/yellow]")
                continue
            rprint(f"\n❌ Error occurred: {e}")
            raise
        except BaseException as e:
            rprint(f"\n❌ Error occurred: {e}")
            if process.poll() is None:
                process.kill()
            raise

if __name__ == "__main__":
    merge_subtitles_to_video()
