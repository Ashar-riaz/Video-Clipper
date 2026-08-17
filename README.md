# Word-Boundary Video Clipper Agent

An agent that takes a video + a word-level timestamped transcript, decides
where to actually cut, and produces frame-accurate clips plus a manifest —
**idempotently**: run it as many times as you want, on however-corrupted a
state directory, and you get the same clips back, byte for byte, with no
duplicates, no lost frames, and no overlaps.

```
video_clipper/
├── agent/
│   ├── frame_tool.py   # external tool #1: ffprobe — fetch + validate frame data
│   ├── decisions.py    # the two documented decision points (pure functions)
│   ├── cutter.py        # external tool #2: ffmpeg — deterministic frame-accurate cut
│   ├── state.py         # the idempotency mechanism: content-addressed ledger, atomic writes
│   └── agent.py          # orchestrator
├── generate_demo_source.py   # builds the demo video/transcript from one source of truth
├── run_demo.sh                # one-command demo + idempotency proof (~4s)
├── verify.py                  # diffs two run outputs, asserts no overlaps/dupes
└── demo/
    ├── source_video.mp4      # generated 24fps clip with burned-in captions + tone audio
    ├── transcript.json       # word-level timestamps (deliberately not frame-aligned)
    ├── clip_requests.json    # requested cut points
    └── runA/                 # agent output: clips/, manifest.json, state/ledger.json
```

## Run it

```bash
bash run_demo.sh
```

This regenerates the demo source, runs the agent twice into separate
directories, proves the outputs are byte-identical, re-runs it a third time
in place to show a true no-op, then deliberately corrupts two of the four
output clips (truncates one, deletes another) and reruns to prove recovery
— all in well under a minute. Final output lives in `demo/runA/`.

To run the agent directly on your own inputs:

```bash
python3 agent/agent.py --video VIDEO.mp4 --transcript transcript.json \
    --requests clip_requests.json --out OUTPUT_DIR
```

`transcript.json`: `{"fps": 24, "words": [{"text": "The", "start": 0.29, "end": 0.50}, ...]}`
`clip_requests.json`: `{"start_word_index": 0, "end_word_index": N, "requested_splits": [{"end_word_index": 8}, ...]}` — each entry asks the agent to consider cutting right after that word.

## The two decisions

### Decision 1 — resolving timing ambiguity at word boundaries
`agent/decisions.py::resolve_word_frame_span`

A word's start/end timestamp almost never lands exactly on a frame boundary
(frame duration = 1/fps s). Two obvious options are "round to nearest frame"
or "always floor." Both can **truncate the word's own audio** — nearest-frame
rounding can round a start time forward past the true onset, or an end time
backward before the true offset.

**Chosen rule:** `start_frame = floor(start * fps)`, `end_frame = ceil(end * fps)`.
This guarantees every clip fully contains the audio of the words assigned to
it. The cost is up to `1/fps` seconds of extra silence padding on each edge
in the worst case — a cosmetic, fully recoverable artifact. Truncated speech
is not recoverable. For a tool whose explicit requirement is "no lost
segments," padding is the acceptable failure mode and truncation is not.

### Decision 2 — merge vs. split on punctuation / pause duration
`agent/decisions.py::decide_split`

At each requested cut point, the agent looks at the word before and the word
after: the pause between them (`gap`) and whether the first word ends in
sentence-ending punctuation (`. ! ?`).

**Chosen rule:** honor the split if **either** `gap >= 0.35s` **or**
punctuation is present; otherwise override the request into a merge.

Punctuation is the strongest signal of an intended clause boundary, but
transcripts (especially ASR output) don't always carry reliable punctuation,
so pause duration is used as an independent fallback — a long enough silence
is itself evidence of a natural break even with no punctuation. Requiring
*either* signal means the agent only rejects a user's requested cut when
speech is **both** fast **and** grammatically mid-clause, i.e. only when
honoring it would almost certainly produce a jarring, half-sentence clip.

The demo transcript exercises all three paths explicitly:
| boundary requested after | gap | punctuation | decision |
|---|---|---|---|
| "dog." | 0.42s | yes | **split** (both agree) |
| "cat" | 0.06s | no | **merge override** (fast, mid-clause) |
| "sun." | 0.47s | yes | **split** (both agree) |
| "noise" | 0.51s | no | **split** (pause alone is enough) |

Result: 4 requested split points collapse to **4 final clips** (not 5),
because the "cat" split gets merged back into its sentence. This is visible
in `manifest.json`'s `"decisions"` array and in the run log's printed
merge-override reason string.

## The idempotency mechanism

This was the actual hard part, so here's the full design, not just the
summary in the code comments.

**1. Content-addressed clip IDs, not sequence numbers.**
Every resolved clip's id is `sha256(video_sha256 : fps : start_frame :
end_frame)[:16]`. It depends only on *what the clip is*, never on run order,
wall-clock time, or a counter. Two independent runs on the same inputs
always compute the same ids for the same clips, so there's no way for them
to disagree about identity — which is what "no duplicates across runs"
actually requires.

**2. A ledger, not a log.**
`state/ledger.json` is a dict keyed by `clip_id → {sha256, output_file,
start_frame, end_frame, words, status}`. It's read fully at the start of
every run and is the single source of truth for "has this clip already been
produced correctly." It's a snapshot that gets atomically replaced, never an
append-only log the agent has to replay/reconcile.

**3. Verify, don't trust.**
A ledger entry alone is *not* sufficient to skip work. `Ledger.is_valid()`
re-checks, against the filesystem, that the clip's output file exists at the
path the *current* run computes for it, and that its sha256 matches what's
recorded. This is what makes recovery from partial or corrupted runs safe:
if a previous run crashed mid-encode, or a file got truncated, deleted, or
the whole output directory got copied/moved, the agent detects the mismatch
and re-cuts *only* that clip — everything else is left untouched. This is
demonstrated in step 6 of `run_demo.sh`: one clip is truncated, another
deleted, and the recovery run reports exactly `"recovered": [those two
clip_ids]` while the other two are `"skipped_already_valid"`.

(Note: the ledger deliberately stores only the output *filename*, not a
full path — an earlier version stored the full path and had a real bug
where copying/relocating an output directory made `is_valid` check a
stale path. Paths are always resolved against the *current* run's clips
directory.)

**4. Atomic writes, everywhere.**
Every artifact the agent produces — clip `.mp4` files, `ledger.json`,
`manifest.json` — is written to a temp file in the same directory and
published with `os.replace()`, which is atomic on POSIX filesystems. A
process killed at any point leaves either the untouched old state or the
fully-written new state, never a half-written file a future run could
mistake for valid output.

**5. No overlaps/duplicates by construction, not by post-hoc dedup.**
Clip frame spans come from pure functions over a strictly increasing word
sequence: each final segment is `[frame_spans[s].start_frame,
frame_spans[e].end_frame)` for disjoint `(s, e)` ranges walked in word
order, and the merge decision concatenates adjacent segments rather than
ever producing two overlapping ones. `agent.py` asserts this invariant
(`start_frame >= previous end_frame`) before ever cutting anything, and
`verify.py` independently re-checks it from the manifest.

**6. Bit-exact encodes for byte-identical output.**
`agent/cutter.py` uses `-fflags +bitexact -flags:v +bitexact -flags:a
+bitexact` (strips encoder version/build strings and timestamps from stream
headers), `-threads 1` (removes multi-threaded encode nondeterminism), and
`-map_metadata -1` plus a fixed `-metadata creation_time` (strips
container-level timestamps). Without these, two ffmpeg runs on identical
input can produce functionally-identical but byte-different files; with
them, they're byte-for-byte identical, verified in the demo via `sha256sum`
and `cmp`.

## External tool calls

- **`agent/frame_tool.py`** calls `ffprobe` to fetch ground-truth fps/frame
  count/duration from the actual video file (never trusts the transcript's
  declared fps blindly), and cross-validates it against the transcript
  (fatal on fps mismatch, out-of-bounds timestamps, or overlapping words in
  the transcript itself).
- **`agent/cutter.py`** calls `ffmpeg` to perform the actual frame-accurate
  cut, using `select`/`atrim` filters keyed to exact frame numbers (not
  seek-to-nearest-keyframe).

## Known limitations

- The merge/split and boundary-resolution policies are simple, tunable
  constants (`PAUSE_SPLIT_THRESHOLD_S = 0.35s`), not learned — appropriate
  for a deterministic, auditable agent, but a real deployment would want
  these configurable per-transcript-source (ASR punctuation quality varies).
- `cut_clip` re-encodes every clip (needed for genuine frame accuracy);
  for very long source videos this is slower than stream-copy at keyframes.
  Not an issue at the demo's scale (sub-second per clip).
