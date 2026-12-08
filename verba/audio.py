"""Simultaneous recording of the microphone (me) and the system audio (the other side).

The two inputs are aligned in time and written, as they come, to a stereo Opus file
(left = me, right = the other side). Along the way "segments" are cut at a pause in speech
after the target length, and handed to a callback. A recording that is not transcribed while it
goes on is only written: its file is cut by split() once it has ended.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypeVar

import numpy as np
import soundcard as sc
import soundfile as sf

from .config import SAMPLE_RATE

log = logging.getLogger(__name__)
T = TypeVar("T")

BLOCK = SAMPLE_RATE // 10  # Read every 0.1 s.
MAX_SKEW = SAMPLE_RATE // 2  # When one input lags by more than 0.5 s, pad it with silence to align.
QUIET_TAIL = int(SAMPLE_RATE * 0.4)  # This much quiet counts as a pause in speech.
OVERRUN = 20  # Seconds past the target length after which a cut is forced, pause or not
MIN_TAIL = SAMPLE_RATE // 2  # A segment shorter than this (the remainder at the end of a recording) cannot hold speech.
QUIET = 0.006  # An RMS level below this is not speech.
# Up to this length (seconds) a piece is sent lossless: a live segment with its overrun, and the
# quarter second a step of the aligner may add. Longer pieces are sent as Vorbis. Measured on a real
# recording, 10 minutes of one track are 2.6 to 3.1 MB as Vorbis and 8.5 to 11 MB as FLAC, so two
# FLAC tracks would not fit in the 20 MB a request may carry.
LOSSLESS_SECONDS = 210
# Seconds after the start by which some audio is expected from each input. Opening a device can take a
# minute or two when the Windows audio service hangs; until then its track gets nothing.
STALL_SECONDS = 6.0
GAP_SECONDS = 3.0  # Seconds without a block, once an input has handed some over, after which it counts as waiting again
# Seconds of exact digital silence from the microphone after which it is told of. A microphone hears some
# noise even in a quiet room; nothing at all comes from a device the audio service has stopped feeding.
SILENT_SECONDS = 10.0
REOPEN_DELAYS = (1, 2, 5, 10)  # Seconds between attempts to open a lost input again; the last one repeats
# Seconds a call into the Windows audio service may take before it is given up: listing the devices, and
# finding the two a recording opens. The service can hang, and its calls then never return.
LIST_TIMEOUT = 5.0
OPEN_TIMEOUT = 15.0

SegmentCallback = Callable[[float, float, np.ndarray, np.ndarray], None]
# Called with the recorded time (seconds) at which the audio starts, and the audio of each track that is not muted.
AudioCallback = Callable[[float, dict[str, np.ndarray]], None]


class Hung(Exception):
    """A call into the Windows audio service did not return in time."""


# Calls into the audio service go one at a time (bounded()). While one that was given up has still not
# returned, the service is taken to be hanging, and later calls are given up at once.
_call_slot = threading.Lock()
_call_state = threading.Lock()
_call_hung = threading.Event()


def bounded(call: Callable[[], T], timeout: float) -> T:
    """Run call on a thread of its own and return what it returns, or raise what it raises.

    Raise Hung if it has not returned after timeout seconds, or at once while an earlier call that was
    given up is still running. The thread of a call given up is left to end whenever the call returns.
    """
    if _call_hung.is_set():
        raise Hung
    deadline = time.monotonic() + timeout
    if not _call_slot.acquire(timeout=timeout):
        raise Hung
    outcome: dict = {}
    done = threading.Event()

    def run() -> None:
        try:
            outcome["value"] = call()
        except BaseException as exc:  # noqa: BLE001  Handed to the caller
            outcome["error"] = exc
        finally:
            with _call_state:
                done.set()
                if _call_hung.is_set():
                    log.info("a call into the audio service returned after being given up")
                _call_hung.clear()
            _call_slot.release()

    threading.Thread(target=run, name="audio-call", daemon=True).start()
    if not done.wait(max(0.0, deadline - time.monotonic())):
        with _call_state:
            if not done.is_set():
                _call_hung.set()
                log.warning("a call into the audio service has not returned in %.0f s", timeout)
                raise Hung
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def list_devices() -> dict:
    """Return the microphones and output devices to offer as choices. Raise Hung if the audio service does not answer."""
    return bounded(_list_devices, LIST_TIMEOUT)


def _list_devices() -> dict:
    def entry(dev):
        return {"id": str(dev.id), "name": str(dev.name)}

    try:
        default_mic = str(sc.default_microphone().id)
    except Exception:  # noqa: BLE001
        default_mic = None
    try:
        default_speaker = str(sc.default_speaker().id)
    except Exception:  # noqa: BLE001
        default_speaker = None
    return {
        "mics": [entry(d) for d in sc.all_microphones(include_loopback=False)],
        "speakers": [entry(d) for d in sc.all_speakers()],
        "default_mic": default_mic,
        "default_speaker": default_speaker,
    }


@dataclass
class Devices:
    """The two devices a recording opens, as resolve() found them, with their names.

    mic_id and speaker_id are what each is found by again when it is lost while recording: the id of the
    device chosen, or None if it was Windows' default (chosen, or taken because the one chosen was missing).
    """

    mic: object
    loopback: object
    names: dict
    mic_id: str | None
    speaker_id: str | None


def resolve(mic_id: str | None, speaker_id: str | None) -> Devices:
    """Find the microphone and the loopback of the output device to record, falling back on Windows' defaults.

    Raise Hung if the audio service does not answer in OPEN_TIMEOUT, and what it raises if it cannot find them.
    """
    def find() -> Devices:
        mic = _find_mic(mic_id)
        mic_found = mic_id if mic is not None else None
        mic = mic or sc.default_microphone()
        loopback = _find_loopback(speaker_id)
        speaker_found = speaker_id if loopback is not None else None
        loopback = loopback or _find_loopback(None)
        return Devices(mic, loopback, {"mic": str(mic.name), "speaker": str(loopback.name)}, mic_found, speaker_found)

    return bounded(find, OPEN_TIMEOUT)


def _find_mic(device_id: str | None):
    """Return the microphone of device_id (None if there is none such), or Windows' default if device_id is None."""
    if not device_id:
        return sc.default_microphone()
    return next((d for d in sc.all_microphones(include_loopback=False) if str(d.id) == device_id), None)


def _find_loopback(speaker_id: str | None):
    """Return the loopback of the output device speaker_id (None if there is none such), or of Windows' default."""
    if speaker_id:
        speaker = next((s for s in sc.all_speakers() if str(s.id) == speaker_id), None)
        if speaker is None:
            return None
    else:
        speaker = sc.default_speaker()
    return sc.get_microphone(id=str(speaker.id), include_loopback=True)


def _found(device) -> tuple[object, str]:
    """Return a device found again for an input that lost it, with its name. Raise LookupError if it is not there."""
    if device is None:
        raise LookupError("the device is not connected")
    return device, str(device.name)


def encode(samples: np.ndarray) -> tuple[bytes, str]:
    """Return one track of a piece, compressed to send to Gemini, and its MIME type.

    FLAC up to LOSSLESS_SECONDS (a live segment), Ogg Vorbis for a longer piece.
    """
    buf = io.BytesIO()
    if len(samples) <= LOSSLESS_SECONDS * SAMPLE_RATE:
        sf.write(buf, samples, SAMPLE_RATE, format="FLAC", subtype="PCM_16")
        return buf.getvalue(), "audio/flac"
    # Written a second at a time: libsndfile has crashed on a single large Vorbis write.
    with sf.SoundFile(buf, "w", SAMPLE_RATE, 1, format="OGG", subtype="VORBIS") as f:
        for at in range(0, len(samples), SAMPLE_RATE):
            f.write(samples[at:at + SAMPLE_RATE])
    return buf.getvalue(), "audio/ogg"


def read_range(path: Path, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """Read a segment back from the recorded file (for retries, a re-transcription, and work left over at startup)."""
    data, _ = sf.read(str(path), start=int(start * SAMPLE_RATE), stop=int(end * SAMPLE_RATE),
                      dtype="float32", always_2d=True)
    if data.shape[1] < 2:
        return data[:, 0], np.zeros(len(data), dtype="float32")
    return data[:, 0], data[:, 1]


def split(path: Path, segment_seconds: int) -> list[tuple[float, float]]:
    """Cut a recorded file into segments, by the same rule as while recording.

    Return (start, end) pairs in seconds. The remainder at the end is the last segment, however
    short, so there is always at least one.
    """
    window, spans, start = _Window(segment_seconds, keep=False), [], 0
    with sf.SoundFile(str(path)) as f:
        for block in f.blocks(blocksize=SAMPLE_RATE // 4, dtype="float32", always_2d=True):
            window.add(block[:, 0], block[:, -1])
            if window.due():
                spans.append((start, start + window.frames))
                start += window.frames
                window.take()
    spans.append((start, start + window.frames))
    return [(a / SAMPLE_RATE, b / SAMPLE_RATE) for a, b in spans]


def envelope(x: np.ndarray) -> np.ndarray:
    """Return the RMS level of each 0.1 s block of a track."""
    n = len(x) // BLOCK
    return np.sqrt((x[: n * BLOCK].reshape(n, BLOCK) ** 2).mean(axis=1))


def is_quiet(x: np.ndarray) -> bool:
    """Whether no 0.1 s of the track is loud enough to be speech."""
    levels = envelope(x)
    return not len(levels) or float(levels.max()) < QUIET


def is_silent(mic: np.ndarray, system: np.ndarray) -> bool:
    """Whether the segment is too short, or neither track loud enough, to hold speech (such a segment is not sent)."""
    return len(mic) < MIN_TAIL or (is_quiet(mic) and is_quiet(system))


class _Window:
    """The segment being accumulated. It is cut at a pause in speech after reaching the target length.

    The levels are kept block by block as the audio comes in, so that asking whether to cut costs
    the same however long the segment is (a finished recording is cut into pieces of ten minutes).
    keep tells whether the audio itself is held, to be handed over by take().
    """

    def __init__(self, segment_seconds: int, keep: bool = True) -> None:
        self.target = segment_seconds * SAMPLE_RATE
        self.frames = 0
        self._keep = keep
        self._chunks: list[tuple[np.ndarray, np.ndarray]] = []
        self._levels: list[np.ndarray] = []  # RMS of each 0.1 s block of the two tracks added together
        self._rest = np.zeros(0, dtype="float32")  # What does not fill a block yet
        self._tail = np.zeros(0, dtype="float32")  # The last QUIET_TAIL frames

    def add(self, mic: np.ndarray, system: np.ndarray) -> None:
        if self._keep:
            self._chunks.append((mic, system))
        self.frames += len(mic)
        both = mic + system
        self._tail = np.concatenate([self._tail, both])[-QUIET_TAIL:]
        both = np.concatenate([self._rest, both])
        n = len(both) // BLOCK * BLOCK
        self._levels.append(envelope(both[:n]))
        self._rest = both[n:]

    def due(self) -> bool:
        """Whether to cut now."""
        if self.frames < self.target:
            return False
        if self.frames >= self.target + OVERRUN * SAMPLE_RATE:
            return True
        floor = float(np.percentile(np.concatenate(self._levels), 20))
        return float(np.sqrt((self._tail ** 2).mean())) < max(QUIET, floor * 1.5)

    def take(self) -> tuple[np.ndarray, np.ndarray]:
        """Return the two accumulated tracks (empty unless they are kept) and start over empty."""
        empty = np.zeros(0, dtype="float32")
        mic = np.concatenate([empty] + [m for m, _ in self._chunks])
        system = np.concatenate([empty] + [s for _, s in self._chunks])
        self._chunks, self._levels, self.frames = [], [], 0
        self._rest = self._tail = empty
        return mic, system


class _Input:
    """Keeps reading one input device on a thread of its own.

    A device lost while recording (unplugged, or failing) is opened again, after REOPEN_DELAYS: found by
    find(), which returns it and its name, and raises if it is not there. error holds why it was lost,
    until a block comes in again.
    """

    def __init__(self, name: str, device, device_name: str, find: Callable[[], tuple[object, str]]) -> None:
        self.name = name
        self.device = device
        self.device_name = device_name
        self.level = 0.0
        self.error: str | None = None
        self.delivered = False  # A block has been read (taken in or not)
        self.last_block = 0.0  # When the last block was read (time.monotonic())
        self.zero_since: float | None = None  # Since when every block read has been exact silence
        self.waiting = False  # Waiting for the device, which has handed over nothing for a while (Capture._watch())
        self._find = find
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._running = False
        self._stopping = threading.Event()
        self._accepting = True
        self._thread = threading.Thread(target=self._run, name=f"input-{name}", daemon=True)

    def start(self) -> None:
        self._running = True
        self._thread.start()

    def stop(self) -> None:
        """Ask the thread to end; join() waits for it."""
        self._running = False
        self._stopping.set()

    def join(self, timeout: float) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def set_accepting(self, accepting: bool) -> None:
        with self._lock:
            self._accepting = accepting
            if not accepting:
                self._chunks.clear()

    def drain(self) -> np.ndarray:
        with self._lock:
            chunks, self._chunks = self._chunks, []
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype="float32")

    def _run(self) -> None:
        device, attempt = self.device, 0
        while self._running:
            try:
                if device is None:
                    device, self.device_name = bounded(self._find, LIST_TIMEOUT)
                    self.device = device
                self._record_from(device)
                return
            except Exception as exc:  # noqa: BLE001
                if not self._running:
                    return
                # Losing one input does not stop the other (the missing side is padded with silence).
                if self.error is None:
                    log.exception("input %s failed", self.name)
                else:
                    log.warning("input %s could not be opened again: %s", self.name, type(exc).__name__)
                self.error = str(exc) or type(exc).__name__
                self.level = 0.0
            device = None
            self._stopping.wait(REOPEN_DELAYS[min(attempt, len(REOPEN_DELAYS) - 1)])
            attempt += 1

    def _record_from(self, device) -> None:
        """Record from device until asked to stop. What it raises is the first failure, not one in closing it after."""
        channels = max(1, min(2, int(getattr(device, "channels", 1) or 1)))
        began = time.monotonic()
        rec = device.recorder(samplerate=SAMPLE_RATE, channels=channels, blocksize=BLOCK)
        rec.__enter__()
        try:
            took = time.monotonic() - began
            if took >= 1.0:
                log.info("opening input %s took %.1f s", self.name, took)
            while self._running:
                block = rec.record(numframes=BLOCK)
                now = time.monotonic()
                self.delivered, self.last_block = True, now
                if self.error is not None:
                    log.info("input %s is back", self.name)
                    self.error = None
                if np.any(block):
                    self.zero_since = None
                elif self.zero_since is None:
                    self.zero_since = now
                mono = block.mean(axis=1).astype("float32") if block.ndim == 2 else block.astype("float32")
                self.level = float(np.sqrt((mono ** 2).mean())) if len(mono) else 0.0
                with self._lock:
                    if self._accepting:
                        self._chunks.append(mono)
        except BaseException:
            try:
                rec.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                log.warning("input %s could not be closed after failing", self.name, exc_info=True)
            raise
        rec.__exit__(None, None, None)


class CannotWrite(Exception):
    """The recording file cannot be opened for writing (unlike a device that cannot be opened)."""


class Capture:
    """Records the two tracks, mine and the other side's, aligned, and calls back for each segment.

    With segment_seconds None, nothing is cut and no audio is held in memory (an hour of two
    tracks would be about 460 MB): the recording is cut from its file once it has ended.
    A muted track is recorded as silence.
    on_audio, if given, is handed the audio as it is written (real-time transcription and
    translation), on the aligner's thread: it must return at once. A muted track is left out, and
    nothing is handed while paused.
    devices are the two to record, found by resolve(): nothing here calls into the audio service, which
    may hang (the inputs open them on threads of their own).
    """

    def __init__(self, path: Path, devices: Devices,
                 segment_seconds: int | None, on_segment: SegmentCallback, muted: dict | None = None,
                 on_audio: AudioCallback | None = None) -> None:
        self.path = path
        self.on_segment = on_segment
        self.on_audio = on_audio
        self.live = segment_seconds is not None  # Whether segments are cut while recording
        self.muted = {"me": False, "other": False}
        self.frames = 0  # Frames written so far = recorded time (does not advance while paused)
        self.paused = False
        self._started_at = 0.0
        self._mic = _Input("mic", devices.mic, devices.names["mic"], lambda: _found(_find_mic(devices.mic_id)))
        self._system = _Input("system", devices.loopback, devices.names["speaker"],
                              lambda: _found(_find_loopback(devices.speaker_id)))
        self._pending = (np.zeros(0, "float32"), np.zeros(0, "float32"))
        self._window = _Window(segment_seconds) if self.live else None
        self._window_start = 0
        self._file: sf.SoundFile | None = None
        self._running = False
        self._step_lock = threading.Lock()
        self._aligner = threading.Thread(target=self._align_loop, name="aligner", daemon=True)
        self.set_muted(**(muted or {}))

    @property
    def device_names(self) -> dict:
        """The names of the devices in use, as read when each was found (reading them calls into the audio service)."""
        return {"mic": self._mic.device_name, "speaker": self._system.device_name}

    @property
    def seconds(self) -> float:
        """Recorded time in seconds."""
        return self.frames / SAMPLE_RATE

    def levels(self) -> dict:
        """Return the current input levels, and which inputs are in trouble.

        errors holds the inputs lost and being opened again (the reason is in app.log), waiting those whose
        devices hand over no audio (_watch()), and silent whether my microphone, not muted, has given
        nothing but exact silence for SILENT_SECONDS.

        The level of a muted track is still what comes in, so that the screen can tell whether the other
        side's audio arrives at all (the screen shows a muted meter as empty). The other side's track is
        not told of as silent: it is silent whenever nobody speaks.
        """
        inputs = (("mic", self._mic), ("speaker", self._system))
        since = self._mic.zero_since
        silent = (since is not None and time.monotonic() - since >= SILENT_SECONDS and not self.muted["me"]
                  and self._mic.error is None and not self._mic.waiting)
        return {"me": self._mic.level, "other": self._system.level,
                "errors": {k: True for k, source in inputs if source.error},
                "waiting": {k: True for k, source in inputs if source.waiting},
                "silent": {"mic": True} if silent else {}}

    def start(self) -> None:
        """Open the file and start reading both inputs."""
        try:
            self._file = sf.SoundFile(str(self.path), "w", SAMPLE_RATE, 2, format="OGG", subtype="OPUS")
        except (OSError, RuntimeError) as exc:  # A full disk or a folder that cannot be written to
            raise CannotWrite(str(self.path)) from exc
        self._running = True
        self._started_at = time.monotonic()
        try:
            self._mic.start()
            self._system.start()
            self._aligner.start()
        except Exception:  # Leave nothing running and the file closed: the caller deletes the session.
            self._running = False
            self._stop_inputs()
            self._file.close()
            raise

    def pause(self) -> None:
        """Stop taking in audio until resume(). Once this returns, on_audio is not called until then."""
        with self._step_lock:
            self.paused = True
        self._mic.set_accepting(False)
        self._system.set_accepting(False)

    def resume(self) -> None:
        """Take in audio again."""
        with self._step_lock:
            self._pending = (np.zeros(0, "float32"), np.zeros(0, "float32"))
        self.paused = False
        self._mic.set_accepting(True)
        self._system.set_accepting(True)

    def set_muted(self, me: bool | None = None, other: bool | None = None) -> None:
        """Mute or unmute a track from here on. None leaves a track as it is.

        Once this returns, on_audio is not handed a track just muted.
        """
        with self._step_lock:
            self.muted = {"me": self.muted["me"] if me is None else bool(me),
                          "other": self.muted["other"] if other is None else bool(other)}

    def stop(self) -> tuple[float, float, np.ndarray, np.ndarray] | None:
        """End the recording and close the file.

        Return the remainder, which is the last segment however short: (start, end, mic, system).
        It is not handed to the callback, so that the caller can queue it once the session is marked as ended.
        Return None if nothing was cut while recording (the caller cuts the file).
        """
        self._running = False
        self._stop_inputs()
        self._aligner.join(timeout=5)
        try:
            self._step(final=True)
        finally:  # Closed even if the last write fails, so that the file can be read and deleted.
            if self._file is not None:
                file, self._file = self._file, None
                file.close()
        if self._window is None:
            return None
        mic, system = self._window.take()
        return self._window_start / SAMPLE_RATE, self.seconds, mic, system

    def _stop_inputs(self) -> None:
        """End both inputs, waiting at most 3 s for the two together (an input may hang in opening its device)."""
        inputs = (self._mic, self._system)
        for source in inputs:
            source.stop()
        deadline = time.monotonic() + 3
        for source in inputs:
            source.join(max(0.0, deadline - time.monotonic()))

    def _align_loop(self) -> None:
        while self._running:
            time.sleep(0.25)
            try:
                self._step()
            except Exception:  # noqa: BLE001
                log.exception("aligner step failed")
            self._watch()

    def _watch(self) -> None:
        """Mark each input that has not failed as waiting while it hands over nothing.

        It counts as waiting once STALL_SECONDS have passed since the start without a block, or GAP_SECONDS
        since its last block (a read that does not return), and its level is then 0. It goes on waiting for its
        device: its track is recorded as silence meanwhile, and its audio comes in whenever the device
        answers, which ends the wait. A failed input is told of by errors instead.
        """
        now = time.monotonic()
        for source in (self._mic, self._system):
            if source.delivered:
                waiting = now - source.last_block >= GAP_SECONDS
            else:
                waiting = now - self._started_at >= STALL_SECONDS
            waiting = waiting and source.error is None
            if waiting:
                source.level = 0.0
            if waiting == source.waiting:
                continue
            source.waiting = waiting
            if waiting:
                log.warning("input %s has handed over no audio for %.0f s; still waiting", source.name,
                            now - (source.last_block if source.delivered else self._started_at))
            else:
                log.info("input %s %s %.0f s after the start", source.name,
                         "failed" if source.error else "handed over audio", now - self._started_at)

    def _step(self, final: bool = False) -> None:
        with self._step_lock:
            self._step_locked(final)

    def _step_locked(self, final: bool) -> None:
        mic = np.concatenate([self._pending[0], self._mic.drain()])
        system = np.concatenate([self._pending[1], self._system.drain()])
        if final or abs(len(mic) - len(system)) > MAX_SKEW:
            n = max(len(mic), len(system))
            mic = np.pad(mic, (0, n - len(mic)))
            system = np.pad(system, (0, n - len(system)))
        else:
            n = min(len(mic), len(system))
        self._pending = (mic[n:], system[n:])
        if n == 0:
            return
        # A muted track becomes silence here, after the alignment, so that time is counted as ever.
        mic = np.zeros(n, dtype="float32") if self.muted["me"] else mic[:n]
        system = np.zeros(n, dtype="float32") if self.muted["other"] else system[:n]
        self._file.write(np.stack([mic, system], axis=1))
        if self.on_audio is not None and not self.paused:
            heard = {key: x for key, x in (("me", mic), ("other", system)) if not self.muted[key]}
            try:
                self.on_audio(self.frames / SAMPLE_RATE, heard)
            except Exception:  # noqa: BLE001  The recording goes on without it.
                log.exception("audio callback failed")
        self.frames += n
        if self._window is None:
            return
        self._window.add(mic, system)
        if not final and self._window.due():
            self._cut()

    def _cut(self) -> None:
        mic, system = self._window.take()
        start = self._window_start / SAMPLE_RATE
        end = (self._window_start + len(mic)) / SAMPLE_RATE
        self._window_start += len(mic)
        try:
            self.on_segment(start, end, mic, system)
        except Exception:  # noqa: BLE001
            log.exception("segment callback failed")
