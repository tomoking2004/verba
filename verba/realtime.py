"""Real-time ("quick") transcription of one audio track over the Gemini Live API.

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
"""

from __future__ import annotations

import base64
import json
import logging
import ssl
import struct
import threading
import time
from collections import deque
from typing import Callable

import numpy as np
import websocket

from .config import REALTIME_MODEL, SAMPLE_RATE

log = logging.getLogger(__name__)

MODEL = REALTIME_MODEL["id"]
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
    taken as quota as well (see Connection._run).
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
        self.thread = threading.Thread(target=self._run, name="realtime", daemon=True)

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
            cause = f"{type(e).__name__}: {e}"
            outcome = _QUOTA if _is_quota(cause) else _FAILED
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
            self.track._finished(self, outcome, cause)
            self.done.set()

    def _setup(self, ws) -> None:
        ws.settimeout(SETUP_TIMEOUT)
        ws.send(json.dumps(SETUP))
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

    def _handle(self, message: dict) -> None:
        if "goAway" in message:
            left = _seconds((message["goAway"] or {}).get("timeLeft"))
            self.track._go_away(self, left if left is not None else 0.0)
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
            elif self._successor is not None and time.monotonic() >= self._switch_at:
                self._switch("half of the time left has passed")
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
        conn = _Connection(self, delay)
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
            if conn is self._successor and old.heard_activity and not old.speaking:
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
        log.warning("real-time transcription stopped%s", " (quota)" if quota else "")
        self._failed = True
        for conn in self._conns:
            conn.stop.set()
        self._current = self._successor = self._switch_at = None
        calls: list[tuple] = [(self._on_interim, "")]
        if quota and self._on_quota is not None:
            calls.append((self._on_quota,))
        calls.append((self._on_failed, QUOTA_MESSAGE if quota else FAILED_MESSAGE))
        return calls

    def _emit(self, fn: Callable | None, *args) -> None:
        with self._emit_lock:
            if self._silent or fn is None:
                return
            try:
                fn(*args)
            except Exception:
                log.exception("a real-time callback failed")
