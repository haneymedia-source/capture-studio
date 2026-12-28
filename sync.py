"""Lines everything up. The clock gets close; the sound in each recording settles the rest."""
import subprocess

import numpy as np

from base import log, quiet, tool

EAR = 8000


def listen(path, start=0.0, seconds=None):
    """A sound, or a video's sound, made small for matching."""
    cut = ["-ss", f"{max(0, start):.4f}"] + (["-t", f"{seconds:.4f}"] if seconds else [])
    done = subprocess.run([tool(), "-nostdin", "-loglevel", "error", *cut, "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-af", f"aresample={EAR}:async=1:first_pts=0", "-f", "f32le", "-"],
                          capture_output=True, stdin=subprocess.DEVNULL, **quiet())
    return np.frombuffer(done.stdout, np.float32)


def match(a, b):
    """How many seconds into b the start of a is, and how sure that is (over 1.5 is sure)."""
    if min(len(a), len(b)) < EAR or np.abs(a).max() < 1e-4 or np.abs(b).max() < 1e-4:
        return 0.0, 0.0
    size = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    hertz = np.fft.rfftfreq(size, 1 / EAR)
    band = np.clip((hertz - 120) / 80, 0, 1) * np.clip((3600 - hertz) / 400, 0, 1)
    cross = np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)) * band
    # Two mics color a voice differently, so lean on timing more than loudness.
    line = np.abs(np.fft.irfft(cross / (np.abs(cross) ** .75 + 1e-9 * np.abs(cross).max() + 1e-20), size))
    line = np.concatenate([line[-(len(a) - 1):], line[:len(b)]])
    top, near = int(line.argmax()), int(.04 * EAR)
    rest = max(line[:max(0, top - near)].max(initial=0), line[top + near + 1:].max(initial=0), 1e-12)
    sure = float(line[top] / rest)
    early = line[max(0, top - int(.012 * EAR)):top + 1]         # the direct sound comes before its echoes
    top = top - len(early) + 1 + int(np.argmax(early > .6 * line[top]))
    return (top - (len(a) - 1)) / EAR, sure


def camera_line(sound, camera, seconds):
    """Compares a trusted sound with the camera's own mic at several spots.

    sound and camera are (path, where the timeline's 0 is in it). Returns how far to move the
    camera, how fast its clock runs, and how it knows.
    """
    window, reach = 12.0, 1.5
    spots = np.linspace(0, max(0, seconds - window), max(1, min(9, int(seconds // window))))
    found = []
    for spot in spots:
        a = listen(sound[0], sound[1] + spot, min(window, seconds))
        begin = max(0.0, camera[1] + spot - reach)
        b = listen(camera[0], begin, min(window, seconds) + 2 * reach)
        place, sure = match(a, b)
        off = begin + place - camera[1] - spot
        if sure > 1.5 and abs(off) < reach:
            found.append((spot, off))
    if not found:
        return 0.0, 1.0, "clock"
    x, y = np.array(found).T
    middle = np.median(y)
    keep = np.abs(y - middle) < .12
    x, y = x[keep], y[keep]
    if len(x) >= 4 and np.ptp(x) > 60:
        # The middle one of all the slopes between pairs, so a wrong match or two can't bend the line.
        slopes = [(y[j] - y[i]) / (x[j] - x[i]) for i in range(len(x)) for j in range(i + 1, len(x)) if x[j] - x[i] > 20]
        lean = float(np.median(slopes))
        start = float(np.median(y - lean * x))
        good = np.abs(y - start - lean * x) < .012
        if abs(lean) < 5e-4 and good.sum() >= max(3, .6 * len(x)):
            lean, start = np.polyfit(x[good], y[good], 1)
            log(f"Lined the camera up by sound at {good.sum()} spots ({start * 1000:+.0f} ms, clock {lean * 1e6:+.0f} ppm)")
            return float(start), float(1 + lean), "sound"
    log(f"Lined the camera up by sound ({np.median(y) * 1000:+.0f} ms)")
    return float(np.median(y)), 1.0, "sound"


def peaks(path, start, seconds, step=.05):
    """How loud a sound is over time, 20 steps a second, as numbers from 0 to 255."""
    process = subprocess.Popen([tool(), "-nostdin", "-loglevel", "error", "-ss", f"{start:.4f}", "-t", f"{seconds:.4f}", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **quiet())
    out, chunk = [], int(8000 * step)
    while data := process.stdout.read(chunk * 4 * 400):
        x = np.frombuffer(data[:len(data) // 4 * 4], np.float32)
        x = np.pad(x, (0, -len(x) % chunk)).reshape(-1, chunk)
        out.append(np.sqrt((x ** 2).mean(axis=1)))
    process.wait()
    loud = np.concatenate(out) if out else np.zeros(1)
    return np.clip(255 + 255 * np.log10(np.maximum(loud, 1e-6)) / 3, 0, 255).astype(int).tolist()      # -60 dB to 0 dB
