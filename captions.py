"""Captions, made on this computer from what was said.

The speech model (about 105 MB) is downloaded once, the first time captions are made.
"""
import hashlib
import re
import subprocess
import tarfile
import urllib.request

import numpy as np

from base import Oops, log, quiet, replace, tool

NAME = "sherpa-onnx-nemo-parakeet_tdt_ctc_110m-en-36000-int8"
LINK = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
CHECK = "17f945007b52ccd8b7200ffc7c5652e9e8e961dfdf479cefcabd06cf5703630b"
RATE, HOP, STEP = 16000, 160, 8             # the model gives one answer for every 8 slices of 10 ms


def fetch(home, job):
    """The model's folder, downloading it if it isn't there yet."""
    folder = home / "speech"
    if (folder / "model.int8.onnx").exists() and (folder / "tokens.txt").exists():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    pack, seen = folder / "download.part", hashlib.sha256()
    try:
        with urllib.request.urlopen(LINK, timeout=30) as web, open(pack, "wb") as out:
            whole, got = int(web.headers.get("Content-Length") or 104337827), 0
            while data := web.read(1 << 18):
                if job.cancelled:
                    raise Oops("Cancelled.")
                out.write(data)
                seen.update(data)
                got += len(data)
                job.tell(got / whole * .5)
        if seen.hexdigest() != CHECK:
            raise Oops("The speech model didn't download correctly. Try again.")
        with tarfile.open(pack) as box:
            for inside in box:
                name = inside.name.rsplit("/", 1)[-1]
                if inside.isfile() and name in ("model.int8.onnx", "tokens.txt"):
                    with box.extractfile(inside) as data_, open(folder / f"{name}.part", "wb") as out:
                        while data := data_.read(1 << 20):
                            out.write(data)
        for name in ("model.int8.onnx", "tokens.txt"):
            replace(folder / f"{name}.part", folder / name)
    except (OSError, tarfile.TarError) as err:
        log("Speech model:", repr(err))
        raise Oops("The speech model couldn't be downloaded. Captions need the internet once, the first time.") from err
    finally:
        pack.unlink(missing_ok=True)
    return folder


def _filters():
    """80 bands spaced the way ears hear."""
    def mel(f):
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(np.maximum(f, 1) / 1000) * 27 / np.log(6.4))

    def back(m):
        return np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))
    edges, bins = back(np.linspace(mel(np.array(0.)), mel(np.array(8000.)), 82)), np.linspace(0, 8000, 257)
    up, down = (bins - edges[:-2, None]) / np.diff(edges)[:-1, None], (edges[2:, None] - bins) / np.diff(edges)[1:, None]
    return (np.maximum(0, np.minimum(up, down)) * (2 / (edges[2:] - edges[:-2]))[:, None]).astype(np.float32)


class Listener:
    def __init__(self, folder):
        import onnxruntime
        ways = onnxruntime.SessionOptions()
        ways.log_severity_level = 3
        self.net = onnxruntime.InferenceSession(str(folder / "model.int8.onnx"), ways, providers=["CPUExecutionProvider"])
        self.names = [i.name for i in self.net.get_inputs()]
        self.words = {int(line.rsplit(" ", 1)[1]): line.rsplit(" ", 1)[0] for line in (folder / "tokens.txt").read_text("utf-8").splitlines() if " " in line}
        self.blank, self.mel = max(self.words), _filters()

    def hear(self, x):
        """The words in one piece of sound, each with when it starts and ends."""
        x = np.append(x[:1], x[1:] - .97 * x[:-1]).astype(np.float32)
        x = np.pad(x, 256)
        slices = np.lib.stride_tricks.sliding_window_view(x, 512)[::HOP]
        window = np.zeros(512, np.float32)
        window[56:456] = np.hanning(400)
        power = np.abs(np.fft.rfft(slices * window, axis=1)) ** 2
        look = np.log(power @ self.mel.T + 2 ** -24)
        look = ((look - look.mean(axis=0)) / (look.std(axis=0, ddof=1) + 1e-5)).T.astype(np.float32)[None]
        said = self.net.run(None, dict(zip(self.names, (look, np.array([look.shape[2]], np.int64)))))[0][0]
        best, out, last = said.argmax(axis=1), [], self.blank
        for k, token in enumerate(best):
            if token != self.blank and token != last:
                text, at = self.words.get(int(token), ""), k * STEP * HOP / RATE
                if text.startswith("▁") or not out:
                    out.append([text.lstrip("▁"), at, at + .12])
                else:
                    out[-1][0] += text
                    if re.search(r"\w", text):
                        out[-1][2] = at + .12       # a full stop is heard late, so it doesn't stretch the word
            last = token
        out = [w for w in out if w[0] and w[0] != "<unk>"]
        for a, b in zip(out, out[1:]):
            a[2] = min(b[1], a[2] + .25)        # a word lasts until the next one, unless there's a pause
        return out


def listen(folder, path, start, seconds, job):
    """Every word in a recording as [word, start, end], in seconds."""
    ear, out, room, at = Listener(folder), [], np.zeros(0, np.float32), 0.0
    process = subprocess.Popen([tool(), "-nostdin", "-loglevel", "error", "-ss", f"{max(0, start):.4f}", "-t", f"{seconds:.4f}", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **quiet())
    try:
        ended = False
        while not ended or len(room):
            while not ended and len(room) < RATE * 24:
                data = process.stdout.read(RATE * 4 * 4)
                ended = not data
                room = np.concatenate([room, np.frombuffer(data[:len(data) // 4 * 4], np.float32)])
            if job.cancelled:
                raise Oops("Cancelled.")
            cut = len(room)
            if cut > RATE * 20:                 # cut where it's quietest, so no word is split
                loud = np.convolve(room[RATE * 12:RATE * 22] ** 2, np.ones(3200), "same")[::160]
                cut = RATE * 12 + int(loud.argmin()) * 160
            piece, room = room[:cut], room[cut:]
            if len(piece) > RATE * .3 and np.abs(piece).max() > .004:
                out += [[w, round(at + a, 3), round(at + b, 3)] for w, a, b in ear.hear(piece / max(.05, np.abs(piece).max()) * .7)]
            at += len(piece) / RATE
            job.tell(min(.99, .5 + .5 * at / max(.1, seconds)))
    finally:
        process.kill()
        process.stdout.close()
        process.wait(5)
    return out


def lines(words, most=30):
    """Words gathered into short lines that are easy to read."""
    out = []
    for word in words:
        now = out[-1] if out else None
        if (not now or sum(len(w[0]) + 1 for w in now) + len(word[0]) > most or word[1] - now[-1][2] > .7 or word[2] - now[0][1] > 3.6
                or re.search(r"[.?!]$", now[-1][0])):
            out.append([])
        out[-1].append(word)
    # A last word left alone joins the line before it.
    for k in range(len(out) - 1, 0, -1):
        a, b = out[k - 1], out[k]
        if len(b) == 1 and b[0][1] - a[-1][2] < .5 and not re.search(r"[.?!]$", a[-1][0]) and sum(len(w[0]) + 1 for w in a) + len(b[0][0]) <= most + 10:
            a += out.pop(k)
    return [{"words": line} for line in out]


def retime(text, old):
    """New words over the time of the old ones. Longer words get more of it."""
    new = text.split()
    if [w[0] for w in old] == new:
        return old
    if len(new) == len(old):
        return [[w, a, b] for w, (_, a, b) in zip(new, old)]
    a, b, total, at, out = old[0][1], old[-1][2], sum(len(w) + 1 for w in new), 0, []
    for w in new:
        out.append([w, round(a + (b - a) * at / total, 3), round(a + (b - a) * (at + len(w) + 1) / total, 3)])
        at += len(w) + 1
    return out


def shown(captions, parts):
    """The lines as they fall in the finished video: [[word, start, end], ...] for each."""
    out, words = [], [(k, w) for k, line in enumerate(captions["lines"]) for w in line["words"]]
    for part in parts:
        def place(t):
            return part["out"] + (min(max(t, part["a"]), part["b"]) - part["a"]) / part["speed"]
        last = None
        for k, (word, a, b) in words:
            if a + min(.06, (b - a) / 2) < part["b"] and b > part["a"] + .06 and (a + b) / 2 >= part["a"] and (a + b) / 2 < part["b"]:
                if k != last:
                    out.append([])
                    last = k
                out[-1].append([word, place(a), place(b)])
    # A line stays up a moment after its last word, but never over the next one.
    ends = [max(line[-1][2] + .25, line[0][1] + .6) for line in out]
    return [(line, min(end, out[k + 1][0][1]) if k + 1 < len(out) else end) for k, (line, end) in enumerate(zip(out, ends))]


def _clock(t, comma=False):
    t = max(0, round(t * (1000 if comma else 100)))
    if comma:
        return f"{t // 3600000:02}:{t // 60000 % 60:02}:{t // 1000 % 60:02},{t % 1000:03}"
    return f"{t // 360000}:{t // 6000 % 60:02}:{t // 100 % 60:02}.{t % 100:02}"


def srt(captions, parts, path):
    path.write_text("\n".join(f"{k}\n{_clock(line[0][1], True)} --> {_clock(end, True)}\n{' '.join(w[0] for w in line)}\n" for k, (line, end) in enumerate(shown(captions, parts), 1)), "utf-8")


def ass(captions, parts, size, path):
    """The captions as a styled subtitle file for the finished video."""
    w, h = size
    tall, style = round(captions["size"] / 100 * min(size) * 1.25), captions["style"]
    side, edge = {"bottom": 2, "middle": 5, "top": 8}[captions["place"]], round(h * (.16 if h > w * 1.2 else .07))
    line, shade, kind = (round(tall * .3), 0, 3) if style == "box" else (max(1, round(tall * .085)), max(1, round(tall * .05)), 1)
    outline = "&H30140E0E" if style == "box" else "&H00000000"
    out = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           f"Style: C,Segoe UI,{round(tall * 1.33)},&H00FFFFFF,&H00FFFFFF,{outline},{outline if style == 'box' else '&H90000000'},1,0,0,0,100,100,0,0,{kind},{line},{shade},{side},{round(w * .07)},{round(w * .07)},{edge},1", "",
           "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def safe(text):
        text = text.replace("\\", "/").replace("{", "(").replace("}", ")")
        return text.upper() if captions["caps"] else text
    for words, end in shown(captions, parts):
        if style == "pop":              # the word being said lights up
            for k, (_, a, b) in enumerate(words):
                stop = words[k + 1][1] if k + 1 < len(words) else end
                if stop > a:
                    said = " ".join(rf"{{\c&H24B2FF&}}{safe(q[0])}{{\c&HFFFFFF&}}" if j == k else safe(q[0]) for j, q in enumerate(words))
                    out.append(f"Dialogue: 0,{_clock(a)},{_clock(stop)},C,,0,0,0,,{said}")
        else:
            out.append(f"Dialogue: 0,{_clock(words[0][1])},{_clock(end)},C,,0,0,0,,{safe(' '.join(q[0] for q in words))}")
    path.write_text("\n".join(out) + "\n", "utf-8")
