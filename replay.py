"""Instant replay: always remembers the last moments, and keeps them only when you ask."""
import csv

import time

import screen
from base import Oops, ff

PIECE = 2           # seconds in each piece of screen video


class Replay:
    def __init__(self, folder, way, seconds, fps, quality, mic, loop):
        self.folder, self.seconds, self.mic, self.loop = folder, seconds, mic, loop
        folder.mkdir(parents=True, exist_ok=True)
        self.clean()
        many = seconds // PIECE + 5
        self.many = many
        self.recorder = screen.ScreenRecorder(way, folder / "piece%03d.ts", fps, quality, ["-f", "segment", "-segment_format", "mpegts", "-segment_time", PIECE, "-segment_wrap", many, "-segment_list", folder / "list.csv",
                                                                                            "-segment_list_type", "csv", "-segment_list_size", many * 2, "-segment_list_flags", "live"])
        for ear in (mic, loop):
            ear.remember = seconds + 6
        self.recorder.wait()

    def clean(self):
        for old in (*self.folder.glob("piece*.ts"), *self.folder.glob("list.csv*")):
            old.unlink(missing_ok=True)

    def alive(self):
        return self.recorder.alive()

    def _pieces(self):
        try:
            with open(self.folder / "list.csv", newline="") as file:
                return [(row[0], float(row[1]), float(row[2])) for row in csv.reader(file) if len(row) == 3]
        except (OSError, ValueError):
            return []

    def save(self, target):
        """Puts the last moments in a folder. Returns when the picture began, and the sounds."""
        now = time.time()
        sounds = {"mic": self.mic.recall(now - self.seconds - 1), "computer": self.loop.recall(now - self.seconds - 1)}
        end = now - self.recorder.started
        while time.time() - now < PIECE + 2:            # the piece being written has to finish first
            pieces = self._pieces()
            if pieces and pieces[-1][2] >= end:
                break
            time.sleep(.1)
        pieces = [p for p in self._pieces() if p[2] > end - self.seconds and p[1] < end][-(self.many - 2):]
        if not pieces:
            raise Oops("There's nothing to replay yet. Give it a few seconds.")
        with open(target / "pieces.ts", "wb") as out:
            for name, _, _ in pieces:
                out.write((self.folder / name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]).read_bytes())
        ff("-loglevel", "error", "-i", target / "pieces.ts", "-map", "0:v:0", "-c", "copy", target / "screen.raw.mp4")
        (target / "pieces.ts").unlink()
        return self.recorder.started + pieces[0][1], sounds

    def stop(self):
        for ear in (self.mic, self.loop):
            ear.remember = 0
            ear.memory.clear()
        self.recorder.stop()
        self.clean()


