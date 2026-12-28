"""Small things every part of the program uses."""
import os
import re
import socket
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"
WINDOWS = sys.platform == "win32"


class Oops(Exception):
    """A problem worth explaining to the person using the program."""


def log(*parts):
    try:
        print(time.strftime("[%H:%M:%S]"), *parts, flush=True)
    except (OSError, UnicodeError):
        pass


@lru_cache(maxsize=1)
def tool():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


@lru_cache(maxsize=1)
def version():
    said = subprocess.run([tool(), "-version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, **quiet()).stdout
    found = re.search(r"version \D*(\d+)", said)
    return int(found[1]) if found else 9


def quiet(low=True):
    """No black window, and a low priority so the computer stays quick."""
    return {"creationflags": 0x08000000 | (0x4000 if low else 0)} if WINDOWS else {}


def ff(*args, cwd=None, timeout=None):
    """Runs ffmpeg to the end and returns what it said."""
    done = subprocess.run([tool(), "-y", "-hide_banner", "-nostdin", *map(str, args)], capture_output=True, stdin=subprocess.DEVNULL, cwd=cwd, timeout=timeout, **quiet())
    said = done.stderr.decode(errors="replace")
    if done.returncode:
        raise Oops("The video tool said: " + " / ".join(said.strip().splitlines()[-2:])[-300:])
    return said


def graph(text, folder, name="graph.txt"):
    """Filter instructions, in a file because Windows limits how long a command can be."""
    (folder / name).write_text(text, "utf-8")
    return ["-/filter_complex" if version() >= 7 else "-filter_complex_script", name]


class Job:
    """An ffmpeg run that reports how far along it is and can be cancelled."""

    def __init__(self, tell=lambda part: None):
        self.tell, self.process, self.cancelled = tell, None, False

    def run(self, args, seconds, cwd=None):
        if self.cancelled:
            raise Oops("Cancelled.")
        self.process = subprocess.Popen([tool(), "-y", "-hide_banner", "-nostdin", "-loglevel", "error", "-progress", "pipe:1", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        stdin=subprocess.DEVNULL, cwd=cwd, **quiet())
        said = []
        reader = threading.Thread(target=lambda: said.append(self.process.stderr.read()), daemon=True)
        reader.start()
        for line in self.process.stdout:
            if line.startswith(b"out_time_us=") and line[12:].strip().isdigit():
                self.tell(min(1.0, int(line[12:]) / 1e6 / max(.01, seconds)))
        code = self.process.wait()
        reader.join(5)
        if self.cancelled:
            raise Oops("Cancelled.")
        if code:
            raise Oops("The video tool said: " + " / ".join((said or [b""])[0].decode(errors="replace").strip().splitlines()[-2:])[-300:])

    def cancel(self):
        self.cancelled = True
        if self.process and self.process.poll() is None:
            self.process.kill()


def seal(text):
    """Locks a secret so that only this Windows account can read it."""
    return _vault("CryptProtectData", text.encode()) if WINDOWS else text.encode()


def unseal(data):
    return (_vault("CryptUnprotectData", data) if WINDOWS else data).decode()


def _vault(name, data):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]
    inside, out = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(inside), None, None, None, None, 1, ctypes.byref(out)):
        raise Oops("Windows couldn't lock the stream key.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 80))    # sends nothing; just picks the network
            return probe.getsockname()[0]
        except OSError:
            raise Oops("This computer isn't on a network, so your phone can't reach it.") from None


def length(path):
    """How long a sound or video is, and its picture size and frame rate."""
    said = subprocess.run([tool(), "-hide_banner", "-nostdin", "-i", str(path)], capture_output=True, stdin=subprocess.DEVNULL, **quiet()).stderr.decode(errors="replace")
    time_ = re.search(r"Duration: (\d+):(\d+):([\d.]+)", said)
    video = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", said)
    rate = re.search(r"([\d.]+) fps", said)
    turned = re.search(r"rotation of (-?[\d.]+)", said)
    w, h = (int(video[1]), int(video[2])) if video else (0, 0)
    if turned and round(abs(float(turned[1]))) % 180 == 90:
        w, h = h, w
    return {"seconds": int(time_[1]) * 3600 + int(time_[2]) * 60 + float(time_[3]) if time_ else 0.0, "w": w, "h": h, "fps": float(rate[1]) if rate else 30.0, "sound": "Audio:" in said}


def replace(spare, target):
    """Windows can hold a file for a moment after it's closed."""
    for wait in (.05, .1, .2, .4, .8, 0):
        try:
            os.replace(spare, target)
            return
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)
