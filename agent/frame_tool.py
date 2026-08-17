"""
frame_tool.py — the agent's "external tool" for fetching authoritative frame data.

The agent never trusts the transcript's declared fps blindly; it asks ffprobe
(an external process) for the ground-truth frame rate and frame count of the
actual video file, and validates that against the transcript before doing
anything else. This is the "validate timing consistency" tool call required
by the task.
"""
import json
import subprocess
from dataclasses import dataclass


@dataclass
class VideoFrameInfo:
    fps: float
    nb_frames: int
    duration: float
    width: int
    height: int


def probe_video(video_path: str) -> VideoFrameInfo:
    """Calls ffprobe (external tool) to get authoritative frame data."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=r_frame_rate,nb_frames,duration,width,height",
        "-of", "json",
        video_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)
    stream = data["streams"][0]

    num, den = stream["r_frame_rate"].split("/")
    fps = float(num) / float(den)

    nb_frames = stream.get("nb_frames")
    if nb_frames is None:
        # some containers don't store nb_frames; fall back to counting via -count_frames
        cmd2 = [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-count_frames", "-show_entries", "stream=nb_read_frames",
            "-of", "json", video_path,
        ]
        r2 = subprocess.run(cmd2, capture_output=True, text=True, check=True)
        nb_frames = json.loads(r2.stdout)["streams"][0]["nb_read_frames"]

    return VideoFrameInfo(
        fps=fps,
        nb_frames=int(nb_frames),
        duration=float(stream["duration"]),
        width=int(stream["width"]),
        height=int(stream["height"]),
    )


def validate_timing_consistency(video_info: VideoFrameInfo, transcript: dict) -> list[str]:
    """
    Cross-checks the transcript's declared fps and word timings against the
    real, ffprobe-reported video. Returns a list of warning/error strings
    (empty list = fully consistent). The agent treats a non-empty list of
    *errors* (prefixed "FATAL") as fatal; everything else is a non-fatal
    warning.

    IMPORTANT: the transcript's declared "fps" field is never used for any
    actual frame-boundary math -- agent.py always uses video_info.fps (the
    ffprobe-measured, ground-truth value) for that. So a *small* fps
    mismatch (e.g. a transcript that says 24 while the real file is the
    common NTSC rate 23.976) cannot cause wrong cuts -- it's just a sign the
    transcript's metadata is slightly stale, which is common when a video
    has been re-encoded/re-wrapped since the transcript was generated. Only
    a *large* mismatch (video is really a different frame rate entirely,
    e.g. someone pointed the tool at the wrong file) is treated as fatal.
    """
    problems = []
    declared_fps = transcript.get("fps")
    if declared_fps is not None and declared_fps > 0:
        rel_diff = abs(declared_fps - video_info.fps) / video_info.fps
        if rel_diff > 0.05:  # >5% off: likely the wrong file / genuinely different fps
            problems.append(
                f"FATAL: transcript declares fps={declared_fps} but video is "
                f"actually {video_info.fps:.3f} fps ({rel_diff*100:.1f}% off) -- "
                f"this looks like a mismatched video/transcript pair, not just "
                f"rounding. Double check --video and --transcript refer to the "
                f"same source."
            )
        elif abs(declared_fps - video_info.fps) > 1e-6:
            problems.append(
                f"NOTE: transcript declares fps={declared_fps} but video is "
                f"actually {video_info.fps:.3f} fps (small rounding difference, "
                f"e.g. 24 vs NTSC 23.976). Using the measured {video_info.fps:.3f} "
                f"fps for all frame math; this does not affect correctness."
            )

    last_word_end = max(w["end"] for w in transcript["words"])
    if last_word_end > video_info.duration + (1.0 / video_info.fps):
        problems.append(
            f"FATAL: last transcript word ends at {last_word_end:.3f}s, "
            f"past video duration {video_info.duration:.3f}s"
        )

    for i in range(1, len(transcript["words"])):
        prev_end = transcript["words"][i - 1]["end"]
        cur_start = transcript["words"][i]["start"]
        if cur_start < prev_end - 1e-6:
            problems.append(
                f"FATAL: word {i} ('{transcript['words'][i]['text']}') starts at "
                f"{cur_start:.3f}s, before previous word ends ({prev_end:.3f}s) -> "
                f"overlapping words in transcript"
            )

    return problems
