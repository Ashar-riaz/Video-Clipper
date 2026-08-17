"""
state.py — the idempotency mechanism.

Design summary (see README for the full write-up):

1. CONTENT-ADDRESSED CLIP IDS.
   Every resolved clip's id is a hash of its *content* (video hash, fps,
   start_frame, end_frame) -- never a sequential counter and never a run
   timestamp. Running the agent again on the same inputs recomputes the
   exact same ids in the exact same order. There is no way for two runs to
   disagree about "what clip #2 is."

2. A LEDGER, NOT A LOG.
   state/ledger.json is a dict keyed by clip_id -> {sha256, start_frame,
   end_frame, output_path, status}. It is read at the start of every run and
   is the single source of truth for "has this clip already been produced
   correctly." It is never appended to blindly -- it's a snapshot, rebuilt
   and atomically replaced each run.

3. VERIFY, DON'T TRUST.
   A ledger entry alone is not enough to skip work. Before skipping a clip
   the agent re-checks that the output file (a) exists and (b) hashes to the
   sha256 recorded in the ledger. This is what makes recovery from partial
   runs safe: if a previous run crashed mid-write (e.g. ffmpeg killed
   halfway through encoding clip 3), the ledger for clip 3 either was never
   written (atomic rename never happened) or the file on disk won't match a
   stale hash -- either way the agent detects it and safely re-cuts *only*
   that clip, leaving already-correct clips untouched.

4. ATOMIC WRITES EVERYWHERE.
   Every file this agent produces (clip mp4s, the ledger, the manifest) is
   written to a temp path in the same directory and then moved into place
   with os.replace(), which is atomic on POSIX filesystems. A process killed
   at any point either leaves the old file untouched or the fully-written
   new file -- never a half-written one that a future run could mistake for
   real output.

5. NO DUPLICATES / NO OVERLAPS BY CONSTRUCTION.
   Because clip frame spans are computed once from the transcript via pure
   functions (decisions.py) and clips are cut on non-overlapping
   [start_frame, end_frame) ranges over a strictly increasing word sequence,
   two different requested boundaries can never produce two clips that
   share a frame, and the merge decision guarantees adjacent segments that
   *do* get merged are concatenated into one clip rather than two
   overlapping ones. The ledger prevents them from ever being *cut twice*.
"""
import hashlib
import json
import os
import tempfile


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clip_content_id(video_hash: str, fps: float, start_frame: int, end_frame: int) -> str:
    """Deterministic id derived purely from clip content, not run order/time."""
    key = f"{video_hash}:{fps:.6f}:{start_frame}:{end_frame}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def atomic_write_bytes(path: str, data: bytes) -> None:
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def atomic_write_json(path: str, obj) -> None:
    # sort_keys + fixed separators => byte-identical output for identical data,
    # which is required for the "byte-for-byte identical manifest" guarantee.
    data = json.dumps(obj, indent=2, sort_keys=True).encode("utf-8")
    atomic_write_bytes(path, data)


class Ledger:
    """Loads/saves state/ledger.json; the idempotency source of truth."""

    def __init__(self, path: str):
        self.path = path
        self.entries: dict[str, dict] = {}
        if os.path.exists(path):
            with open(path) as f:
                self.entries = json.load(f)

    def get(self, clip_id: str) -> dict | None:
        return self.entries.get(clip_id)

    def is_valid(self, clip_id: str, resolved_path: str) -> bool:
        """
        Verify (not just trust) that a ledger entry's output still matches on
        disk, at `resolved_path` -- the path the *current* run computes for
        this clip_id, not whatever path a stale/relocated ledger might carry.
        This keeps the ledger correct even if the whole output directory is
        copied or moved: the ledger is keyed by content-derived clip_id and
        stores only the output *filename*, never an absolute/relative
        location baked in from a previous run.
        """
        entry = self.entries.get(clip_id)
        if entry is None or entry.get("status") != "complete":
            return False
        if not os.path.exists(resolved_path):
            return False
        return sha256_file(resolved_path) == entry.get("sha256")

    def record(self, clip_id: str, output_path: str, extra: dict) -> None:
        self.entries[clip_id] = {
            "status": "complete",
            "output_file": os.path.basename(output_path),
            "sha256": sha256_file(output_path),
            **extra,
        }
        self.save()

    def save(self) -> None:
        atomic_write_json(self.path, self.entries)
