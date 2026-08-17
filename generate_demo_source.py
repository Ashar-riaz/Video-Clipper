"""
Generates the demo source material:
  - demo/source_video.mp4   (24fps burned-in captions + audible tone per word)
  - demo/transcript.json    (word-level timestamps, deliberately NOT frame-aligned)
  - demo/clip_requests.json (requested word-boundary cut points for the agent)

Everything is derived from one WORDS list so the video, audio, and transcript
are guaranteed to agree with each other.
"""
import json
import subprocess
import os

FPS = 24
OUT_DIR = "/home/claude/video_clipper/demo"
os.makedirs(OUT_DIR, exist_ok=True)

# (word, duration) — durations vary to simulate pace changes within a sentence.
# gap_after = silence in seconds following this word before the next one starts.
# Durations/gaps use odd fractions on purpose so word boundaries do NOT line up
# with the 1/24s frame grid (frame duration = 0.041666...7s).
SCRIPT = [
    # Sentence 1 — normal pace, ends with '.', normal pause -> should SPLIT
    ("The",       0.21, 0.05),
    ("quick",     0.24, 0.05),
    ("brown",     0.23, 0.05),
    ("fox",       0.19, 0.05),
    ("jumps",     0.27, 0.05),
    ("over",      0.22, 0.05),
    ("the",       0.15, 0.05),
    ("lazy",      0.24, 0.05),
    ("dog.",      0.26, 0.42),   # <- long pause + punctuation -> SPLIT here (req #1)

    # Sentence 2 — "cat" -> "sleeps" is FAST with NO punctuation -> requested
    # split here should be REJECTED (merged) by the agent.
    ("Meanwhile", 0.31, 0.06),
    ("the",       0.13, 0.05),
    ("cat",       0.22, 0.06),   # <- short gap, no punctuation -> merge override (req #2)
    ("sleeps",    0.29, 0.05),
    ("peacefully",0.37, 0.05),
    ("in",        0.13, 0.04),
    ("the",       0.12, 0.04),
    ("warm",      0.23, 0.05),
    ("sun.",      0.24, 0.47),   # <- long pause + punctuation -> SPLIT here (req #3)

    # Sentence 3 — "noise" -> "startled" has a long pause but NO punctuation.
    # Pause duration alone should trigger a SPLIT (tests the pause-only path).
    ("Suddenly",  0.33, 0.06),
    ("a",         0.10, 0.04),
    ("loud",      0.22, 0.05),
    ("noise",     0.27, 0.51),   # <- long pause, no punctuation -> SPLIT here (req #4)
    ("startled",  0.30, 0.05),
    ("everyone",  0.32, 0.05),
    ("in",        0.12, 0.04),
    ("the",       0.11, 0.04),
    ("room.",     0.28, 0.20),
]

def build_words():
    words = []
    t = 0.30  # small leading offset before speech starts
    for text, dur, gap in SCRIPT:
        start = round(t, 6)
        end = round(t + dur, 6)
        words.append({"text": text, "start": start, "end": end})
        t = end + gap
    return words, round(t + 0.3, 6)  # total duration w/ trailing pad

def main():
    words, total_dur = build_words()

    transcript = {"fps": FPS, "words": words}
    with open(f"{OUT_DIR}/transcript.json", "w") as f:
        json.dump(transcript, f, indent=2)

    # ---- Requested cut points (word index = end of clip segment at that word) ----
    def idx_of(word_text, occurrence=1):
        seen = 0
        for i, w in enumerate(words):
            if w["text"] == word_text:
                seen += 1
                if seen == occurrence:
                    return i
        raise ValueError(word_text)

    requests = [
        {"id": "req-1", "end_word_index": idx_of("dog."),   "note": "sentence end, long pause -> expect SPLIT"},
        {"id": "req-2", "end_word_index": idx_of("cat"),    "note": "mid-sentence, fast pace, no punctuation -> expect MERGE (override)"},
        {"id": "req-3", "end_word_index": idx_of("sun."),   "note": "sentence end, long pause -> expect SPLIT"},
        {"id": "req-4", "end_word_index": idx_of("noise"),  "note": "no punctuation but long pause -> expect SPLIT"},
    ]
    with open(f"{OUT_DIR}/clip_requests.json", "w") as f:
        json.dump({"start_word_index": 0, "end_word_index": len(words) - 1,
                    "requested_splits": requests}, f, indent=2)

    # ---- Build ffmpeg drawtext + volume filter graph from the same words list ----
    drawtext_parts = []
    for w in words:
        safe = w["text"].replace("'", r"\'").replace(":", r"\:")
        drawtext_parts.append(
            f"drawtext=text='{safe}':fontcolor=white:fontsize=64:"
            f"x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.6:boxborderw=12:"
            f"enable='between(t,{w['start']},{w['end']})'"
        )
    frame_counter = "drawtext=text='frame %{n}':fontcolor=yellow:fontsize=28:x=20:y=20"
    vfilter = "color=size=640x360:rate=24:color=0x223355:duration=%.3f[bg];[bg]%s,%s[v]" % (
        total_dur, frame_counter, ",".join(drawtext_parts)
    )

    # audio: a tone that is only "on" during word spans (0 elsewhere), built with volume enable
    vol_parts = []
    for w in words:
        vol_parts.append(f"between(t,{w['start']},{w['end']})")
    enable_expr = "+".join(vol_parts)  # sum of booleans (0/1) -> >0 while any word active
    afilter = (
        f"sine=frequency=440:duration={total_dur:.3f}[tone];"
        f"[tone]volume=0:enable='not(({enable_expr}))'[a]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=size=640x360:rate={FPS}:color=0x223355:duration={total_dur:.3f}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={total_dur:.3f}",
        "-filter_complex",
        f"[0:v]{frame_counter},{','.join(drawtext_parts)}[v];"
        f"[1:a]volume=0:enable='not(({enable_expr}))'[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-r", str(FPS),
        "-map_metadata", "-1",
        f"{OUT_DIR}/source_video.mp4",
    ]
    subprocess.run(cmd, check=True, capture_output=True)

    # Probe the ACTUAL resulting fps (some ffmpeg builds/platforms round a
    # requested "-r 24" to the nearest standard rate, e.g. NTSC 23.976) and
    # rewrite transcript.json with the true measured value, so the demo is
    # guaranteed self-consistent regardless of the local ffmpeg build.
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0",
         f"{OUT_DIR}/source_video.mp4"],
        check=True, capture_output=True, text=True,
    )
    num, den = probe.stdout.strip().split("/")
    actual_fps = float(num) / float(den)
    if abs(actual_fps - FPS) > 1e-6:
        print(f"NOTE: requested {FPS}fps, ffmpeg actually produced {actual_fps:.4f}fps "
              f"-- writing measured value into transcript.json")
    transcript["fps"] = actual_fps
    with open(f"{OUT_DIR}/transcript.json", "w") as f:
        json.dump(transcript, f, indent=2)

    print(f"Generated {total_dur:.3f}s source video, {len(words)} words.")

if __name__ == "__main__":
    main()
