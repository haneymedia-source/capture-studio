"""Recording the microphone and the computer's own sound, each to its own file.

Every block is checked against the clock, so a gap or a slow sound card can't push
the sound away from the picture, even in a long recording.
"""
import collections
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ["SD_ENABLE_ASIO"] = "1"      # the audio library only offers ASIO if this is set first
import numpy as np

from base import WINDOWS, Oops, ff, log

OURS = re.compile(r"m-?audio|m-?track", re.I)


class Track:
    """One sound being written down."""

    def __init__(self, path, rate, channels, late=0.0):
        self.path, self.rate, self.channels, self.late = path, rate, channels, late
        self.started, self.count, self.points, self.filled = None, 0, [], 0.0
        self.blocks, self.file = queue.Queue(), open(path, "wb")
        self.writer = threading.Thread(target=self._write, daemon=True)
        self.writer.start()

    def add(self, block, at):
        """block is frames x channels; at is the time its last sample was heard."""
        self.blocks.put((block, at - self.late))

    def _write(self):
        while (item := self.blocks.get()) is not None:
            block, at = item
            n = len(block)
            if self.started is None:
                self.started = at - n / self.rate
            behind = (at - self.started) * self.rate - self.count - n
            if behind > .25 * self.rate:            # sound went missing: leave a silence the same length
                gap = int(behind)
                self.filled += gap / self.rate
                while gap:
                    some = min(gap, self.rate)
                    self._put(np.zeros((some, self.channels), np.float32))
                    gap -= some
                behind = 0
            second = int(self.count / self.rate)
            if not self.points or self.points[-1][0] != second:
                self.points.append([second, behind])
            elif behind < self.points[-1][1]:
                self.points[-1][1] = behind
            self._put(block)

    def _put(self, block):
        try:
            self.file.write(np.asarray(block, np.float32).tobytes())
            self.count += len(block)
        except OSError as err:
            log("Couldn't write the sound:", err)

    def drift(self):
        """How fast the sound card's clock runs compared with the computer's, such as 1.00002."""
        if len(self.points) < 60:
            return 1.0
        x, y = np.array(self.points, float).T
        y = np.array([y[max(0, k - 5):k + 6].min() for k in range(len(y))])
        lean = np.polyfit(x, y, 1)[0] / self.rate
        return 1 - lean if abs(lean) < 4e-4 else 1.0

    def finish(self, target):
        self.blocks.put(None)
        self.writer.join(30)
        self.file.close()
        if self.started is None or self.count < self.rate * .2:
            self.path.unlink(missing_ok=True)
            return None
        convert(self.path, target, self.rate, self.channels, self.drift())
        return {"file": target.name, "start": self.started, "filled": round(self.filled, 2)}


def convert(raw, target, rate, channels, drift=1.0):
    ff("-loglevel", "error", "-f", "f32le", "-ar", round(rate * drift), "-ac", channels, "-i", raw, "-af", "aresample=48000", "-sample_fmt", "s32", "-bits_per_raw_sample", 24, "-compression_level", 2, target)
    raw.unlink(missing_ok=True)


class Ear:
    """What the mic and the computer's sound share: remembering the last moments, and passing sound on live."""
    remember, tap = 0, None

    def note(self, block, at, rate):
        if self.tap:
            self.tap(block, at)
        if self.remember:
            self.memory.append((block, at, rate))
            while self.memory and self.memory[0][1] < at - self.remember:
                self.memory.popleft()

    def recall(self, since):
        return [m for m in list(self.memory) if m[1] > since]


class Mic(Ear):
    """The microphone. It stays open so its meter moves, and writes only while recording."""

    def __init__(self, load):
        self.load, self.sd, self.stream, self.track = load, None, None, None
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mic")       # audio drivers want one thread
        self.list, self.now, self.problem, self.memory, self.late = [], None, "", collections.deque(), 0.0
        self.peak, self.clipped, self.heard, self.rate, self.input = 0.0, 0.0, 0.0, 48000, 1

    def call(self, job, *args):
        return self.thread.submit(job, *args).result(60)

    def scan(self):
        self._close()
        if self.sd is None:
            self.sd = self.load()
        else:
            self.sd._terminate()
            self.sd._initialize()
        kinds, found = [h["name"] for h in self.sd.query_hostapis()], []
        for number, d in enumerate(self.sd.query_devices()):
            kind = kinds[d["hostapi"]]
            if d["max_input_channels"] < 1 or (WINDOWS and not re.search("ASIO|WASAPI", kind)):
                continue
            ours, asio = bool(OURS.search(d["name"])), "ASIO" in kind
            found.append({"id": f"{kind}|{d['name']}", "name": d["name"].strip() + (" (own driver)" if asio else ""), "number": number, "channels": d["max_input_channels"], "asio": asio, "ours": ours, "rate": int(d["default_samplerate"])})
        self.list = sorted(found, key=lambda d: (not (d["ours"] and d["asio"]), not d["ours"], d["asio"]))
        return self.list

    def _close(self):
        stream, self.stream = self.stream, None
        if stream:
            try:
                stream.close()
            except Exception as err:
                log("Closing the mic:", err)

    def open(self, name, which=1):
        """Turns on a mic by its id, or turns it off with an empty one."""
        self._close()
        self.problem, self.peak = "", 0.0
        self.now = next((d for d in self.list if d["id"] == name), None)
        if not self.now:
            self.problem = "That microphone isn't connected. Plug it in and press Look again." if name else ""
            return
        d, self.input = self.now, min(max(1, which), self.now["channels"])
        error = ""
        for rate in dict.fromkeys((48000, d["rate"], 44100)):
            for channels in dict.fromkeys((self.input, min(2, d["channels"]), d["channels"])):
                if channels < self.input:
                    continue
                try:
                    self.stream = self.sd.InputStream(samplerate=rate, device=d["number"], channels=channels, dtype="float32", latency="high" if not d["asio"] else "low", callback=self._hear)
                    self.rate = rate
                    self.late = float(self.stream.latency or 0)
                    self.stream.start()
                    self.heard = time.monotonic()
                    return
                except Exception as err:
                    error = str(err)
                    self._close()
        log("The mic wouldn't start:", error)
        self.problem = f"{d['name']} wouldn't start. Close Cover Studio, FL Studio and anything else that uses it, then press Look again."

    def _hear(self, data, frames, when, status):
        at = time.time()
        x = data[:, self.input - 1:self.input].copy()
        top = float(np.abs(x).max()) if frames else 0.0
        self.peak, self.heard = max(top, self.peak), time.monotonic()
        if top > .985:
            self.clipped = self.heard
        if self.track:
            self.track.add(x, at)
        self.note(x, at, self.rate)

    def begin(self, path):
        if self.stream:
            self.track = Track(path, self.rate, 1, min(.2, self.late))

    def end(self):
        track, self.track = self.track, None
        return track


class Loopback(Ear):
    """Whatever the computer is playing."""

    def __init__(self, load):
        self.load, self.card, self.thread, self.stop, self.track = load, None, None, threading.Event(), None
        self.list, self.peak, self.problem, self.on, self.memory = [], 0.0, "", False, collections.deque()

    def scan(self):
        try:
            if self.card is None:
                self.card = self.load()
            self.list = [{"id": str(s.id), "name": s.name} for s in self.card.all_speakers()]
        except Exception as err:
            log("Computer sound isn't available:", repr(err))
            self.list, self.problem = [], "The computer's sound can't be recorded here."

    def open(self, name):
        """name is a speaker's id, 'default' for the one Windows is using, or empty for off."""
        self.close()
        self.problem = ""
        if name:
            self.stop = threading.Event()
            self.thread = threading.Thread(target=self._run, args=(name, self.stop), daemon=True)
            self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(3)
        self.thread, self.on = None, False

    def _run(self, name, stop):
        tries = 0
        while not stop.is_set():
            try:
                if self.card is None:
                    self.card = self.load()
                speaker = str(self.card.default_speaker().id) if name == "default" else name
                with self.card.get_microphone(speaker, include_loopback=True).recorder(samplerate=48000, channels=2) as ear:
                    self.on, self.problem, checked = True, "", time.monotonic()
                    while not stop.is_set():
                        x = ear.record(None)
                        at = time.time()
                        if len(x):
                            tries = 0
                            self.peak = max(self.peak, float(np.abs(x).max()))
                            if self.track:
                                self.track.add(np.asarray(x, np.float32), at)
                            self.note(np.asarray(x, np.float32), at, 48000)
                        else:
                            time.sleep(.004)
                        if name == "default" and time.monotonic() - checked > 2:
                            checked = time.monotonic()
                            if str(self.card.default_speaker().id) != speaker:
                                break               # you switched to other headphones: follow
            except Exception as err:
                self.on, tries = False, tries + 1
                if tries == 3:
                    log("Computer sound:", repr(err))
                    self.problem = "The computer's sound can't be recorded from that device. Pick another one."
                stop.wait(min(5, tries))
        self.on = False

    def begin(self, path):
        if self.thread:
            self.track = Track(path, 48000, 2)

    def end(self):
        track, self.track = self.track, None
        return track


def load_sounddevice():
    import sounddevice
    return sounddevice


def load_soundcard():
    import warnings
    import soundcard
    warnings.filterwarnings("ignore", module="soundcard")
    return soundcard


__all__ = ["Mic", "Loopback", "Track", "Oops", "convert", "load_sounddevice", "load_soundcard"]
