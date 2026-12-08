"""Real-time ("quick") transcription and translation of one audio track over the Gemini Live API.

The protocol, as seen on the real service (free tier, December 2026):

- A WebSocket to BidiGenerateContent with the key in the query. The first message is the setup;
  the server answers {"setupComplete": {}} in about half a second.
- Audio goes up as {"realtimeInput": {"audio": ...}}: raw 16 kHz, 16-bit, mono, little-endian PCM
  in base64, in pieces of a fraction of a second. {"realtimeInput": {"audioStreamEnd": true}} ends the stream.
- serverContent.interimInputTranscription carries, about every 0.5 s, the whole text of the
  utterance so far (not a delta, and it may contradict the previous one). serverContent.
  inputTranscription carries a final utterance, followed by {"generationComplete": true}. Finals
  come every 10 s or so (at most 14 s) even while someone keeps talking.
- voiceActivity (ACTIVITY_START / ACTIVITY_END, with audioOffset in seconds since the first audio
  of that connection) tells when speech starts and ends. It is undocumented, so everything works
  without it.
- A connection lasts about ten minutes: at ~541 s {"goAway": {"timeLeft": "50s"}} arrives, and at
  ~591 s the server closes with 1008. The text up to then arrives intact, so on goAway the next
  connection is opened at once and the audio moves to it at a pause (or halfway through the time
  left). A pause is heard of a moment late, so the audio since the pause goes to the new connection
  as well, and the old one's words from then on are dropped.
- Where a final ends while someone keeps talking, the service tends to lose a word.
- After audioStreamEnd the last final arrives, and about 8 s later the server closes with 1000.
- Two connections with one key at the same time work, so each track has its own.

Every connection has a thread of its own that opens the socket, sends the queued audio and reads
the replies; Track decides which connection the audio goes to, and opens new ones after a goAway
or a failure. Callbacks run on those threads, and on the caller's in end() and close(), outside the
track's lock but one at a time: a callback must not wait for a lock that a caller of end() or
close() may hold.

What running out of the free quota looks like is not known; see _is_quota.

Translator translates a track the same way, through the Live translation model (see its docstring).
"""

from __future__ import annotations

import base64
import json
import logging
import re
import ssl
import struct
import threading
import time
import traceback
from collections import deque
from typing import Callable

import numpy as np
import websocket

from .config import LIVE_TRANSLATE_MODEL, REALTIME_MODEL, SAMPLE_RATE

log = logging.getLogger(__name__)

MODEL = REALTIME_MODEL["id"]
TRANSLATE_MODEL = LIVE_TRANSLATE_MODEL["id"]
# Holds the API key: never log it.
URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=%s"
)
SETUP = {
    "setup": {
        "model": "models/" + MODEL,
        "generationConfig": {"responseModalities": ["TEXT"]},
        "inputAudioTranscription": {"languageCodes": []},
    }
}
END_OF_AUDIO = {"realtimeInput": {"audioStreamEnd": True}}
MIME = "audio/pcm;rate=%d" % SAMPLE_RATE

SETUP_TIMEOUT = 10.0  # Seconds to open the socket, and again to wait for setupComplete
SEND_TIMEOUT = 10.0  # Seconds a send may block before the connection counts as broken
POLL = 0.05  # Seconds a connection's thread waits for a reply before it looks at its queue of audio again
BACKOFF = [2.0, 4.0, 8.0]  # Waits (seconds) before the 1st, 2nd and later attempts after a failure
ATTEMPTS = 5  # Failed connections in a row (without a setupComplete between them) before giving up
BUFFER = 30.0  # Seconds of audio kept while no connection takes it; beyond that the oldest is dropped
RECENT = 3.0  # Seconds of the latest audio kept to give the next connection what followed a pause
# After audioStreamEnd, a connection waits this long (seconds) for words still unheard to show up
# as interim text; once nothing is pending, it closes. The server would close only ~8 s later.
END_GRACE = 1.5
END_TIMEOUT = 12.0  # Seconds after audioStreamEnd at which a connection is closed whatever is pending

FAILED_MESSAGE = "リアルタイムの文字起こしを止めました。Gemini に接続できません"
QUOTA_MESSAGE = "リアルタイムの文字起こしを止めました。Gemini の無料枠の上限に達しました"
TRANSLATE_FAILED_MESSAGE = "リアルタイムの翻訳を止めました。Gemini に接続できません"
TRANSLATE_QUOTA_MESSAGE = "リアルタイムの翻訳を止めました。Gemini の無料枠の上限に達しました"

# Translation (Translator). The times were measured on the real service (December 2026).
GAP = 1.0  # Seconds without a chunk after which a sentence ends an utterance, and a goAway switch may happen
SILENCE = 2.0  # Seconds without a chunk after which an utterance ends, sentence or not
LONGEST = 10.0  # Seconds of audio beyond which an utterance ends at the next sentence end, gap or not
LEAD = 1.2  # Seconds from the start of speech to the audio position at which its first chunk comes
LAG = 0.5  # Seconds from the end of speech back from the audio position at which its last chunk comes
SENTENCE_ENDS = ("。", ".", "?", "？", "!", "！")

_DONE, _FAILED, _QUOTA, _CANCELLED = "done", "failed", "quota", "cancelled"


def open_socket(url: str) -> websocket.WebSocket:
    """Open the WebSocket and return it. Tests replace this to talk to a scripted socket."""
    # app.py has run truststore.inject_into_ssl(), so the default context trusts what Windows trusts.
    return websocket.create_connection(
        url, timeout=SETUP_TIMEOUT, sslopt={"context": ssl.create_default_context()}
    )


def _is_quota(text: str) -> bool:
    """Whether a close reason or an error tells of an exhausted quota.

    A guess: running out of the quota has not been seen. A handshake answered with HTTP 429 is
    taken as quota as well (see _Connection._run).
    """
    text = text.lower()
    return any(word in text for word in ("quota", "resource_exhausted"))


def _seconds(value: object) -> float | None:
    """Read a protobuf duration such as "12.640s"."""
    if not isinstance(value, str) or not value.endswith("s"):
        return None
    try:
        return float(value[:-1])
    except ValueError:
        return None


class _ServerClosed(Exception):
    """The server sent a close frame."""

    def __init__(self, code: int | None, reason: str) -> None:
        super().__init__(f"closed by the server with {code} {reason!r}")
        self.code = code
        self.reason = reason


class _Connection:
    """One WebSocket session: its thread, the audio waiting for it, and the timing of what it heard.

    queue, queued, in_flight, origin, sent, ending and ready are shared with Track and guarded by its
    lock. heard_activity, speaking, paused_at and cutoff are plain values that one side sets and the
    other reads. The rest belongs to the connection's thread.
    """

    def __init__(self, track: Track, delay: float) -> None:
        self.track = track
        self.delay = delay  # Seconds to wait before connecting (a retry)
        self.queue: deque[tuple[float, bytes]] = deque()  # Audio not sent yet: (recording time, PCM)
        self.queued = 0  # Bytes in the queue
        self.in_flight: tuple[float, bytes] | None = None  # Taken from the queue, not known to be sent
        self.origin: float | None = None  # Recording time of the first sample sent
        self.sent = 0  # Samples sent
        self.ready = False  # setupComplete has arrived
        self.ending = False  # Send audioStreamEnd once the queue is empty, then finish
        self.end_sent: float | None = None  # When audioStreamEnd went out (monotonic)
        self.heard_activity = False  # The server has sent voiceActivity at least once
        self.speaking = False  # Between ACTIVITY_START and ACTIVITY_END
        self.act_start: float | None = None  # Offsets (seconds on this connection) of the current activity
        self.act_end: float | None = None
        self.heard: float | None = None  # Offset at which the first interim text of the current utterance came
        self.paused_at: float | None = None  # Recording time of the last ACTIVITY_END, while nothing follows it
        self.cutoff: float | None = None  # Words from this recording time on are another connection's (Track._switch)
        self.last_end: float | None = None  # Recording time of the end of the previous final
        self.unsaid = False  # Speech was heard that no final has covered yet
        self.key = ""
        self.stop = threading.Event()  # Set to drop the connection without a word
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="realtime-" + track.name, daemon=True)

    def quiet(self) -> bool:
        """Whether the server is between utterances, so that the audio can move to another connection."""
        return self.heard_activity and not self.speaking

    def unsent(self) -> list[tuple[float, bytes]]:
        """The audio that did not reach the server, oldest first."""
        return ([self.in_flight] if self.in_flight else []) + list(self.queue)

    def _run(self) -> None:
        ws = None
        outcome, cause = _FAILED, ""
        try:
            if self.stop.wait(self.delay):
                outcome = _CANCELLED
                return
            self.key = self.track._api_key()
            ws = open_socket(URL % self.key)
            self._setup(ws)
            self.track._ready(self)
            outcome, cause = self._serve(ws)
        except websocket.WebSocketBadStatusException as e:
            # Taking HTTP 429 at the handshake as the quota is a guess (see _is_quota).
            body = e.resp_body.decode("utf-8", "replace") if isinstance(e.resp_body, bytes) else ""
            outcome = _QUOTA if e.status_code == 429 or _is_quota(body) else _FAILED
            cause = f"handshake answered with HTTP {e.status_code} {body[:300]}"
        except _ServerClosed as e:
            outcome = _QUOTA if _is_quota(e.reason) else _FAILED
            cause = str(e)
        except Exception as e:
            # The message of an error nobody expected may quote what it choked on (words of the user), so the log
            # gets its type and where it was raised, not the message.
            outcome = _QUOTA if _is_quota(f"{type(e).__name__}: {e}") else _FAILED
            at = traceback.extract_tb(e.__traceback__)[-1]
            cause = f"{type(e).__name__} at {at.name}:{at.lineno}"
        finally:
            if ws is not None:
                try:
                    ws.shutdown()
                except Exception:
                    pass
            if self.key:
                cause = cause.replace(self.key, "***")
            if self.stop.is_set():
                outcome = _CANCELLED
            try:  # Whatever fails here, the track hears of the end and close() stops waiting.
                self._wrap_up()
            except Exception:
                log.exception("cannot wrap up a real-time connection")
            try:
                self.track._finished(self, outcome, cause)
            finally:
                self.done.set()

    def _setup(self, ws) -> None:
        ws.settimeout(SETUP_TIMEOUT)
        ws.send(json.dumps(self.track._setup_message()))
        deadline = time.monotonic() + SETUP_TIMEOUT
        while time.monotonic() < deadline:
            message = self._receive(ws)
            if message is not None and "setupComplete" in message:
                return
        raise TimeoutError("no setupComplete")

    def _serve(self, ws) -> tuple[str, str]:
        """Send audio and read replies until the connection ends. Return the outcome and its cause."""
        while not self.stop.is_set():
            self._flush(ws)
            self._tick()
            if self.end_sent is not None and self._settled():
                try:
                    ws.close(timeout=1)
                except Exception:
                    pass
                return _DONE, ""
            ws.settimeout(POLL)
            try:
                message = self._receive(ws)
            except _ServerClosed as e:
                if e.code == 1000 and self.end_sent is not None:
                    return _DONE, ""
                raise
            except websocket.WebSocketConnectionClosedException:
                if self.end_sent is not None:
                    return _DONE, "the connection dropped after the end of the audio"
                raise
            if message is not None:
                self._handle(message)
        return _CANCELLED, ""

    def _receive(self, ws) -> dict | None:
        """Read one message; None if nothing came in time. A close frame raises _ServerClosed."""
        try:
            opcode, data = ws.recv_data()
        except websocket.WebSocketTimeoutException:
            return None
        if opcode == websocket.ABNF.OPCODE_CLOSE:
            # The payload of a close frame is a big-endian status code followed by a UTF-8 reason.
            code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else None
            raise _ServerClosed(code, data[2:].decode("utf-8", "replace"))
        if isinstance(data, bytes):  # As recv_data() hands over a text frame too
            data = data.decode("utf-8")
        return json.loads(data) if data else None

    def _flush(self, ws) -> None:
        """Send the queued audio, and audioStreamEnd after it when the connection is ending."""
        lock = self.track._lock
        while True:
            with lock:
                if not self.queue:
                    end = self.ending and self.end_sent is None
                    break
                at, pcm = self.in_flight = self.queue.popleft()
                self.queued -= len(pcm)
                if self.origin is None:
                    self.origin = at
            ws.settimeout(SEND_TIMEOUT)
            data = base64.b64encode(pcm).decode("ascii")
            ws.send(json.dumps({"realtimeInput": {"audio": {"data": data, "mimeType": MIME}}}))
            with lock:
                self.in_flight = None
                self.sent += len(pcm) // 2
                self.track._sent += len(pcm) // 2
        if end:
            ws.settimeout(SEND_TIMEOUT)
            ws.send(json.dumps(END_OF_AUDIO))
            self.end_sent = time.monotonic()

    def _settled(self) -> bool:
        """Whether, after audioStreamEnd, nothing more is to be heard from the server."""
        waited = time.monotonic() - self.end_sent
        if waited >= END_TIMEOUT:
            log.info("no last final %.0f s after the end of the audio; closing", waited)
            return True
        return not self.unsaid and waited >= END_GRACE

    def _tick(self) -> None:
        """Called whenever the thread looks at its queue of audio (at least every POLL seconds)."""

    def _wrap_up(self) -> None:
        """Called once the connection has ended, before the track hears of it."""

    def _handle(self, message: dict) -> None:
        if "goAway" in message:
            left = _seconds((message["goAway"] or {}).get("timeLeft"))
            self.track._go_away(self, left if left is not None else 0.0)
        self._content(message)

    def _content(self, message: dict) -> None:
        """Take in what a message says of the audio."""
        activity = message.get("voiceActivity")
        if isinstance(activity, dict):
            offset = _seconds(activity.get("audioOffset"))
            kind = activity.get("type")
            if kind == "ACTIVITY_START":
                self.heard_activity = self.speaking = self.unsaid = True
                self.act_start, self.act_end, self.paused_at = offset, None, None
            elif kind == "ACTIVITY_END":
                self.act_end = offset
                if offset is not None and self.origin is not None:
                    self.paused_at = self.origin + offset
                self.speaking = False  # Last: Track._switch() reads paused_at once this is False.
                self.track._pause(self)
        content = message.get("serverContent") or {}
        interim = content.get("interimInputTranscription")
        if isinstance(interim, dict):
            text = (interim.get("text") or "").strip()
            if text:
                self.unsaid = True
                if self.heard is None:
                    self.heard = self.sent / SAMPLE_RATE
                if self.cutoff is None:  # Otherwise the screen shows the next connection's words.
                    self.track._emit(self.track._on_interim, text)
        final = content.get("inputTranscription")
        if isinstance(final, dict):
            self._final((final.get("text") or "").strip())

    def _final(self, text: str) -> None:
        origin = self.origin or 0.0
        start = self.last_end if self.last_end is not None else origin
        if self.act_start is not None:
            start = max(start, origin + self.act_start)
        elif self.heard is not None:  # No voiceActivity: from when its first words came.
            start = max(start, origin + self.heard)
        end = origin + (self.act_end if self.act_end is not None else self.sent / SAMPLE_RATE)
        start = round(start, 2)
        end = round(max(end, start), 2)
        self.last_end = end
        if self.act_end is not None:  # The activity is over: a later final without one falls back on last_end.
            self.act_start = self.act_end = None
        self.unsaid = False
        self.heard = None
        if text and (self.cutoff is None or start < self.cutoff):
            self.track._emit(self.track._on_final, start, end, text)
        self.track._emit(self.track._on_interim, "")


class Track:
    """Transcribes one track as it is recorded, through one Gemini Live connection after another."""

    name = "transcription"
    connection = _Connection
    failed_message = FAILED_MESSAGE
    quota_message = QUOTA_MESSAGE

    def __init__(
        self,
        api_key: Callable[[], str],
        on_interim: Callable[[str], None],
        on_final: Callable[[float, float, str], None],
        on_failed: Callable[[str], None],
        on_quota: Callable[[], None] | None = None,
    ) -> None:
        """Take the key and the callbacks.

        Callbacks get the current interim text ("" clears it), each final utterance with its start
        and end in recording seconds, and the one-line message when the track gives up for good
        (after on_quota, if the quota was the cause).
        """
        self._api_key = api_key
        self._on_interim = on_interim
        self._on_final = on_final
        self._on_failed = on_failed
        self._on_quota = on_quota
        self._lock = threading.Lock()
        self._emit_lock = threading.RLock()  # Held while a callback runs, so that close() can wait it out
        self._conns: set[_Connection] = set()
        self._current: _Connection | None = None  # Where audio goes
        self._successor: _Connection | None = None  # Opened on goAway, takes the audio at the switch
        self._switch_at: float | None = None  # When the switch happens at the latest (monotonic)
        self._failures = 0  # Failed connections since the last setupComplete
        self._failed = False
        self._closed = False  # close() has begun: no new connections
        self._silent = False  # close() has returned: no more callbacks
        self._sent = 0  # Samples delivered on every connection
        self._recent: deque[tuple[float, bytes]] = deque()  # The last RECENT seconds of audio given to send()

    def _setup_message(self) -> dict:
        """The first message of each connection."""
        return SETUP

    @property
    def status(self) -> str:
        """"idle", "connecting", "open", "retrying" or "failed"."""
        with self._lock:
            if self._failed:
                return "failed"
            if self._current is None:
                return "idle"
            if self._current.ready:
                return "open"
            return "retrying" if self._failures else "connecting"

    @property
    def seconds_sent(self) -> float:
        """Seconds of audio delivered to the server so far."""
        return self._sent / SAMPLE_RATE

    def send(self, samples: np.ndarray, at: float) -> None:
        """Queue float32 mono samples whose first is at recording time `at`. Never blocks for long.

        A connection is opened if none takes the audio; until it is ready the audio waits, up to
        BUFFER seconds of it.
        """
        pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2").tobytes()
        with self._lock:
            if self._failed or self._closed or not pcm:
                return
            if self._current is None:
                self._current = self._connect(0.0)
            elif self._successor is not None:
                if time.monotonic() >= self._switch_at:
                    self._switch("half of the time left has passed")
                elif self._successor.ready and self._current.quiet():
                    self._switch("a pause")
            conn = self._current
            conn.queue.append((at, pcm))
            conn.queued += len(pcm)
            self._recent.append((at, pcm))
            while self._recent[0][0] < at - RECENT:
                self._recent.popleft()
            # Only audio that waits for a connection piles up: a send that blocks fails the
            # connection (SEND_TIMEOUT) long before BUFFER, so nothing after the origin is dropped.
            dropped = 0
            while conn.queued > BUFFER * SAMPLE_RATE * 2 and len(conn.queue) > 1:
                conn.queued -= len(conn.queue.popleft()[1])
                dropped += 1
        if dropped:
            log.debug("dropped %d pieces of audio waiting for a real-time connection", dropped)

    def end(self) -> None:
        """Finish the current connection in the background; the next send() opens a new one."""
        with self._lock:
            self._end()
        self._emit(self._on_interim, "")

    def close(self, timeout: float = END_TIMEOUT + 1.0) -> None:
        """Finish like end(), wait until the last final is delivered (at most `timeout` seconds), and stop.

        No callback is called once this returns.
        """
        deadline = time.monotonic() + timeout
        with self._lock:
            self._end()
            self._closed = True
            conns = list(self._conns)
        self._emit(self._on_interim, "")
        for conn in conns:
            conn.done.wait(max(0.0, deadline - time.monotonic()))
        with self._emit_lock:
            self._silent = True
        with self._lock:
            for conn in self._conns:
                conn.stop.set()

    def _connect(self, delay: float) -> _Connection:
        conn = self.connection(self, delay)
        self._conns.add(conn)
        conn.thread.start()
        return conn

    def _end(self) -> None:
        """Let the current connection finish, and drop the successor (lock held)."""
        conn = self._current
        if conn is not None:
            if conn.origin is None and not conn.queue:
                conn.stop.set()  # Nothing was sent or is waiting: there is nothing to finish.
            conn.ending = True
        if self._successor is not None:
            self._successor.stop.set()
        self._current = self._successor = self._switch_at = None

    def _switch(self, reason: str) -> None:
        """Move the audio to the connection opened on goAway (lock held).

        If the old connection is between utterances, the new one starts from the pause: what was
        said since may have reached the old one too late to come back as words.
        """
        old, new = self._current, self._successor
        old.ending = True
        since = None if old.speaking else old.paused_at
        if since is not None:
            def after(piece: tuple[float, bytes]) -> bool:
                return piece[0] + len(piece[1]) / 2 / SAMPLE_RATE > since

            old.cutoff = round(since, 2)  # As the starts it is compared with are rounded (_final())
            old.queue = deque(piece for piece in old.queue if not after(piece))
            old.queued = sum(len(pcm) for _, pcm in old.queue)
            new.queue = deque([piece for piece in self._recent if after(piece)] + list(new.queue))
            new.queued = sum(len(pcm) for _, pcm in new.queue)
        self._current, self._successor, self._switch_at = new, None, None
        log.info("moved real-time audio to the next connection (%s)", reason)

    def _ready(self, conn: _Connection) -> None:
        with self._lock:
            conn.ready = True
            self._failures = 0
            old = self._current
            if conn is self._successor and old.quiet():
                self._switch("the old connection is between utterances")

    def _pause(self, conn: _Connection) -> None:
        """A connection heard the end of an utterance."""
        with self._lock:
            if conn is self._current and self._successor is not None and self._successor.ready:
                self._switch("a pause")

    def _go_away(self, conn: _Connection, left: float) -> None:
        with self._lock:
            if conn is not self._current or self._successor is not None or self._closed or self._failed:
                return
            log.info("real-time connection ends in %.0f s; opening the next one", left)
            self._switch_at = time.monotonic() + left / 2
            self._successor = self._connect(0.0)

    def _finished(self, conn: _Connection, outcome: str, cause: str) -> None:
        """A connection's thread ended: retry, give up, or nothing."""
        calls: list[tuple] = []
        with self._lock:
            self._conns.discard(conn)
            if outcome == _CANCELLED or self._closed or self._failed:
                return
            if outcome == _DONE:
                log.info("real-time connection finished%s", f" ({cause})" if cause else "")
                return
            log.warning("real-time connection failed: %s", cause)
            if outcome == _QUOTA:
                calls = self._give_up(quota=True)
            elif conn.ending:
                return  # Its audio is sent; the last final is lost (the full transcript fills it in).
            else:
                self._failures += 1
                if self._failures >= ATTEMPTS:
                    calls = self._give_up(quota=False)
                else:
                    delay = BACKOFF[min(self._failures, len(BACKOFF)) - 1]
                    if conn is self._current:
                        if self._successor is not None:  # Its audio continues on the successor.
                            new, self._successor, self._switch_at = self._successor, None, None
                            new.queue = deque(conn.unsent() + list(new.queue))
                        else:
                            new = self._connect(delay)
                            new.queue = deque(conn.unsent())
                        new.queued = sum(len(pcm) for _, pcm in new.queue)
                        self._current = new
                    elif conn is self._successor:
                        self._successor = self._connect(delay)
                    calls = [(self._on_interim, "")]
        for fn, *args in calls:
            self._emit(fn, *args)

    def _give_up(self, quota: bool) -> list[tuple]:
        """Stop for good (lock held). Return the callbacks to make."""
        log.warning("real-time %s stopped%s", self.name, " (quota)" if quota else "")
        self._failed = True
        for conn in self._conns:
            conn.stop.set()
        self._current = self._successor = self._switch_at = None
        calls: list[tuple] = [(self._on_interim, "")]
        if quota and self._on_quota is not None:
            calls.append((self._on_quota,))
        calls.append((self._on_failed, self.quota_message if quota else self.failed_message))
        return calls

    def _emit(self, fn: Callable | None, *args) -> None:
        with self._emit_lock:
            if self._silent or fn is None:
                return
            try:
                fn(*args)
            except Exception:
                log.exception("a real-time callback failed")


# Scripts written without spaces between words: CJK punctuation, kana, ideographs, and full- and half-width forms.
# Hangul is not among them, as Korean puts spaces between words.
_UNSPACED = "\u2e80-\u2fdf\u3000-\u303f\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef"
_UNSPACED_GAP = re.compile(f"(?<=[{_UNSPACED}]) (?=[{_UNSPACED}])")


def _joined(pieces: list[str]) -> str:
    """Join chunks of text.

    Japanese source text comes word by word, a space between the words ("\u305d\u308c \u3067 \u306f"): a space
    between two such characters goes. One between them and Latin letters or digits stays ("I met \u7530\u4e2d today").
    """
    return _UNSPACED_GAP.sub("", " ".join("".join(pieces).split()))


def _span(first: float, last: float) -> tuple[float, float]:
    """The start and end (recording seconds) of an utterance whose first and last chunks came at these audio positions.

    The chunks come a moment after the speech they cover (LEAD, LAG).
    """
    start = round(max(0.0, first - LEAD), 2)
    return start, round(max(start, last - LAG), 2)


class _TranslatingConnection(_Connection):
    """A connection to the translation model, which puts the chunks it hears together into utterances.

    waiting and utterance are guarded by the track's lock, as the track reads them to show what is
    not yet said in full (Translator._show()). heard_at is a plain value the track reads through quiet().
    """

    def __init__(self, track: Translator, delay: float) -> None:
        super().__init__(track, delay)
        self.heard_at: float | None = None  # When the last chunk came, or the setupComplete (monotonic)
        # Source chunks whose translation has not come: (audio position, text)
        self.waiting: list[tuple[float, str]] = []
        # The utterance being put together: start and end (audio positions of its first and last chunks),
        # and the chunks of its source and its translation.
        self.utterance: dict | None = None

    def quiet(self) -> bool:
        return self.heard_at is not None and time.monotonic() - self.heard_at >= GAP

    def _setup(self, ws) -> None:
        super()._setup(ws)
        self.heard_at = time.monotonic()

    def _content(self, message: dict) -> None:
        content = message.get("serverContent") or {}
        source = ((content.get("inputTranscription") or {}).get("text") or "")
        text = ((content.get("outputTranscription") or {}).get("text") or "")
        if not source.strip() and not text.strip():
            return
        at = self._position()
        full = False
        with self.track._lock:
            self.heard_at = time.monotonic()
            if source.strip():
                # A source chunk without a translation (a language not to translate) is let go of after a while.
                self.waiting = [w for w in self.waiting if w[0] >= at - SILENCE] + [(at, source)]
            if text.strip():
                u = self.utterance
                if u is None:
                    start = self.waiting[0][0] if self.waiting else at
                    u = self.utterance = {"start": start, "end": at, "source": [], "text": []}
                u["source"] += [piece for _, piece in self.waiting]
                u["text"].append(text)
                u["end"] = at
                self.waiting = []
                full = u["end"] - u["start"] > LONGEST and _joined(u["text"]).endswith(SENTENCE_ENDS)
        if full:
            self._close_utterance()
        else:  # A source chunk alone is shown too: what is being said tells echo in the other track.
            self.track._show()

    def _position(self) -> float:
        """The recording time of the end of the audio sent so far."""
        return (self.origin or 0.0) + self.sent / SAMPLE_RATE

    def _tick(self) -> None:
        with self.track._lock:
            old = len(self.waiting)
            self.waiting = [w for w in self.waiting if w[0] >= self._position() - SILENCE]
            let_go = len(self.waiting) < old
            u = self.utterance
            due = False
            if u is not None:
                silent_for = time.monotonic() - self.heard_at
                due = silent_for >= SILENCE or (silent_for >= GAP and _joined(u["text"]).endswith(SENTENCE_ENDS))
        if due:
            self._close_utterance()
        elif let_go:
            self.track._show()

    def _wrap_up(self) -> None:
        self._close_utterance()

    def _close_utterance(self) -> None:
        """Hand the utterance put together so far to the track, with its start and end in recording seconds."""
        with self.track._lock:
            u, self.utterance = self.utterance, None
        if u is None:
            return
        start, end = _span(u["start"], u["end"])
        self.track._emit(self.track._on_final, start, end, _joined(u["source"]), _joined(u["text"]))
        self.track._show()

    def _settled(self) -> bool:
        """Whether, after audioStreamEnd, nothing more is to be heard: no chunk for SILENCE seconds."""
        now = time.monotonic()
        if now - self.end_sent >= END_TIMEOUT:
            log.info("chunks still coming %.0f s after the end of the audio; closing", now - self.end_sent)
            return True
        return self.utterance is None and now - max(self.heard_at or 0.0, self.end_sent) >= SILENCE


class Translator(Track):
    """Translates one track as it is recorded, through one Gemini Live translation connection after another.

    What the translation model does differently, as seen on the real service (December 2026):

    - The setup names the target language (translationConfig). The source language is not named:
      speech already in the target language is left out (echoTargetLanguage false).
    - The text of the source comes in serverContent.inputTranscription and that of its translation in
      serverContent.outputTranscription, in chunks of about a second (deltas, the source a moment
      before its translation). There is no voiceActivity and no sign of where an utterance ends: the
      chunks are put together into utterances here (GAP, SILENCE, LONGEST), timed by the audio sent
      when they came (LEAD, LAG).
    - A connection lasted over 20 minutes without a goAway. In case one comes, the switch to the next
      connection waits for GAP seconds without a chunk (or half of the time left). The audio since
      is not sent again: there is no pause in the audio to start from.
    - A resumption handle would bring back the old target language, so every connection is a new one.

    on_interim gets the translation and the source of the utterances not yet ended, and the start and
    end (recording seconds) they would have if they ended now ("" alone clears them); on_utterance
    each utterance as (start, end, source, translation).
    """

    name = "translation"
    connection = _TranslatingConnection
    failed_message = TRANSLATE_FAILED_MESSAGE
    quota_message = TRANSLATE_QUOTA_MESSAGE

    def __init__(
        self,
        api_key: Callable[[], str],
        language: str,
        on_interim: Callable[..., None],
        on_utterance: Callable[[float, float, str, str], None],
        on_failed: Callable[[str], None],
        on_quota: Callable[[], None] | None = None,
    ) -> None:
        """Take the key, the target language (a key of config.LANGUAGES) and the callbacks (see above)."""
        super().__init__(api_key, on_interim, on_utterance, on_failed, on_quota)
        self.language = language

    def _setup_message(self) -> dict:
        return {
            "setup": {
                "model": "models/" + TRANSLATE_MODEL,
                "generationConfig": {
                    "responseModalities": ["TEXT"],
                    "translationConfig": {"targetLanguageCode": self.language, "echoTargetLanguage": False},
                },
                "outputAudioTranscription": {},
            }
        }

    def _show(self) -> None:
        """Tell what is not yet said in full, on every connection (the old one may still be ending).

        The source takes in the chunks whose translation has not come yet, after the utterances' own.
        """
        with self._lock:
            conns = sorted(self._conns, key=lambda c: c.origin or 0.0)
            open_ = [c.utterance for c in conns if c.utterance]
            waiting = [w for c in conns for w in c.waiting]
            positions = [x for u in open_ for x in (u["start"], u["end"])] + [at for at, _ in waiting]
            if not positions:
                words: tuple = ("", "", 0.0, 0.0)
            else:
                source = [_joined(u["source"]) for u in open_]
                if waiting:
                    source.append(_joined([piece for _, piece in waiting]))
                words = (" ".join(_joined(u["text"]) for u in open_), " ".join(source),
                         *_span(min(positions), max(positions)))
        self._emit(self._on_interim, *words)
