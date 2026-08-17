"""
decisions.py — the two documented decision points the agent makes.

Both functions are PURE (no I/O, no randomness, no wall-clock reads), which
is what makes the whole pipeline idempotent: given the same transcript and
the same parameters, they always resolve to the same frame numbers and the
same merge/split choices, on this run or any future run.
"""
import math
from dataclasses import dataclass

# Tunable policy constants (documented in README).
PAUSE_SPLIT_THRESHOLD_S = 0.35      # gap >= this is "long enough" to justify a cut
SENTENCE_END_PUNCTUATION = (".", "!", "?")


@dataclass
class BoundaryFrames:
    start_frame: int
    end_frame: int  # exclusive, i.e. clip = frames[start_frame:end_frame]


def resolve_word_frame_span(word: dict, fps: float) -> BoundaryFrames:
    """
    DECISION 1 — Resolving timing ambiguity at word boundaries.

    A word's start/end timestamps almost never land exactly on a frame
    boundary (frame duration = 1/fps seconds). The agent must pick integer
    frame numbers.

    Rule chosen: FLOOR the start time, CEIL the end time.

        start_frame = floor(start * fps)
        end_frame   = ceil(end * fps)      (exclusive upper bound)

    Justification: the two naive alternatives are rounding to the *nearest*
    frame, or truncating both ends to the same direction. Nearest-frame
    rounding can round a start time *forward*, past the true onset of the
    word, silently clipping off the first few milliseconds of audio -- and
    can round an end time *backward*, clipping the tail. For a tool whose
    whole job is "don't lose or duplicate content," truncating speech is the
    one failure mode we refuse to accept, even at the cost of a fraction of
    a frame of extra silence/padding on each edge. Floor(start)/ceil(end)
    guarantees every clip fully contains the audio for the words assigned to
    it -- it can only ever add up to (1/fps - epsilon) seconds of padding on
    each side, never subtract. Padding is a cosmetic, recoverable artifact;
    truncated speech is silent data loss.
    """
    start_frame = math.floor(word["start"] * fps)
    end_frame = math.ceil(word["end"] * fps)
    return BoundaryFrames(start_frame=start_frame, end_frame=end_frame)


@dataclass
class SplitDecision:
    honored: bool
    reason: str
    gap_seconds: float
    has_punctuation: bool


def decide_split(word_before: dict, word_after: dict) -> SplitDecision:
    """
    DECISION 2 — Merge or split at a requested boundary.

    Given a user-requested cut point that falls between `word_before` and
    `word_after`, decide whether to actually honor it as a hard cut, or to
    override the request and merge the two sides into a single clip.

    Rule chosen: honor the split if EITHER signal says "natural break":
        - the inter-word pause >= PAUSE_SPLIT_THRESHOLD_S, OR
        - word_before ends with sentence-ending punctuation (. ! ?)
    Otherwise, override to a merge.

    Justification: punctuation is the strongest available signal of an
    author-intended clause/sentence boundary, but transcripts don't always
    carry reliable punctuation (ASR output, casual captions, etc.), so pause
    duration is used as an independent fallback signal -- a sufficiently
    long silence is itself evidence of a natural break even with no
    punctuation (e.g. a speaker pausing for effect). Requiring EITHER
    signal (rather than both) means the agent only *rejects* a user's
    requested cut when speech is both fast-paced AND grammatically
    mid-clause -- i.e. only when cutting there would very likely produce an
    unnatural, jarring clip boundary.
    """
    gap = round(word_after["start"] - word_before["end"], 6)
    has_punct = word_before["text"].rstrip().endswith(SENTENCE_END_PUNCTUATION)
    honored = has_punct or gap >= PAUSE_SPLIT_THRESHOLD_S

    if honored and has_punct and gap >= PAUSE_SPLIT_THRESHOLD_S:
        reason = f"split: punctuation AND pause ({gap:.3f}s) both indicate a natural break"
    elif honored and has_punct:
        reason = f"split: sentence-ending punctuation after '{word_before['text']}' (gap only {gap:.3f}s)"
    elif honored:
        reason = f"split: pause of {gap:.3f}s >= threshold {PAUSE_SPLIT_THRESHOLD_S}s, despite no punctuation"
    else:
        reason = (f"merge override: gap only {gap:.3f}s (< {PAUSE_SPLIT_THRESHOLD_S}s) and "
                  f"no sentence-ending punctuation after '{word_before['text']}' -- "
                  f"cutting here would split a fast, mid-clause phrase")

    return SplitDecision(honored=honored, reason=reason, gap_seconds=gap, has_punctuation=has_punct)
