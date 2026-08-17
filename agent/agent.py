"""
agent.py — orchestrator.

Pipeline:
  1. Fetch frame data for the source video (external tool: ffprobe).
  2. Validate timing consistency between transcript and video.
  3. Resolve every word's frame span (DECISION 1: floor/ceil boundary rule).
  4. Walk the requested split points and apply DECISION 2 (merge/split).
  5. Build final, non-overlapping clip specs; compute content-addressed ids.
  6. For each clip: check ledger -> skip if already valid, else cut
     (external tool: ffmpeg) into a temp file and atomically publish it,
     then atomically record it in the ledger.
  7. Write the manifest (atomically, deterministically ordered/serialized).

Run this file twice on identical inputs and diff the output directory --
it will be byte-for-byte identical, and the second run will report every
clip as "already up to date" (a true no-op after the first run).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.frame_tool import probe_video, validate_timing_consistency
from agent.decisions import resolve_word_frame_span, decide_split
from agent.state import Ledger, sha256_file, sha256_bytes, clip_content_id, atomic_write_bytes, atomic_write_json
from agent.cutter import cut_clip


def build_clip_specs(transcript: dict, requests: dict, fps: float):
    """
    Applies DECISION 1 to every word, then walks requested split points
    applying DECISION 2 to decide the final, non-overlapping clip segments.
    Returns (clip_segments, decision_log) where clip_segments is a list of
    dicts: {start_word, end_word, start_frame, end_frame, words[]}.
    Pure function: no I/O, fully deterministic given (transcript, requests, fps).
    """
    words = transcript["words"]
    frame_spans = [resolve_word_frame_span(w, fps) for w in words]

    start_idx = requests["start_word_index"]
    global_end_idx = requests["end_word_index"]
    requested_ends = sorted(r["end_word_index"] for r in requests["requested_splits"])

    decision_log = []
    segments = []
    seg_start = start_idx

    for end_idx in requested_ends:
        if end_idx >= global_end_idx:
            continue
        decision = decide_split(words[end_idx], words[end_idx + 1])
        decision_log.append({
            "boundary_after_word_index": end_idx,
            "boundary_after_word": words[end_idx]["text"],
            "next_word": words[end_idx + 1]["text"],
            "honored": decision.honored,
            "gap_seconds": decision.gap_seconds,
            "has_punctuation": decision.has_punctuation,
            "reason": decision.reason,
        })
        if decision.honored:
            segments.append((seg_start, end_idx))
            seg_start = end_idx + 1
        # else: fall through, keep accumulating into the same open segment (merge)

    segments.append((seg_start, global_end_idx))

    clip_segments = []
    for s, e in segments:
        start_frame = frame_spans[s].start_frame
        end_frame = frame_spans[e].end_frame
        clip_segments.append({
            "start_word": s,
            "end_word": e,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "words": [w["text"] for w in words[s:e + 1]],
        })

    # Sanity: assert strictly increasing, non-overlapping frame ranges.
    for i in range(1, len(clip_segments)):
        assert clip_segments[i]["start_frame"] >= clip_segments[i - 1]["end_frame"], \
            "internal invariant violated: overlapping clip frame ranges"

    return clip_segments, decision_log


def run(video_path: str, transcript_path: str, requests_path: str, out_dir: str) -> dict:
    clips_dir = os.path.join(out_dir, "clips")
    state_dir = os.path.join(out_dir, "state")
    os.makedirs(clips_dir, exist_ok=True)
    os.makedirs(state_dir, exist_ok=True)

    with open(transcript_path) as f:
        transcript = json.load(f)
    with open(requests_path) as f:
        requests = json.load(f)

    # --- Step 1: external tool call, fetch authoritative frame data ---
    video_info = probe_video(video_path)

    # --- Step 2: external validation of timing consistency ---
    problems = validate_timing_consistency(video_info, transcript)
    fatal = [p for p in problems if p.startswith("FATAL")]
    if fatal:
        raise RuntimeError("Timing validation failed:\n" + "\n".join(fatal))

    video_hash = sha256_file(video_path)
    fps = video_info.fps

    # --- Steps 3-5: pure decision logic -> final clip specs ---
    clip_segments, decision_log = build_clip_specs(transcript, requests, fps)

    ledger = Ledger(os.path.join(state_dir, "ledger.json"))

    clip_results = []
    run_report = {"cut": [], "skipped_already_valid": [], "recovered": []}

    for seg in clip_segments:
        clip_id = clip_content_id(video_hash, fps, seg["start_frame"], seg["end_frame"])
        output_path = os.path.join(clips_dir, f"clip_{clip_id}.mp4")

        if ledger.is_valid(clip_id, output_path):
            run_report["skipped_already_valid"].append(clip_id)
        else:
            was_stale = ledger.get(clip_id) is not None
            tmp_path = output_path + f".tmp-{os.getpid()}"
            cut_clip(video_path, seg["start_frame"], seg["end_frame"], fps, tmp_path)
            os.replace(tmp_path, output_path)  # atomic publish
            ledger.record(clip_id, output_path, {
                "start_frame": seg["start_frame"],
                "end_frame": seg["end_frame"],
                "words": seg["words"],
            })
            (run_report["recovered"] if was_stale else run_report["cut"]).append(clip_id)

        clip_results.append({
            "clip_id": clip_id,
            "output_file": os.path.basename(output_path),
            "start_frame": seg["start_frame"],
            "end_frame": seg["end_frame"],
            "num_frames": seg["end_frame"] - seg["start_frame"],
            "start_time": round(seg["start_frame"] / fps, 6),
            "end_time": round(seg["end_frame"] / fps, 6),
            "words": seg["words"],
            "text": " ".join(seg["words"]),
            "sha256": sha256_file(output_path),
        })

    clip_results.sort(key=lambda c: c["clip_id"])  # deterministic order regardless of dict/walk order

    manifest = {
        "source_video": os.path.basename(video_path),
        "source_video_sha256": video_hash,
        "fps": fps,
        "num_clips": len(clip_results),
        "clips": clip_results,
        "decisions": decision_log,
        "validation_warnings": [p for p in problems if not p.startswith("FATAL")],
    }
    atomic_write_json(os.path.join(out_dir, "manifest.json"), manifest)

    return {"manifest": manifest, "run_report": run_report}


def main():
    ap = argparse.ArgumentParser(description="Idempotent word-boundary video clipper agent")
    ap.add_argument("--video", required=True)
    ap.add_argument("--transcript", required=True)
    ap.add_argument("--requests", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    result = run(args.video, args.transcript, args.requests, args.out)
    print(json.dumps(result["run_report"], indent=2))
    print(f"\n{result['manifest']['num_clips']} clips -> manifest at {args.out}/manifest.json")


if __name__ == "__main__":
    main()
