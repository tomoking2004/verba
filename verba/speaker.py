"""The speaker of an utterance, checked against the levels of the two tracks.

The model is given both tracks, but it does not reliably tell which of them a voice is in: in a
real recording of an hour where only the other side spoke, heard through loudspeakers, it gave
196 of 454 utterances to me, whole segments at a time. It may also write the other side's words
twice, once from each track. The tracks themselves tell. The other side's voice reaches the
microphone only as an echo, at a steady fraction of its level in the system track (about 3.4% in
that recording), and my voice is in the microphone alone.

So an utterance is the other side's only where their track sounds through it. In a recording of
my voice alone, spoken low (a few times the microphone's noise, under QUIET most of the
time), with a short sound from the PC about every 39 s, the model gave 4 utterances in
another language to the other side while their track was silent, and one more, which coincided
with a sound, was taken for an echo of it.
"""

from __future__ import annotations

import numpy as np

from .audio import BLOCK, QUIET, envelope
from .config import SAMPLE_RATE, SPEAKER_ME, SPEAKER_OTHER
from .echo import comparable, strip_echo

BLOCKS_PER_SECOND = SAMPLE_RATE // BLOCK
PAD = 0.3  # Seconds added on each side of an utterance: the model's times are off by about this much.
# The other side's sound needed to measure the echo: this many blocks (5 s), and this share of the
# segment. With less, nothing is taken for an echo. Short sounds add up over a long segment without
# a voice among them: in the recording of my voice alone they were 6.9 s, 2% of it, and in the
# other recording, the other side sounded through over 80% of every segment.
MIN_ACTIVE = 50
MIN_ACTIVE_SHARE = 0.05
OTHER_SILENT = 0.1  # The other side is silent when its track is active in less than this share of an utterance.
# How loud the microphone may be, relative to what the echo and its own noise would give, and still
# hold nothing but the echo. In the recording above, where it held nothing else, the ratio had
# a median of 0.98, a 95th percentile of 2.4 and a 99th of 4.0.
ECHO_MARGIN = 4.0
MIC_SPEAKS = 0.5  # I am speaking when the microphone is active in this share of an utterance.
# A low voice is under QUIET most of the time, but stands out of the microphone's own noise: in
# the recording of my voice alone, every utterance was over 2.3 times the noise, and in the
# other recording, the microphone was at most 0.93 times it wherever the other side was silent.
MIC_OVER_NOISE = 2.0
NOISE_MIN = QUIET / 10  # The least noise assumed, so that a microphone with none does not make anything a voice.
# With too little of the other side's sound to measure the echo, an utterance is theirs only
# when their track sounds through this share of it (the median in the other recording was 0.88).
OTHER_HOLDS = 0.5
COPY_WINDOW = 1.0  # Seconds by which the two copies of the same words may be apart.
COPY_MATCH = 0.8  # How much of the text must match to count as the same words (as echo_threshold in config.py).


def check(utterances: list[dict], mic: np.ndarray, system: np.ndarray) -> list[dict]:
    """Return the utterances of a segment, each with the speaker the two tracks point to.

    start and end are seconds within the segment. The model's speaker is kept wherever the
    levels do not tell: both sides speak at once, or neither track is clearly active.
    An utterance given to me that the microphone holds only as the echo of the other side is
    theirs; when the model also wrote it from their track, it is a copy and is dropped.
    An utterance their track does not sound through is mine, when the microphone holds a voice.
    Applied to the first recording above, this left 2 of the 196 and changed no utterance
    wrongly; applied to the second, cut into two segments or kept as one, it gave all 32
    utterances to me.
    """
    m, y = envelope(mic), envelope(system)
    if not len(m):
        return utterances
    active = y > QUIET
    # How much of the other side's level arrives in the microphone, and the microphone's own noise.
    measured = active.sum() >= max(MIN_ACTIVE, MIN_ACTIVE_SHARE * len(y))
    gain = float(np.median(m[active] / y[active])) if measured else 0.0
    floor = float(np.percentile(m, 10))
    theirs = [u for u in utterances if u["speaker"] == SPEAKER_OTHER]
    checked = []
    for u in utterances:
        a = min(max(int((u["start"] - PAD) * BLOCKS_PER_SECOND), 0), len(m) - 1)
        b = min(max(int(np.ceil((u["end"] + PAD) * BLOCKS_PER_SECOND)), a + 1), len(m))
        other = float(active[a:b].mean())
        level = float(m[a:b].mean())
        excess = level / (gain * float(y[a:b].mean()) + floor + 1e-9)
        voiced = (float((m[a:b] > QUIET).mean()) >= MIC_SPEAKS
                  or level >= MIC_OVER_NOISE * max(floor, NOISE_MIN))
        speaker = u["speaker"]
        if measured and other >= OTHER_SILENT and excess < ECHO_MARGIN:
            if speaker == SPEAKER_ME and _copied(u, theirs):
                continue
            speaker = SPEAKER_OTHER  # The microphone holds no more than the echo.
        elif other < (OTHER_SILENT if measured else OTHER_HOLDS) and voiced:
            speaker = SPEAKER_ME  # Their track does not sound through it and the microphone does.
        checked.append({**u, "speaker": speaker})
    return checked


def _copied(u: dict, theirs: list[dict]) -> bool:
    """Whether the other side's utterances about the same time hold most of u's words.

    What is left over is the words the two copies spell differently (fillers and the like).
    """
    near = [o for o in theirs if o["end"] >= u["start"] - COPY_WINDOW and o["start"] <= u["end"] + COPY_WINDOW]
    words = comparable(u["text"])[0]
    if not near or not words:
        return False
    if any(comparable(o["text"])[0] == words for o in near):  # Short words, too short for strip_echo
        return True
    rest = comparable(strip_echo(u["text"], "".join(o["text"] for o in near), COPY_MATCH))[0]
    return len(rest) * 2 < len(words)
