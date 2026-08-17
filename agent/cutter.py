"""
cutter.py — the agent's "external tool" for actually cutting a clip.

Cuts are frame-accurate (using the select/atrim filters keyed off the exact
frame numbers decided in decisions.py, not seek-to-nearest-keyframe), and
the encode is made bit-exact so that re-running the same cut on the same
source produces a byte-for-byte identical output file:
  - -fflags +bitexact / -flags:v +bitexact / -flags:a +bitexact strip
    encoder-version/build strings and timestamps from the stream headers.
  - -threads 1 removes multi-threaded encode nondeterminism.
  - -map_metadata -1 and a fixed creation_time strip container-level
    timestamps that would otherwise differ run to run.
"""
import subprocess


def cut_clip(source_video: str, start_frame: int, end_frame: int, fps: float, output_path: str) -> None:
    """
    Cuts frames [start_frame, end_frame) from source_video into output_path.
    end_frame is exclusive. Writes to output_path directly -- caller is
    responsible for writing to a temp path first and renaming atomically
    (see state.py / agent.py), this function itself is not atomic.
    """
    start_t = start_frame / fps
    end_t = end_frame / fps

    vf = f"select='between(n\\,{start_frame}\\,{end_frame - 1})',setpts=N/FRAME_RATE/TB"
    af = f"atrim=start={start_t:.6f}:end={end_t:.6f},asetpts=PTS-STARTPTS"

    cmd = [
        "ffmpeg", "-y",
        "-fflags", "+bitexact",
        "-i", source_video,
        "-vf", vf,
        "-af", af,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-r", str(fps),
        "-threads", "1",
        "-flags:v", "+bitexact",
        "-flags:a", "+bitexact",
        "-map_metadata", "-1",
        "-metadata", "creation_time=1970-01-01T00:00:00Z",
        "-movflags", "+faststart",
        "-f", "mp4",
        output_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed cutting {output_path}:\n{result.stderr[-3000:]}")
