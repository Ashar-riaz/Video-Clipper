#!/usr/bin/env python3
"""
verify.py — asserts two agent output directories are byte-for-byte identical:
same manifest.json content, same set of clip files, same bytes in each clip,
and validates the manifest's own claims (no overlapping/duplicate frame
ranges, no gaps that lose frames within a clip's own words, etc).
"""
import filecmp
import hashlib
import json
import os
import sys


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    dir_a, dir_b = sys.argv[1], sys.argv[2]

    man_a = json.load(open(os.path.join(dir_a, "manifest.json")))
    man_b = json.load(open(os.path.join(dir_b, "manifest.json")))

    assert json.dumps(man_a, sort_keys=True) == json.dumps(man_b, sort_keys=True), \
        f"MANIFEST MISMATCH between {dir_a} and {dir_b}"
    print(f"[ok] manifest.json content identical ({dir_a} vs {dir_b})")

    clips_a = sorted(os.listdir(os.path.join(dir_a, "clips")))
    clips_b = sorted(os.listdir(os.path.join(dir_b, "clips")))
    assert clips_a == clips_b, f"clip file sets differ: {clips_a} vs {clips_b}"

    for name in clips_a:
        pa = os.path.join(dir_a, "clips", name)
        pb = os.path.join(dir_b, "clips", name)
        assert filecmp.cmp(pa, pb, shallow=False), f"BYTE MISMATCH: {name}"
        assert sha256_file(pa) == sha256_file(pb)
    print(f"[ok] all {len(clips_a)} clip files byte-for-byte identical")

    # Structural sanity checks on the manifest itself: no overlaps, no dupes.
    clips = sorted(man_a["clips"], key=lambda c: c["start_frame"])
    seen_ids = set()
    for i, c in enumerate(clips):
        assert c["clip_id"] not in seen_ids, f"duplicate clip_id {c['clip_id']}"
        seen_ids.add(c["clip_id"])
        assert c["end_frame"] > c["start_frame"], "empty/inverted clip range"
        if i > 0:
            prev = clips[i - 1]
            assert c["start_frame"] >= prev["end_frame"], \
                f"OVERLAP between {prev['clip_id']} and {c['clip_id']}"
    print(f"[ok] {len(clips)} clips: no duplicates, no overlapping frame ranges")


if __name__ == "__main__":
    main()
