"""
Generates the demo source material:

- demo/source_video.mp4
- demo/transcript.json
- demo/clip_requests.json

The video, transcript, and clip requests are all created from the same SCRIPT
list so they always stay consistent with each other.
"""

import json
import subprocess
import sys
from pathlib import Path


FPS = 24

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
OUT_DIR = BASE_DIR / "demo"
OUT_DIR.mkdir(parents=True, exist_ok=True)

SOURCE_VIDEO = OUT_DIR / "source_video.mp4"
TRANSCRIPT_FILE = OUT_DIR / "transcript.json"
REQUESTS_FILE = OUT_DIR / "clip_requests.json"


# ---------------------------------------------------------------------------
# Font
# ---------------------------------------------------------------------------

def get_font_file():
    """
    Return a font file that FFmpeg drawtext can use.

    Windows:
        Uses Arial if available.

    Linux/macOS:
        Tries some common font locations.
    """

    candidates = []

    if sys.platform.startswith("win"):
        candidates = [
            Path(r"C:\Windows\Fonts\arial.ttf"),
            Path(r"C:\Windows\Fonts\calibri.ttf"),
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
        ]

    elif sys.platform == "darwin":
        candidates = [
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
            Path("/System/Library/Fonts/Supplemental/Verdana.ttf"),
        ]

    else:
        candidates = [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf"),
        ]

    for font in candidates:
        if font.exists():
            return font

    raise FileNotFoundError(
        "No usable font file was found.\n"
        "Please install Arial, DejaVu Sans, Liberation Sans, or another TTF font."
    )


FONT_FILE = get_font_file()


# ---------------------------------------------------------------------------
# Demo Script
# ---------------------------------------------------------------------------

# Format:
# (word, duration, gap_after)
#
# duration  = how long the word lasts
# gap_after = silence after the word
#
# Some timestamps deliberately do not match frame boundaries exactly.
SCRIPT = [
    # Sentence 1
    # Long pause + punctuation -> SPLIT
    ("The",        0.21, 0.05),
    ("quick",      0.24, 0.05),
    ("brown",      0.23, 0.05),
    ("fox",        0.19, 0.05),
    ("jumps",      0.27, 0.05),
    ("over",       0.22, 0.05),
    ("the",        0.15, 0.05),
    ("lazy",       0.24, 0.05),
    ("dog.",       0.26, 0.42),

    # Sentence 2
    # Short pause + no punctuation -> MERGE
    ("Meanwhile",  0.31, 0.06),
    ("the",        0.13, 0.05),
    ("cat",        0.22, 0.06),
    ("sleeps",     0.29, 0.05),
    ("peacefully", 0.37, 0.05),
    ("in",         0.13, 0.04),
    ("the",        0.12, 0.04),
    ("warm",       0.23, 0.05),
    ("sun.",       0.24, 0.47),

    # Sentence 3
    # Long pause + no punctuation -> SPLIT
    ("Suddenly",   0.33, 0.06),
    ("a",          0.10, 0.04),
    ("loud",       0.22, 0.05),
    ("noise",      0.27, 0.51),
    ("startled",   0.30, 0.05),
    ("everyone",   0.32, 0.05),
    ("in",         0.12, 0.04),
    ("the",        0.11, 0.04),
    ("room.",      0.28, 0.20),
]


# ---------------------------------------------------------------------------
# Build word timestamps
# ---------------------------------------------------------------------------

def build_words():
    words = []

    current_time = 0.30

    for text, duration, gap_after in SCRIPT:
        start = round(current_time, 6)
        end = round(current_time + duration, 6)

        words.append(
            {
                "text": text,
                "start": start,
                "end": end,
            }
        )

        current_time = end + gap_after

    total_duration = round(current_time + 0.30, 6)

    return words, total_duration


# ---------------------------------------------------------------------------
# Word lookup
# ---------------------------------------------------------------------------

def find_word_index(words, word_text, occurrence=1):
    seen = 0

    for index, word in enumerate(words):
        if word["text"] == word_text:
            seen += 1

            if seen == occurrence:
                return index

    raise ValueError(f"Word not found: {word_text}")


# ---------------------------------------------------------------------------
# Transcript
# ---------------------------------------------------------------------------

def create_transcript(words):
    transcript = {
        "fps": FPS,
        "words": words,
    }

    with open(TRANSCRIPT_FILE, "w", encoding="utf-8") as file:
        json.dump(transcript, file, indent=2)

    return transcript


# ---------------------------------------------------------------------------
# Clip requests
# ---------------------------------------------------------------------------

def create_clip_requests(words):
    requests = [
        {
            "id": "req-1",
            "end_word_index": find_word_index(words, "dog."),
            "note": "sentence end, long pause -> expect SPLIT",
        },
        {
            "id": "req-2",
            "end_word_index": find_word_index(words, "cat"),
            "note": "mid-sentence, fast pace, no punctuation -> expect MERGE",
        },
        {
            "id": "req-3",
            "end_word_index": find_word_index(words, "sun."),
            "note": "sentence end, long pause -> expect SPLIT",
        },
        {
            "id": "req-4",
            "end_word_index": find_word_index(words, "noise"),
            "note": "no punctuation but long pause -> expect SPLIT",
        },
    ]

    clip_request_data = {
        "start_word_index": 0,
        "end_word_index": len(words) - 1,
        "requested_splits": requests,
    }

    with open(REQUESTS_FILE, "w", encoding="utf-8") as file:
        json.dump(clip_request_data, file, indent=2)


# ---------------------------------------------------------------------------
# FFmpeg font path
# ---------------------------------------------------------------------------

def ffmpeg_font_path():
    """
    Convert a normal system path into a format FFmpeg drawtext accepts.
    """

    font_path = str(FONT_FILE).replace("\\", "/")

    # FFmpeg filter syntax treats ":" specially.
    # Example:
    # C:/Windows/Fonts/arial.ttf
    # becomes
    # C\\:/Windows/Fonts/arial.ttf
    font_path = font_path.replace(":", r"\:")

    return font_path


# ---------------------------------------------------------------------------
# Build drawtext filters
# ---------------------------------------------------------------------------

def build_video_filters(words):
    drawtext_parts = []

    font_path = ffmpeg_font_path()

    for word in words:
        safe_text = (
            word["text"]
            .replace("\\", "\\\\")
            .replace("'", r"\'")
            .replace(":", r"\:")
        )

        drawtext_parts.append(
            f"drawtext="
            f"fontfile='{font_path}':"
            f"text='{safe_text}':"
            f"fontcolor=white:"
            f"fontsize=64:"
            f"x=(w-text_w)/2:"
            f"y=(h-text_h)/2:"
            f"box=1:"
            f"boxcolor=black@0.6:"
            f"boxborderw=12:"
            f"enable='between(t,{word['start']},{word['end']})'"
        )

    frame_counter = (
        f"drawtext="
        f"fontfile='{font_path}':"
        f"text='frame %{{n}}':"
        f"fontcolor=yellow:"
        f"fontsize=28:"
        f"x=20:"
        f"y=20"
    )

    return frame_counter, drawtext_parts


# ---------------------------------------------------------------------------
# Create demo video
# ---------------------------------------------------------------------------

def create_demo_video(words, total_duration):
    frame_counter, drawtext_parts = build_video_filters(words)

    word_time_ranges = []

    for word in words:
        word_time_ranges.append(
            f"between(t,{word['start']},{word['end']})"
        )

    enable_expression = "+".join(word_time_ranges)

    filter_complex = (
        f"[0:v]"
        f"{frame_counter},"
        f"{','.join(drawtext_parts)}"
        f"[v];"
        f"[1:a]"
        f"volume=0:"
        f"enable='not(({enable_expression}))'"
        f"[a]"
    )

    cmd = [
        "ffmpeg",
        "-y",

        "-f",
        "lavfi",
        "-i",
        (
            f"color="
            f"size=640x360:"
            f"rate={FPS}:"
            f"color=0x223355:"
            f"duration={total_duration:.3f}"
        ),

        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={total_duration:.3f}",

        "-filter_complex",
        filter_complex,

        "-map",
        "[v]",

        "-map",
        "[a]",

        "-c:v",
        "libx264",

        "-preset",
        "veryfast",

        "-crf",
        "20",

        "-pix_fmt",
        "yuv420p",

        "-c:a",
        "aac",

        "-b:a",
        "96k",

        "-r",
        str(FPS),

        "-map_metadata",
        "-1",

        str(SOURCE_VIDEO),
    ]

    print("\nCreating demo video...")
    print(f"Font: {FONT_FILE}")
    print(f"Output: {SOURCE_VIDEO}")

    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
        )

    except FileNotFoundError:
        print("\nERROR: FFmpeg was not found.")
        print("Install FFmpeg and make sure it is available in PATH.")
        raise

    except subprocess.CalledProcessError as error:
        print("\nERROR: FFmpeg failed.")

        if error.stderr:
            print("\nFFmpeg output:")
            print(error.stderr)

        raise


# ---------------------------------------------------------------------------
# Get actual FPS
# ---------------------------------------------------------------------------

def get_actual_fps():
    try:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=r_frame_rate",
                "-of",
                "csv=p=0",
                str(SOURCE_VIDEO),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    except FileNotFoundError:
        print("\nERROR: FFprobe was not found.")
        print("FFprobe normally comes with FFmpeg.")
        raise

    except subprocess.CalledProcessError as error:
        print("\nERROR: FFprobe failed.")

        if error.stderr:
            print(error.stderr)

        raise

    fps_value = probe.stdout.strip()

    numerator, denominator = fps_value.split("/")

    return float(numerator) / float(denominator)


# ---------------------------------------------------------------------------
# Update transcript FPS
# ---------------------------------------------------------------------------

def update_transcript_fps(transcript):
    actual_fps = get_actual_fps()

    if abs(actual_fps - FPS) > 1e-6:
        print(
            f"\nNOTE: Requested {FPS} FPS, "
            f"but FFmpeg created {actual_fps:.4f} FPS."
        )

    transcript["fps"] = actual_fps

    with open(TRANSCRIPT_FILE, "w", encoding="utf-8") as file:
        json.dump(transcript, file, indent=2)

    return actual_fps


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 60)
    print("Generating Video Clipper Demo")
    print("=" * 60)

    words, total_duration = build_words()

    print(f"\nWords: {len(words)}")
    print(f"Duration: {total_duration:.3f} seconds")
    print(f"Output directory: {OUT_DIR}")
    print(f"Font file: {FONT_FILE}")

    transcript = create_transcript(words)

    create_clip_requests(words)

    create_demo_video(
        words,
        total_duration,
    )

    actual_fps = update_transcript_fps(transcript)

    print("\n" + "=" * 60)
    print("Demo generated successfully")
    print("=" * 60)

    print("\nVideo:")
    print(SOURCE_VIDEO)

    print("\nTranscript:")
    print(TRANSCRIPT_FILE)

    print("\nClip requests:")
    print(REQUESTS_FILE)

    print(f"\nActual FPS: {actual_fps:.4f}")
    print(f"Total words: {len(words)}")
    print(f"Duration: {total_duration:.3f}s")


if __name__ == "__main__":
    main()