"""The core of the app: drives recording, transcription and storage together."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import soundfile as sf

from . import realtime
from .audio import CannotWrite, Capture, Hung, list_devices, resolve, split
from .config import (BATCH_SECONDS, LANGUAGES, LIVE_TRANSLATE_MODEL, REALTIME_MODEL, SAMPLE_RATE, SPEAKER_ME,
                     SPEAKER_OTHER, USAGE_PATH, Settings, load_api_key, save_api_key)
from .echo import echoed, remove_echo
from .errors import UserError
from .gemini import Gemini, GeminiError, Usage
from .store import (NotFound, Store, clock, new_id, new_segment, show_version, start_redo, timestamp,
                    versions_of)
from .transcriber import Transcriber, apply_name_fixes, find_name_fixes

log = logging.getLogger(__name__)

TRACKS = {"me": SPEAKER_ME, "other": SPEAKER_OTHER}  # The speaker of each track of a recording
NO_INTERIM = dict.fromkeys(TRACKS, "")
# What a track's translation stream has not yet said in full: the translation, its source, and the start and end
# (recording seconds) it would have if it ended now.
NO_TRANSLATION_INTERIM = dict.fromkeys(TRACKS, ("", "", 0.0, 0.0))
# Seconds cancel() waits at most for the last words of the real-time transcription (realtime.END_TIMEOUT, and room)
FINISH_WAIT = 30.0
HEARD_KEEP = 200  # How many of the other side's utterances translated while recording are kept, to tell echo in mine


class Controller:
    """Every operation the UI can ask for. Failures the user should read are raised as UserError."""

    def __init__(self) -> None:
        self.settings = Settings()
        self.store = Store()
        self.usage = Usage(USAGE_PATH)
        self.gemini = Gemini(api_key=load_api_key, model=lambda: self.settings.get("model"), usage=self.usage)
        self.transcriber = Transcriber(self.store, self.gemini, self.settings)
        self._lock = threading.RLock()
        self._capture: Capture | None = None
        self._recording_sid: str | None = None
        # A recording being started: start() finds its devices without the lock, which a hanging audio
        # service could hold for long. stop() takes it away, which calls the start off.
        self._starting: object | None = None
        self._devices_read: dict | None = None  # The last list of devices read (devices())
        self._devices_failed = False  # Listing them has failed since they were last read
        self._summarizing: set[str] = set()
        self._translating: set[str] = set()
        self._fixing_names: set[str] = set()
        # Sessions whose recording is being cut into pieces, each with whether the pieces are to be
        # queued (a cancellation meanwhile turns it off, or takes the session out so that the cut is dropped).
        self._preparing: dict[str, dict] = {}
        # The real-time transcription of the recording: a stream per track, the words of each not yet
        # final, and the last time it was given up, for the screen to tell. Under its own lock, as audio
        # comes in on the aligner's thread, which must not wait for the one above.
        self._realtime_lock = threading.Lock()
        self._realtime: dict[str, realtime.Track] = {}
        self._realtime_round = 0  # Counts the streams started, so that one let go of is told apart.
        self._interim = dict(NO_INTERIM)
        self._realtime_notice: dict | None = None
        # Streams being let go of, per session, and the sessions whose recording has ended while theirs
        # deliver their last words (it is settled once they have: _finish(), which then sets the event).
        self._closing: dict[str, list[threading.Thread]] = {}
        self._finishing: dict[str, threading.Event] = {}
        self._finish_called_off: set[str] = set()  # Those whose transcription was called off meanwhile
        # The real-time translation of the recording, alike and under the same lock: a stream per track, the
        # target language, whether the recording removes echo, what each track has not yet said in full,
        # and the last time it was given up.
        # _heard keeps, per session, the source of the other side's translated utterances as (start, end,
        # source), to tell echo in mine: while the session is recorded, and until its streams have closed.
        # _translation_closing counts, per session, the streams let go of that are delivering their last
        # words; _held keeps, per round of streams being closed, my utterances that wait for the other
        # side's last ones (_close_translation()).
        self._translators: dict[str, realtime.Translator] = {}
        self._translation_round = 0
        self._translation_language: str | None = None
        self._translation_echo = False
        self._translation_interim = dict(NO_TRANSLATION_INTERIM)
        self._translation_notice: dict | None = None
        self._heard: dict[str, list[tuple[float, float, str]]] = {}
        self._translation_closing: dict[str, int] = {}
        self._held: dict[int, list[tuple]] = {}
        self._recover()

    # ---- Settings ----
    def set_api_key(self, key: str) -> dict:
        """Check the API key, then save it. It is saved even when the check cannot reach Google."""
        key = key.strip()
        if not key:
            raise UserError("API キーを保存できませんでした。キーが空です")
        ok = self.gemini.check_key(key)
        if ok is False:
            raise UserError("API キーを保存できませんでした。Google がこのキーを受け付けません")
        save_api_key(key)
        return {"checked": ok is True}

    # ---- Recording ----
    def start(self, title: str = "", memo: str = "", muted: dict | None = None) -> dict:
        """Create a session and start recording into it. Return the session.

        muted tells which tracks ("me", "other") start muted. The devices are found first, without the
        lock (state() goes on answering meanwhile); the session is created only once they are.
        """
        with self._lock:
            if self._capture is not None:
                raise UserError("録音を開始できませんでした。すでに録音中です")
            if self._starting is not None:
                raise UserError("録音を開始できませんでした。開始の途中です")
            if not self.gemini.available:
                raise UserError("録音を開始できませんでした。Gemini の API キーが設定されていません")
            ticket = self._starting = object()
            mic_id, speaker_id = self.settings.get("mic"), self.settings.get("speaker")
        try:
            try:
                devices = resolve(mic_id, speaker_id)
            except Hung as exc:
                raise UserError("録音を開始できませんでした。Windows の音声のデバイスが応答しません") from exc
            except Exception as exc:
                log.exception("cannot find the devices to record")
                raise UserError("録音を開始できませんでした。「自分の声」か「相手の声」のデバイスを開けません") from exc
            with self._lock:
                if self._starting is not ticket:
                    raise UserError("録音を開始できませんでした。開始の途中で停止しました")
                return self._begin(devices, title, memo, muted)
        finally:
            with self._lock:
                if self._starting is ticket:
                    self._starting = None

    def _begin(self, devices, title: str, memo: str, muted: dict | None) -> dict:
        """Create the session and start recording into it from devices (call with the lock held)."""
        muted = {key: bool(muted.get(key)) for key in ("me", "other")} if isinstance(muted, dict) else None
        live = self.settings.get("live")
        session = self.store.create(title, memo, self.settings.get("echo_removal"), live)
        sid = session["id"]
        if self.settings.get("realtime") and not self._realtime_blocked():
            self._realtime_start(sid)  # Before the capture, so that the stream hears it from the first word
        if self.settings.get("live_translate") and not self._translation_blocked():
            self._translation_start(sid, self.settings.get("live_language"))
        try:
            capture = Capture(self.store.audio_path(sid), devices,
                              self.settings.get("segment_seconds") if live else None,
                              on_segment=lambda start, end, mic, system: self._on_segment(sid, start, end, mic, system),
                              muted=muted, on_audio=self._on_audio)
            capture.start()
        except Exception as exc:
            log.exception("cannot start capture")
            self._detach_realtime()  # Nothing was streamed: a stream connects with the first audio.
            self._detach_translation()
            self.store.delete(sid)
            why = "保存先に書き込めません" if isinstance(exc, CannotWrite) else "「自分の声」か「相手の声」のデバイスを開けません"
            raise UserError(f"録音を開始できませんでした。{why}") from exc
        self._capture, self._recording_sid = capture, sid
        log.info("recording started: %s (%s)", sid, capture.device_names)
        return self.store.get(sid)

    def pause(self) -> None:
        """Pause the recording, if there is one."""
        with self._lock:
            if self._capture:
                self._capture.pause()
                for track in [*self._realtime_tracks().values(), *self._translation_tracks().values()]:
                    track.end()  # Its last words come in; on resuming, a new stream starts.

    def resume(self) -> None:
        """Resume the paused recording, if there is one."""
        with self._lock:
            if self._capture:
                self._capture.resume()

    def mute(self, me: bool | None = None, other: bool | None = None) -> None:
        """Mute or unmute a track of the recording, if there is one. None leaves a track as it is."""
        with self._lock:
            if self._capture:
                was = dict(self._capture.muted)
                self._capture.set_muted(me, other)
                for key, track in [*self._realtime_tracks().items(), *self._translation_tracks().items()]:
                    if self._capture.muted[key] and not was[key]:
                        track.end()  # As on pausing: on unmuting, a new stream starts.

    def set_realtime(self, on: bool) -> None:
        """Turn the real-time transcription on or off, for the recording if there is one and for the next ones."""
        on = bool(on)
        with self._lock:
            if on and self._capture is not None and not self._realtime_tracks():
                if self._realtime_blocked():
                    raise UserError("リアルタイムの文字起こしを始められませんでした。Gemini の無料枠の上限に達しています")
                self._realtime_start(self._recording_sid)
            elif not on and self._realtime_tracks():
                self._close_later(self._recording_sid, self._detach_realtime())
            self.settings.update({"realtime": on})

    def set_live_translate(self, on: bool | None = None, language: str | None = None) -> None:
        """Turn the real-time translation on or off, for the recording if there is one and for the next ones.

        language is the target, a key of LANGUAGES (None keeps the last one). Changing it while the
        recording is translated starts new streams with the new target. on None changes only the target:
        the translation stays on or off, and so does the setting (kept while out of quota, for instance).
        """
        on = None if on is None else bool(on)
        if language is not None and (not isinstance(language, str) or language not in LANGUAGES):
            raise UserError("リアルタイムの翻訳を切り替えられませんでした。訳す先の言語が分かりません")
        with self._lock:
            language = language or self.settings.get("live_language")
            running = self._translation_tracks()
            if self._capture is not None:
                sid = self._recording_sid
                want = bool(running) if on is None else on
                if want and (not running or language != self._translation_language):
                    if self._translation_blocked():
                        raise UserError("リアルタイムの翻訳を始められませんでした。Gemini の無料枠の上限に達しています")
                    self._close_translation(sid, *self._detach_translation())
                    self._translation_start(sid, language)
                elif not want and running:
                    self._close_translation(sid, *self._detach_translation())
            changes = {"live_language": language} if on is None else {"live_translate": on, "live_language": language}
            self.settings.update(changes)

    def stop(self) -> None:
        """Stop recording, if there is one, or call off one being started.

        The session is ended even if the recording cannot be closed.
        """
        with self._lock:
            if self._capture is None:
                self._starting = None  # A start still finding its devices is called off.
                return
            capture, sid = self._capture, self._recording_sid
            self._capture, self._recording_sid = None, None
            tracks = self._detach_realtime()
            # The last words of its translation are added to the session as they come in.
            self._close_translation(sid, *self._detach_translation())
            # Its last words still come in once the recording has ended (stopping does not wait for them).
            finishing = bool(tracks or self._closing.get(sid))
            if finishing:
                self._finishing[sid] = threading.Event()
        try:
            rest = capture.stop()
        except Exception as exc:  # The last write failed (a full disk, for example).
            log.exception("cannot close the recording of %s", sid)
            try:
                self._close(sid, capture.seconds)
                if finishing:
                    self._start_finish(sid, tracks, queue=True)
                else:
                    self._queue_rest(sid)
            except Exception:  # noqa: BLE001  The same cause may stop this save too; startup recovers the session.
                log.exception("cannot end the session %s", sid)
                self._drop_finish(sid, tracks)
            raise UserError("録音を最後まで保存できませんでした。保存先に書き込めません") from exc
        if rest is None:  # Not transcribed while recording: the whole file is cut into pieces now.
            end = capture.seconds
            # So that the session is never seen ended, without segments and neither being cut nor finishing.
            with self._lock:
                try:
                    self.store.mutate(sid, lambda s: s.update(status="done", duration=round(end, 2)))
                except Exception:
                    self._drop_finish(sid, tracks)
                    raise
                if finishing:  # The words transcribed in real time first become a version (_finish()).
                    self._start_finish(sid, tracks, queue=True)
                else:  # Also when those streams were turned off and closed before the stop
                    self._queue_rest(sid)
        else:
            # The remainder becomes the last segment, in the same save that ends the session: the transcriber
            # completes the transcript on the last segment of an ended session, so there must always be one.
            start, end, mic, system = rest
            seg = new_segment(start, end)
            try:
                self.store.mutate(sid, lambda s: (s["segments"].append(seg), s.update(status="done", duration=round(end, 2))))
            except Exception:
                self._drop_finish(sid, tracks)
                raise
            self.transcriber.submit(sid, seg["id"], (mic, system))
            if finishing:
                self._start_finish(sid, tracks, queue=False)
        log.info("recording stopped: %s (%s)", sid, clock(end))

    def _on_segment(self, sid: str, start: float, end: float, mic, system) -> None:
        seg = new_segment(start, end)
        self.store.mutate(sid, lambda s: (s["segments"].append(seg), s.update(duration=seg["end"])))
        self.transcriber.submit(sid, seg["id"], (mic, system))

    # ---- Real-time transcription ----
    def _realtime_tracks(self) -> dict[str, realtime.Track]:
        """Return the streams of the recording, by track (none while it is off)."""
        with self._realtime_lock:
            return dict(self._realtime)

    def _realtime_blocked(self) -> bool:
        """Whether Google has said the real-time model is out of quota (until the daily counts reset)."""
        return REALTIME_MODEL["id"] in self.usage.blocked()

    def _realtime_start(self, sid: str) -> None:
        """Start a stream for each track. Each connects with the first audio it is given."""
        with self._realtime_lock:
            self._realtime_round += 1
            n = self._realtime_round
            self._realtime = {key: realtime.Track(
                load_api_key,
                on_interim=lambda text, key=key: self._on_interim(n, key, text),
                on_final=lambda start, end, text, key=key: self._on_final(sid, key, start, end, text),
                on_failed=lambda message: self._on_realtime_failed(sid, n, message),
                on_quota=lambda: self.usage.stream_exhausted(REALTIME_MODEL["id"]),
            ) for key in TRACKS}
            self._interim = dict(NO_INTERIM)
        log.info("real-time transcription started: %s", sid)

    def _detach_realtime(self) -> dict[str, realtime.Track]:
        """Take the streams away from the recording, and return them (to be closed: _close_later() or _finish())."""
        with self._realtime_lock:
            tracks, self._realtime = self._realtime, {}
            self._interim = dict(NO_INTERIM)
        return tracks

    @staticmethod
    def _close_tracks(tracks: dict[str, realtime.Track]) -> float:
        """Close streams, once their last words have come in. Return the seconds of audio they streamed."""
        for track in tracks.values():  # Both are ended first, so that their last words come in together.
            track.end()
        for track in tracks.values():
            track.close()
        return sum(track.seconds_sent for track in tracks.values())

    def _close_later(self, sid: str, tracks: dict[str, realtime.Track]) -> None:
        """Close streams let go of while recording goes on, in the background."""
        def run() -> None:
            try:
                self.usage.stream(REALTIME_MODEL["id"], self._close_tracks(tracks))
            except Exception:  # noqa: BLE001
                log.exception("cannot close the real-time transcription of %s", sid)
            finally:
                with self._lock:
                    self._closing[sid].remove(thread)
                    if not self._closing[sid]:
                        del self._closing[sid]

        thread = threading.Thread(target=run, name="realtime-close", daemon=True)
        with self._lock:  # Started under the lock, so that _finish() never finds it listed but not started
            self._closing.setdefault(sid, []).append(thread)
            thread.start()

    def _drop_finish(self, sid: str, tracks: dict[str, realtime.Track]) -> None:
        """Give up settling an ended recording whose session could not be saved (startup settles it)."""
        with self._lock:
            settled = self._finishing.pop(sid, None)
            self._finish_called_off.discard(sid)
        if settled is not None:
            settled.set()
            self._close_later(sid, tracks)

    def _start_finish(self, sid: str, tracks: dict[str, realtime.Track], queue: bool) -> None:
        threading.Thread(target=self._finish, args=(sid, tracks, queue), name="realtime-finish", daemon=True).start()

    def _finish(self, sid: str, tracks: dict[str, realtime.Track], queue: bool) -> None:
        """Wait for the last words of an ended recording's streams, then queue what is left (if queue).

        A recording not transcribed while it went on is settled then: its words transcribed in real
        time become a version, and it is transcribed again (_queue_rest()).
        """
        try:
            self.usage.stream(REALTIME_MODEL["id"], self._close_tracks(tracks))
            with self._lock:
                others = list(self._closing.get(sid, []))
            for thread in others:
                thread.join()
        except Exception:  # noqa: BLE001
            log.exception("cannot close the real-time transcription of %s", sid)
        finally:
            with self._lock:
                settled = self._finishing.pop(sid, None)
                called_off = sid in self._finish_called_off
                self._finish_called_off.discard(sid)
                try:
                    if called_off:  # As cancel() does: the transcript so far stays, nothing more is queued.
                        if not self.store.get(sid)["segments"]:
                            self._settle(sid, redo=False)
                        if not self.store.get(sid)["segments"]:  # No words came: cut, so that there are segments to retry.
                            self._prepare(sid, queue=False)
                    elif queue:
                        self._queue_rest(sid)
                except (NotFound, OSError):
                    pass
                except Exception:  # noqa: BLE001  Startup tries again.
                    log.exception("cannot queue %s", sid)
            if settled is not None:
                settled.set()

    def _settle(self, sid: str, redo: bool = True) -> None:
        """Make the first version of an ended recording out of its words transcribed in real time.

        This is for a recording not transcribed while it went on; nothing happens if it has no such
        words. If redo, a re-transcription is started as well: the new version is to be cut and
        queued next (_prepare()), and calling it off shows the first again.
        """
        try:  # They were made while recording, which may be long ago when startup settles the session.
            made = datetime.fromtimestamp(self.store.audio_path(sid).stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            made = timestamp()

        def apply(s: dict) -> None:
            quick = [u for u in s["utterances"] if u["segment"] is None]
            if s["live"] or s["segments"] or not quick:
                return
            seg = {**new_segment(0.0, s["duration"]), "status": "done", "model": REALTIME_MODEL["id"]}
            for u in quick:
                u["segment"] = seg["id"]
            s.update(segments=[seg], transcribed_at=made)
            if redo:
                start_redo(s)

        self.store.mutate(sid, apply)

    def _on_audio(self, at: float, heard: dict) -> None:
        """Hand the audio just recorded to the streams (on the aligner's thread: it returns at once)."""
        for tracks in (self._realtime_tracks(), self._translation_tracks()):
            for key, samples in heard.items():
                if key in tracks:
                    tracks[key].send(samples, at)

    def _on_interim(self, n: int, key: str, text: str) -> None:
        with self._realtime_lock:
            if n == self._realtime_round and self._realtime:  # Not from a stream let go of
                self._interim[key] = text

    def _on_final(self, sid: str, key: str, start: float, end: float, text: str) -> None:
        """Write words a stream has made final into the session, as an utterance transcribed in real time.

        They stand in where the recording has not been transcribed yet: words over the stretch of a
        segment already done are dropped.
        """
        text = text.strip()
        if not text:
            return
        u = {"id": new_id(), "segment": None, "speaker": TRACKS[key], "start": round(start, 2),
             "end": round(max(start, end), 2), "text": text, "quick": True}

        def apply(s: dict) -> None:
            if any(seg["status"] in ("done", "silent") and seg["start"] <= u["start"] < seg["end"]
                   for seg in s["segments"]):
                return
            s["utterances"].append(u)
            s["utterances"].sort(key=lambda x: x["start"])
            if s["echo_removal"]:
                s["utterances"] = remove_echo(s["utterances"], u["start"], u["end"],
                                              self.settings.get("echo_window"), self.settings.get("echo_threshold"))

        try:
            self.store.mutate(sid, apply)
        except (NotFound, OSError):
            pass

    def _on_realtime_failed(self, sid: str, n: int, message: str) -> None:
        """A stream gave up: the real-time transcription stops for this recording, and the screen tells why."""
        with self._realtime_lock:
            if n != self._realtime_round or not self._realtime:  # The other stream has told it already, or it was let go of.
                return
            tracks, self._realtime = self._realtime, {}
            self._interim = dict(NO_INTERIM)
            self._realtime_notice = {"seq": n, "text": message}
        log.warning("real-time transcription of %s stopped: %s", sid, message)
        # Not on this thread, which a stream called: _close_later() waits for the lock, whose holder
        # may be waiting for that stream to end (pause(), mute()).
        threading.Thread(target=self._close_later, args=(sid, tracks), name="realtime-close", daemon=True).start()

    def _realtime_state(self) -> dict:
        """What the screen shows of the real-time transcription of the recording.

        status tells, per track, whether its stream is connecting or connected (realtime.Track.status);
        interim holds the words of each not yet final; notice is the last time it was given up.
        """
        with self._realtime_lock:
            return {"on": bool(self._realtime), "status": {key: t.status for key, t in self._realtime.items()},
                    "interim": dict(self._interim), "notice": self._realtime_notice}

    # ---- Real-time translation ----
    def _translation_tracks(self) -> dict[str, realtime.Translator]:
        """Return the translation streams of the recording, by track (none while it is off)."""
        with self._realtime_lock:
            return dict(self._translators)

    def _translation_blocked(self) -> bool:
        """Whether Google has said the live translation model is out of quota (until the daily counts reset)."""
        return LIVE_TRANSLATE_MODEL["id"] in self.usage.blocked()

    def _translation_start(self, sid: str, language: str) -> None:
        """Start a translation stream into language for each track. Each connects with the first audio it is given."""
        echo = self.store.get(sid)["echo_removal"]
        with self._realtime_lock:
            self._translation_round += 1
            n = self._translation_round
            self._translators = {key: realtime.Translator(
                load_api_key, language,
                on_interim=lambda text, source="", start=0.0, end=0.0, key=key: self._on_translation_interim(
                    n, key, text, source, start, end),
                on_utterance=lambda start, end, source, text, key=key: self._on_translation_utterance(
                    sid, n, language, key, start, end, source, text),
                on_failed=lambda message: self._on_translation_failed(sid, n, message),
                on_quota=lambda: self.usage.stream_exhausted(LIVE_TRANSLATE_MODEL["id"]),
            ) for key in TRACKS}
            self._translation_language = language
            self._translation_echo = echo
            self._translation_interim = dict(NO_TRANSLATION_INTERIM)
        log.info("real-time translation into %s started: %s", language, sid)

    def _detach_translation(self) -> tuple[int, dict[str, realtime.Translator]]:
        """Take the translation streams away from the recording, and return their round and them by track.

        They are to be closed: _close_translation().
        """
        with self._realtime_lock:
            tracks, self._translators = self._translators, {}
            self._translation_interim = dict(NO_TRANSLATION_INTERIM)
            return self._translation_round, tracks

    def _close_translation(self, sid: str, n: int, tracks: dict[str, realtime.Translator]) -> None:
        """Close the translation streams (round n) of session sid in the background, once their last utterances are in.

        Nothing waits for them: their utterances are added to the session whenever they come, and the
        session tells it is settling meanwhile (session()). Both streams end at once; my utterances are
        held until the other side's stream has delivered its last ones, against which echo in mine is told.
        """
        if not tracks:
            with self._realtime_lock:  # Switched off before the recording ended: no stream is left to forget it.
                if sid != self._recording_sid and sid not in self._translation_closing:
                    self._heard.pop(sid, None)
            return
        with self._realtime_lock:
            self._held[n] = []
            self._translation_closing[sid] = self._translation_closing.get(sid, 0) + 1

        def run() -> None:
            try:
                for track in tracks.values():
                    track.end()
                tracks["other"].close()
            except Exception:  # noqa: BLE001
                log.exception("cannot close the real-time translation")
            finally:
                with self._realtime_lock:
                    held = self._held.pop(n, [])
                for args in held:
                    self._on_translation_utterance(*args)
            try:
                tracks["me"].close()
                self.usage.stream(LIVE_TRANSLATE_MODEL["id"], sum(track.seconds_sent for track in tracks.values()))
            except Exception:  # noqa: BLE001
                log.exception("cannot close the real-time translation")
            finally:
                with self._realtime_lock:
                    self._translation_closing[sid] -= 1
                    if not self._translation_closing[sid]:
                        del self._translation_closing[sid]
                        if sid != self._recording_sid:  # Nothing is left to tell echo in.
                            self._heard.pop(sid, None)

        threading.Thread(target=run, name="translation-close", daemon=True).start()

    def _on_translation_interim(self, n: int, key: str, text: str, source: str, start: float, end: float) -> None:
        with self._realtime_lock:
            if n == self._translation_round and self._translators:  # Not from a stream let go of
                self._translation_interim[key] = (text, source, start, end)

    def _heard_around(self, sid: str, start: float, end: float, attached: bool) -> str:
        """The source of what the other side said around start to end (recording seconds), to tell echo in mine.

        attached: from the streams the recording has now, so that what the other side is saying right
        now (not yet put together, or not yet translated) counts too. Call with _realtime_lock held.
        """
        window = self.settings.get("echo_window")
        around = "".join(said for a, b, said in self._heard.get(sid, []) if b >= start - window and a <= end + window)
        if attached:
            around += self._translation_interim["other"][1]
        return around

    def _on_translation_utterance(self, sid: str, n: int, language: str, key: str, start: float, end: float,
                                  source: str, text: str) -> None:
        """Add an utterance a translation stream has put together to the session's translation.

        The translation is one made while recording (live) in the stream's language: the first such
        utterance replaces a translation in another language or made from the transcript, while that
        recording goes on and the stream is the latest. Later ones are added to it; an utterance from a
        stream let go of that fits neither is dropped. Mine is dropped too if its source echoes what the
        other side said around it (if the session removes echo): a translation cannot be cut. While the
        streams of round n close, mine waits for the other side's last words (_close_translation()).
        """
        text = text.strip()
        if not text:
            return
        u = {"start": round(start, 2), "end": round(max(start, end), 2), "speaker": TRACKS[key], "text": text}
        threshold = self.settings.get("echo_threshold")
        with self._realtime_lock:
            if key == "me" and n in self._held:
                self._held[n].append((sid, n, language, key, start, end, source, text))
                return
            latest = n == self._translation_round
            if key == "other":
                heard = self._heard.setdefault(sid, [])
                heard.append((u["start"], u["end"], source))
                del heard[:-HEARD_KEEP]
                around = ""
            else:
                around = self._heard_around(sid, u["start"], u["end"], latest and bool(self._translators))
        replace = latest and sid == self._recording_sid

        def apply(s: dict) -> None:
            if key == "me" and s["echo_removal"] and echoed(source, around, threshold):
                log.info("echo dropped from the translation at %.1fs: %d characters", u["start"], len(source))
                return
            t = s["translation"]
            if t is not None and t["live"] and t["language"] == language:
                t["utterances"].append(u)
                t["utterances"].sort(key=lambda x: x["start"])
            elif t is None or replace:
                s["translation"] = {"language": language, "utterances": [u], "models": [LIVE_TRANSLATE_MODEL["id"]],
                                    "created_at": timestamp(), "error": None, "live": True}

        try:
            self.store.mutate(sid, apply)
        except (NotFound, OSError):
            pass

    def _on_translation_failed(self, sid: str, n: int, message: str) -> None:
        """A translation stream gave up: real-time translation stops for this recording, and the screen tells why."""
        with self._realtime_lock:
            if n != self._translation_round or not self._translators:  # Told already, or let go of
                return
            tracks, self._translators = self._translators, {}
            self._translation_interim = dict(NO_TRANSLATION_INTERIM)
            self._translation_notice = {"seq": n, "text": message}
        log.warning("real-time translation of %s stopped: %s", sid, message)
        self._close_translation(sid, n, tracks)  # On a thread of its own: this one is a stream's.

    def _translation_state(self, sid: str) -> dict:
        """What the screen shows of the real-time translation of the recording sid, as _realtime_state() does.

        language is the target of the streams, or the one they would start with while off. interim leaves
        out mine while it echoes what the other side said around it (if the recording removes echo), as
        it would be dropped once said in full (_on_translation_utterance()). That is judged at every call,
        so that it goes as soon as the other side's words that it echoes come in.
        """
        language, threshold = self.settings.get("live_language"), self.settings.get("echo_threshold")
        with self._realtime_lock:
            on = bool(self._translators)
            interim = {key: words[0] for key, words in self._translation_interim.items()}
            text, source, start, end = self._translation_interim["me"]
            if text and self._translation_echo and echoed(source, self._heard_around(sid, start, end, True), threshold):
                interim["me"] = ""
            return {"on": on, "language": self._translation_language if on else language,
                    "status": {key: t.status for key, t in self._translators.items()},
                    "interim": interim, "notice": self._translation_notice}

    # ---- State ----
    def state(self) -> dict:
        """Return what the UI polls: the live recording, whether a key is set, and the model in use.

        levels, in the recording, tells which devices have been lost (errors), which hand over no audio
        (waiting: Capture._watch()), and whether my microphone gives nothing but silence (silent). starting
        tells that a recording is being started (start() is finding its devices).
        """
        with self._lock:
            capture, sid, starting = self._capture, self._recording_sid, self._starting is not None
        rec = None
        if capture is not None:
            rec = {"session": sid, "seconds": capture.seconds, "paused": capture.paused,
                   "levels": capture.levels(), "devices": capture.device_names,
                   "muted": dict(capture.muted), "live": capture.live, "realtime": self._realtime_state(),
                   "translation": self._translation_state(sid)}
        return {"recording": rec, "starting": starting, "has_key": self.gemini.available, "model": self.gemini.status()}

    def recording(self) -> bool:
        """Whether a recording goes on or is being started. Unlike state(), it costs nothing to ask."""
        with self._lock:
            return self._capture is not None or self._starting is not None

    def session(self, sid: str) -> dict:
        """Return a session together with the work in progress on it.

        The other versions of the transcript stay behind (each is as large as the transcript):
        versions tells how many there are with the shown one, version which of them is shown,
        can_move whether another can be shown now, and redoing whether the shown one is a
        re-transcription yet to complete. settling tells that real-time streams let go of (at the stop, or
        turned off) are still writing their last words into it.
        """
        s = self.store.get(sid)
        s["versions"] = len(s["versions"]) + 1
        s["redoing"] = s.pop("redo_from") is not None
        with self._realtime_lock:
            translating = sid in self._translation_closing
        with self._lock:
            s["settling"] = translating or sid in self._finishing or sid in self._closing
            if self._settles(sid, s):  # Its words transcribed in real time are about to become a version, and be redone.
                s["redoing"] = True
            s["pending"] = self.transcriber.pending(sid)
            s["preparing"] = sid in self._preparing or (sid in self._finishing and not s["live"])
            s["summarizing"] = sid in self._summarizing
            s["translating"] = sid in self._translating
            s["fixing_names"] = sid in self._fixing_names
            s["can_move"] = s["versions"] > 1 and not self._in_progress(sid)
        return s

    def _settles(self, sid: str, s: dict) -> bool:
        """Whether the last words of an ended recording's real-time transcription are still coming in.

        Once they are in, they become a version, and the recording is transcribed again unless that
        was called off (_finish()). Call with the lock held.
        """
        return (sid in self._finishing and not s["live"]
                and any(u["segment"] is None for u in s["utterances"]))

    def _in_progress(self, sid: str) -> bool:
        """Whether the session's transcript is still being made (call with the lock held)."""
        return bool(sid == self._recording_sid or self.transcriber.pending(sid)
                    or sid in self._fixing_names or sid in self._preparing or sid in self._finishing)

    def devices(self) -> dict:
        """Return the microphones and output devices to choose from.

        If the audio service does not answer, or fails, the last list read (or an empty one) is returned,
        with unavailable set, so that the screen can tell it.
        """
        try:
            found = list_devices()
        except Hung:
            pass
        except Exception:  # noqa: BLE001
            if not self._devices_failed:  # Logged once until it succeeds: the screen asks every few seconds.
                log.exception("cannot list the devices")
            self._devices_failed = True
        else:
            self._devices_read, self._devices_failed = found, False
            return {**found, "unavailable": False}
        empty = {"mics": [], "speakers": [], "default_mic": None, "default_speaker": None}
        return {**(self._devices_read or empty), "unavailable": True}

    # ---- Editing a session ----
    def update_session(self, sid: str, changes: dict) -> dict:
        """Apply edits to the title, the memo and utterances (text, speaker). Return the session.

        An utterance whose text is emptied is removed.
        """
        def apply(s: dict) -> None:
            for key in ("title", "memo"):
                if key in changes:
                    s[key] = str(changes[key]).strip()
            for edit in changes.get("utterances", []):
                u = next((u for u in s["utterances"] if u["id"] == edit.get("id")), None)
                if u is None:
                    continue
                if "text" in edit:
                    u["text"] = str(edit["text"]).strip()
                if edit.get("speaker") in (SPEAKER_ME, SPEAKER_OTHER):
                    u["speaker"] = edit["speaker"]
            s["utterances"] = [u for u in s["utterances"] if u["text"]]
        self.store.mutate(sid, apply)
        return self.session(sid)

    def delete_session(self, sid: str) -> None:
        """Delete a session, unless it is the one being recorded."""
        with self._lock:
            if sid == self._recording_sid:
                raise UserError("削除できませんでした。録音中の記録です")
        self.store.delete(sid)

    def retry(self, sid: str) -> int:
        """Put the failed and the stopped segments back in the queue. Return how many."""
        again = self.store.mutate(sid, lambda s: [
            seg.update(status="queued", error=None) or seg["id"]
            for seg in s["segments"] if seg["status"] in ("error", "stopped")
        ])
        for seg_id in again:
            self.transcriber.submit(sid, seg_id)
        return len(again)

    def retranscribe(self, sid: str) -> None:
        """Transcribe the whole recording again with the current title and memo, in long pieces.

        The transcript so far stays as a version (switch_version() and cancel() bring it back). The new one
        is added after the last version and starts empty.
        """
        with self._lock:
            if sid == self._recording_sid:
                raise UserError("作り直せませんでした。この記録はまだ録音中です")
            if self._in_progress(sid):
                raise UserError("作り直せませんでした。文字起こしの途中です")
            self.store.get(sid)  # Raises if there is no such session.
            try:
                sf.info(str(self.store.audio_path(sid)))
            except Exception as exc:
                log.exception("cannot read audio of %s", sid)
                raise UserError("作り直せませんでした。録音のファイルを読めません") from exc
            self.store.mutate(sid, start_redo)
            self._prepare(sid)

    def cancel(self, sid: str) -> bool:
        """Call off the transcription of a session. Return whether another version was put back.

        A re-transcription is undone: its transcript goes, and the version shown when it started is
        shown again. Otherwise the segments not yet transcribed are marked "stopped", and a retry
        takes them up again.
        """
        with self._lock:
            if sid == self._recording_sid:
                raise UserError("中止できませんでした。この記録はまだ録音中です")
            settled = None
            if sid in self._finishing:
                # Its words transcribed in real time still become a version, but nothing is transcribed after them.
                self._finish_called_off.add(sid)
                if self._settles(sid, self.store.get(sid)):
                    settled = self._finishing[sid]
        if settled is not None:
            settled.wait(FINISH_WAIT)  # The answer comes once that version is the one shown.
            return True
        with self._lock:
            # First the transcriber, then the session: no result can land after the change below (transcriber.py).
            self.transcriber.cancel(sid)

            def apply(s: dict) -> bool:
                if s["redo_from"] is not None:
                    versions = versions_of(s)
                    del versions[s["version"]]
                    show_version(s, versions, s["redo_from"])
                    s["redo_from"] = None
                    return True
                for seg in s["segments"]:
                    if seg["status"] in ("queued", "working"):
                        seg.update(status="stopped", error=None)
                return False

            restored = self.store.mutate(sid, apply)
            if restored:
                self._preparing.pop(sid, None)  # A cut in progress finds itself dropped.
            elif sid in self._preparing:
                # The pieces are still cut, so that the recording has segments to retry, but they are not queued.
                self._preparing[sid]["queue"] = False
            return restored

    def switch_version(self, sid: str, index: int) -> None:
        """Show the version of the transcript at index (from 0, in the order they were made).

        The one shown so far is kept as it is, edits and all. A re-transcription that did not
        complete (some piece failed) becomes a version like the others.
        """
        with self._lock:
            if self._in_progress(sid):
                raise UserError("版を切り替えられませんでした。文字起こしの途中です")

            def apply(s: dict) -> bool:
                versions = versions_of(s)
                if type(index) is not int or not 0 <= index < len(versions):
                    return False
                show_version(s, versions, index)
                s["redo_from"] = None
                return True

            if not self.store.mutate(sid, apply):
                raise UserError("版を切り替えられませんでした。その版の文字起こしはありません")

    def delete_version(self, sid: str, index: int) -> None:
        """Delete the version of the transcript shown, at index (from 0), edits and all.

        Then the one before it is shown (the one after, if it was the first). The copies of session.json
        kept from older shapes go too, as they hold it (Store.drop_backups()): first, so that the words deleted
        are left nowhere; if the session cannot be saved after that, the version stays without the copies.
        The translation and the summary stay: they belong to no version.
        """
        with self._lock:
            if self._in_progress(sid):
                raise UserError("版を削除できませんでした。文字起こしの途中です")
            s = self.store.get(sid)
            if type(index) is not int or index != s["version"]:
                raise UserError("版を削除できませんでした。その版の文字起こしはありません")
            if not s["versions"]:
                raise UserError("版を削除できませんでした。ほかに版がありません")
            try:  # First, so that a failure leaves the version where it was
                self.store.drop_backups(sid)
            except OSError as exc:
                log.exception("cannot delete the old copies of %s", sid)
                raise UserError("版を削除できませんでした。ほかのアプリが記録のファイルを使っています") from exc

            def apply(s: dict) -> None:
                versions = versions_of(s)
                del versions[index]
                show_version(s, versions, max(0, index - 1))
                s["redo_from"] = None

            try:
                self.store.mutate(sid, apply, strict=True)
            except OSError as exc:
                raise UserError("版を削除できませんでした。記録のファイルに書き込めません") from exc
            log.info("version %d of %s deleted", index, sid)

    def _prepare(self, sid: str, queue: bool = True) -> None:
        """Cut the recording of an ended session into long pieces and queue them (if queue), in the background.

        Cutting an hour takes seconds. session() tells that it is going on. A session that has segments
        already (a version of words transcribed in real time) is left as it is.
        """
        ticket = {"queue": queue}
        with self._lock:
            self._preparing[sid] = ticket
        threading.Thread(target=self._cut, args=(sid, ticket), daemon=True).start()

    def _cut(self, sid: str, ticket: dict) -> None:
        try:
            try:
                spans = split(self.store.audio_path(sid), BATCH_SECONDS)
            except Exception:  # noqa: BLE001
                log.exception("cannot split audio of %s", sid)
                spans = None

            def apply(s: dict) -> list[str]:
                if s["segments"]:  # Settled into a version without a redo (_finish())
                    return []
                # A file that cannot be read becomes one piece: an ended recording always has a segment.
                # Reading it fails again in the transcriber, which shows as that segment's failure.
                s["segments"] = [new_segment(start, end) for start, end in spans or [(0.0, s["duration"])]]
                if ticket["queue"]:
                    return [seg["id"] for seg in s["segments"]]
                for seg in s["segments"]:
                    seg["status"] = "stopped"
                return []

            with self._lock:  # Held over the save and the queueing, so that a cancellation comes before or after both.
                if self._preparing.get(sid) is ticket:
                    for seg_id in self.store.mutate(sid, apply):
                        self.transcriber.submit(sid, seg_id)
        except (NotFound, OSError):
            pass
        except Exception:  # noqa: BLE001
            log.exception("cannot prepare %s", sid)
        finally:
            with self._lock:
                if self._preparing.get(sid) is ticket:
                    del self._preparing[sid]

    def fix_names(self, sid: str) -> None:
        """Redo, in the background, only the proper-noun fix that was skipped (the transcript is not redone)."""
        with self._lock:
            if sid in self._fixing_names:
                return
            if self._in_progress(sid):
                raise UserError("固有名詞を直せませんでした。文字起こしの途中です")
            self.store.get(sid)  # Raises if there is no such session.
            self._fixing_names.add(sid)
        threading.Thread(target=self._fix_names, args=(sid,), daemon=True).start()

    def _fix_names(self, sid: str) -> None:
        try:
            session = self.store.get(sid)
            fixes, error = find_name_fixes(self.gemini, session, session["utterances"])
            self.store.mutate(sid, lambda s: apply_name_fixes(s, fixes, error))
        except (NotFound, OSError):
            pass
        except Exception:  # noqa: BLE001
            log.exception("name fixes failed")
        finally:
            with self._lock:
                self._fixing_names.discard(sid)

    # ---- Translation ----
    def translate(self, sid: str, language: str) -> None:
        """Make the translation into language, a key of LANGUAGES, in the background.

        session() tells that it is being made.
        """
        if not isinstance(language, str) or language not in LANGUAGES:
            raise UserError("翻訳できませんでした。訳す先の言語が分かりません")
        with self._lock:
            if sid in self._translating:
                return
            session = self.store.get(sid)
            if not session["utterances"]:
                raise UserError("翻訳できませんでした。文字起こしがまだありません")
            self._translating.add(sid)
        threading.Thread(target=self._translate, args=(sid, session, language), daemon=True).start()

    def _translate(self, sid: str, session: dict, language: str) -> None:
        error = None
        source = session["utterances"]
        try:
            texts, models = self.gemini.translate([f"{u['speaker']}: {u['text']}" for u in source], language,
                                                  session["title"], session["memo"])
            translation = {
                "language": language,
                "utterances": [{"start": u["start"], "speaker": u["speaker"], "text": text}
                               for u, text in zip(source, texts)],
                "models": models, "created_at": timestamp(), "error": None, "live": False,
            }
        except GeminiError as exc:
            error = str(exc)
        except Exception:  # noqa: BLE001
            log.exception("translation failed")
            error = "翻訳に失敗しました。もう一度試してください"
        if error:  # The translation made before, if any, stays; only the reason is added to it.
            old = session["translation"] or {"language": language, "utterances": [], "models": [], "created_at": None,
                                             "live": False}
            translation = {**old, "error": error}
        try:
            self.store.mutate(sid, lambda s: s.update(translation=translation))
        except (NotFound, OSError):
            pass
        finally:
            with self._lock:
                self._translating.discard(sid)

    # ---- Summary ----
    def summarize(self, sid: str) -> None:
        """Make the summary in the background. session() tells that it is being made."""
        with self._lock:
            if sid in self._summarizing:
                return
            session = self.store.get(sid)
            if not session["utterances"]:
                raise UserError("要約できませんでした。文字起こしがまだありません")
            self._summarizing.add(sid)
        threading.Thread(target=self._summarize, args=(sid, session), daemon=True).start()

    def _summarize(self, sid: str, session: dict) -> None:
        title, error = "", None
        transcript = "\n".join(f"[{clock(u['start'])}] {u['speaker']}: {u['text']}" for u in session["utterances"])
        try:
            text, model, title = self.gemini.summarize(transcript, session["title"], session["memo"])
            summary = {"text": text.strip(), "model": model, "created_at": timestamp(), "error": None}
        except GeminiError as exc:
            error = str(exc)
        except Exception:  # noqa: BLE001
            log.exception("summary failed")
            error = "要約に失敗しました。もう一度試してください"
        if error:  # The summary made before, if any, stays; only the reason is added to it.
            old = session.get("summary") or {}
            summary = {**old, "text": old.get("text", ""), "error": error}
        try:
            def apply(s: dict) -> None:
                s["summary"] = summary
                if title and not s["title"]:  # A title written while the summary was being made wins.
                    s["title"] = title

            self.store.mutate(sid, apply)
        except (NotFound, OSError):
            pass
        finally:
            with self._lock:
                self._summarizing.discard(sid)

    # ---- Startup and shutdown ----
    def _recover(self) -> None:
        """Close sessions a crash left as "recording", and queue what was left unprocessed."""
        for item in self.store.list():
            sid = item["id"]
            if item["status"] == "recording":
                self._close(sid, item["duration"])
                log.info("recovered interrupted session %s", sid)
            self._queue_rest(sid)

    def _close(self, sid: str, seconds: float) -> None:
        """End a session whose recording did not end cleanly, going by what its file holds.

        seconds is the length to take if the file cannot tell. What is left is still to be queued (_queue_rest).
        """
        try:
            seconds = sf.info(str(self.store.audio_path(sid))).frames / SAMPLE_RATE
        except Exception:  # noqa: BLE001
            pass

        def apply(s: dict) -> None:
            last = max((seg["end"] for seg in s["segments"]), default=0.0)
            # As in stop(): what was recorded after the last cut becomes the last segment, if anything was.
            if s["live"] and seconds > last:
                s["segments"].append(new_segment(last, seconds))
            s.update(status="done", duration=round(seconds, 2))

        self.store.mutate(sid, apply)

    def _queue_rest(self, sid: str) -> None:
        """Queue the segments of a session that are still to be transcribed.

        An ended session without segments was interrupted before its recording was cut (one not
        transcribed while recording, or a re-transcription): it is cut now, once the words transcribed
        in real time, if any, have become a version. One that recorded nothing (0 s) is left without segments.
        """
        session = self.store.get(sid)
        if not session["segments"] and session["duration"] > 0:
            self._settle(sid)
            self._prepare(sid)
        for seg in session["segments"]:
            if seg["status"] in ("queued", "working"):
                self.transcriber.submit(sid, seg["id"])

    def shutdown(self) -> None:
        """Stop recording and the transcription thread."""
        try:
            self.stop()
        except UserError:
            pass  # stop() has logged it and ended the session; nobody is left to read the message.
        finally:
            self.transcriber.stop()
