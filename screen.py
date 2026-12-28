"""Recording the screen, as lightly as this computer allows.

The picture is taken and compressed by the graphics chip where possible, so the processor
hardly notices. Which way works differs between computers, so the first time a setting is
used, each way is tried for a moment, lightest first.
"""
import ctypes
import io
import re
import subprocess
import threading
import time

from base import WINDOWS, Oops, ff, log, quiet, tool, version

NICE = {"h264_qsv": "Intel graphics", "h264_amf": "AMD graphics", "h264_nvenc": "NVIDIA graphics", "h264_mf": "Windows video encoder", "libx264": "processor"}
QUALITY = {"high": 19, "standard": 23, "small": 28}


def aware():
    """Real pixels, even if Windows makes everything bigger."""
    if WINDOWS:
        for ask in (lambda: ctypes.windll.shcore.SetProcessDpiAwareness(2), lambda: ctypes.windll.user32.SetProcessDPIAware()):
            try:
                ask()
                return
            except (OSError, AttributeError):
                pass


# ---------------------------------------------------------------- what can be recorded

def _dxgi():
    """The monitors as the graphics chip numbers them: {(x, y): (chip, output)}."""
    from ctypes import wintypes as w

    class Desc(ctypes.Structure):
        _fields_ = [("name", w.WCHAR * 32), ("box", w.RECT), ("on", w.BOOL), ("turn", ctypes.c_int), ("monitor", w.HMONITOR)]

    class Guid(ctypes.Structure):
        _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]

    def call(thing, slot, *args, kinds=()):
        table = ctypes.cast(ctypes.cast(thing, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[slot])(thing, *args)
    want = Guid(0x770aae78, 0xf26f, 0x4dba, (ctypes.c_ubyte * 8)(0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87))
    factory, found, out = ctypes.c_void_p(), {}, ctypes.POINTER(ctypes.c_void_p)
    if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(want), ctypes.byref(factory)) < 0:
        return found
    for chip in range(8):
        adapter = ctypes.c_void_p()
        if call(factory, 12, chip, ctypes.byref(adapter), kinds=(ctypes.c_uint, out)) < 0:
            break
        for number in range(8):
            output, desc = ctypes.c_void_p(), Desc()
            if call(adapter, 7, number, ctypes.byref(output), kinds=(ctypes.c_uint, out)) < 0:
                break
            if call(output, 7, ctypes.byref(desc), kinds=(ctypes.POINTER(Desc),)) >= 0 and desc.on:
                found[desc.box.left, desc.box.top] = (chip, number)
            call(output, 2)
        call(adapter, 2)
    call(factory, 2)
    return found


def monitors():
    import mss
    with mss.mss() as eye:
        boxes = eye.monitors[1:]
    places = {}
    if WINDOWS:
        try:
            places = _dxgi()
        except Exception as err:
            log("Couldn't ask the graphics chip about the monitors:", repr(err))
    out = []
    for k, box in enumerate(boxes):
        chip, number = places.get((box["left"], box["top"]), (0, k))
        out.append({"id": f"monitor-{k}", "kind": "monitor", "name": f"Screen {k + 1}", "x": box["left"], "y": box["top"], "w": box["width"], "h": box["height"], "chip": chip, "number": number})
    return out


def windows():
    if not WINDOWS:
        return []
    from ctypes import wintypes as w
    user, dwm, out = ctypes.windll.user32, ctypes.windll.dwmapi, []

    def look(handle, _):
        size = user.GetWindowTextLengthW(handle)
        if size and user.IsWindowVisible(handle) and not user.IsIconic(handle):
            title, box, hidden = ctypes.create_unicode_buffer(size + 1), w.RECT(), w.DWORD()
            user.GetWindowTextW(handle, title, size + 1)
            dwm.DwmGetWindowAttribute(w.HWND(handle), 14, ctypes.byref(hidden), 4)
            if dwm.DwmGetWindowAttribute(w.HWND(handle), 9, ctypes.byref(box), ctypes.sizeof(box)):
                user.GetWindowRect(handle, ctypes.byref(box))
            wide, high = box.right - box.left, box.bottom - box.top
            if not hidden.value and wide >= 200 and high >= 150 and title.value not in ("Program Manager", "Windows Input Experience") and "Capture Studio" not in title.value:
                out.append({"id": f"window-{int(handle)}", "kind": "window", "name": title.value[:80], "hwnd": int(handle), "x": box.left, "y": box.top, "w": wide, "h": high})
        return True
    user.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(look), 0)
    return out


def peek(source, wide=640, kind="JPEG"):
    """A small picture of what would be recorded."""
    import mss
    from PIL import Image
    with mss.mss() as eye:
        shot = eye.grab({"left": source["x"], "top": source["y"], "width": source["w"], "height": source["h"]})
    picture = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
    step = max(1, shot.size[0] // wide)
    picture = (picture.reduce(step) if step > 1 else picture)
    if picture.width > wide:
        picture = picture.resize((wide, max(1, round(picture.height * wide / picture.width))))
    out = io.BytesIO()
    picture.save(out, kind, quality=70)
    return out.getvalue()


# ---------------------------------------------------------------- how it's recorded

def size_for(source, tall):
    """The size of the recording: the source's own, or made to fit a height such as 1080."""
    w, h = source["w"], source["h"]
    if tall and tall < min(w, h):
        w, h = round(w * tall / min(w, h)), round(h * tall / min(w, h))
    return w // 2 * 2, h // 2 * 2


def _encoder(name, fps, quality):
    q = QUALITY[quality]
    kind = {"h264_qsv": ["-preset", "veryfast", "-global_quality", q, "-async_depth", 2], "h264_amf": ["-quality", "speed", "-rc", "cqp", "-qp_i", q, "-qp_p", q + 2],
            "h264_nvenc": ["-preset", "p3", "-rc", "vbr", "-cq", q, "-b:v", 0], "h264_mf": ["-hw_encoding", 1, "-rate_control", "quality", "-quality", {19: 85, 23: 72, 28: 55}[q]],
            "libx264": ["-preset", "ultrafast", "-crf", q, "-threads", 0]}[name]
    return ["-c:v", name, *kind, "-g", fps, "-bf", 0, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def ways(source, size, fps, quality, cursor):
    """Every way to record this, lightest first: (name, what to run before -c:v)."""
    w, h = size
    clock = r"setpts='PTS-STARTPTS+0*if(eq(N\,0)\,print(RTCTIME\,32)\,0)'"      # says when the first picture was taken
    same = (source["w"] // 2 * 2, source["h"] // 2 * 2) == size
    mouse, box = int(cursor), {k: source[k] // 2 * 2 for k in "wh"}
    out = []
    if not WINDOWS:
        import os
        grab = ["-f", "x11grab", "-framerate", fps, "-draw_mouse", mouse, "-video_size", f"{box['w']}x{box['h']}", "-i", f"{os.environ.get('DISPLAY', ':0')}+{source['x']},{source['y']}"]
        return [("software", "libx264", [*grab, "-filter_complex", f"[0:v]{clock},scale={w}:{h}:flags=fast_bilinear:out_color_matrix=bt709:out_range=tv,format=yuv420p[v]"])]
    if source["kind"] == "window":
        chip, grab = 0, f"gfxcapture=hwnd={source['hwnd']}:max_framerate={fps}:capture_cursor={mouse}:display_border=0,{clock},fps={fps}"
        same = False        # a window can change size, so its picture always goes through the scaler
    else:
        chip = source["chip"]
        grab = f"ddagrab=output_idx={source['number']}:framerate={fps}:draw_mouse={mouse}"
        if source["kind"] == "area":
            grab += f":offset_x={source['x'] - source['screen_x']}:offset_y={source['y'] - source['screen_y']}:video_size={box['w']}x{box['h']}"
        grab += f",{clock}"
    card = ["-init_hw_device", f"d3d11va=dx:{chip}"]
    down = f"{grab},hwdownload,format=bgra,scale={w}:{h}:flags=fast_bilinear:out_color_matrix=bt709:out_range=tv,format=nv12[v]"
    on = [*card, "-filter_hw_device", "dx", "-filter_complex"]
    intel = [*card, "-init_hw_device", "qsv=qs@dx", "-filter_hw_device", "dx", "-filter_complex"]
    for scaler in (f"vpp_qsv=w={w}:h={h}:format=nv12:out_color_matrix=bt709:out_range=limited", f"scale_qsv=w={w}:h={h}:format=nv12"):
        out.append(("graphics", "h264_qsv", [*intel, f"{grab},hwmap=derive_device=qsv,format=qsv,{scaler}[v]"]))
    out.append(("graphics", "h264_amf", [*on, f"{grab},vpp_amf=w={w}:h={h}:format=nv12:color_profile=bt709:out_color_range=studio[v]"]))
    if same:
        out.append(("graphics", "h264_nvenc", [*on, f"{grab}[v]"]))
    out.append(("graphics", "h264_mf", [*on, f"{grab},scale_d3d11=width={w}:height={h}:format=nv12[v]"]))
    out += [("mixed", name, [*on, down]) for name in ("h264_qsv", "h264_amf", "h264_nvenc", "h264_mf")]
    out.append(("software", "libx264", [*on, down.replace("format=nv12", "format=yuv420p")]))
    out.append(("old", "libx264", ["-f", "gdigrab", "-framerate", fps, "-draw_mouse", mouse, "-offset_x", source["x"], "-offset_y", source["y"], "-video_size", f"{box['w']}x{box['h']}", "-i", "desktop",
                                   "-filter_complex", f"[0:v]{clock},scale={w}:{h}:flags=fast_bilinear:out_color_matrix=bt709:out_range=tv,format=yuv420p[v]"]))
    return out


def _bright(picture):
    from PIL import Image, ImageStat
    return ImageStat.Stat(Image.open(io.BytesIO(picture)).convert("L")).mean[0]


def works(way, source, fps, quality, folder):
    """Tries one way for a moment, and checks that it isn't just recording black."""
    path = folder / "try.mp4"
    try:
        ff("-loglevel", "error", *way[2], "-map", "[v]", *_encoder(way[1], fps, quality), "-t", "0.5", path, timeout=12)
        if path.stat().st_size < 500:
            return False
        ff("-loglevel", "error", "-i", path, "-frames:v", 1, "-vf", "scale=320:-2", folder / "try.jpg", timeout=12)
        return _bright((folder / "try.jpg").read_bytes()) > 3 or _bright(peek(source, 320)) < 12
    except (Oops, OSError, subprocess.TimeoutExpired):
        return False
    finally:
        for name in ("try.mp4", "try.jpg"):
            (folder / name).unlink(missing_ok=True)


def choose(source, size, fps, quality, cursor, folder, known):
    """The lightest way that works here. known remembers the answer for next time."""
    key = f"{version()} {source['kind']} {source.get('chip', 0)} {size[0]}x{size[1]} {fps}"
    options = ways(source, size, fps, quality, cursor)
    if known.get(key) in range(len(options)) and works(options[known[key]], source, fps, quality, folder):
        return options[known[key]]
    for k, way in enumerate(options):
        if works(way, source, fps, quality, folder):
            known[key] = k
            log(f"Screen recording uses the {NICE[way[1]]}" + ("" if way[0] == "graphics" else f" ({way[0]})"))
            return way
    raise Oops("The screen couldn't be recorded. If you picked a window, make sure it isn't minimized, or pick the whole screen.")


class ScreenRecorder:
    """One screen recording in progress."""

    def __init__(self, way, path, fps, quality, out=None, squeeze=None, take=None):
        self.path, self.way, self.started, self.speed, self.said = path, way, None, 1.0, []
        self.ready = threading.Event()
        self.process = subprocess.Popen([tool(), "-y", "-hide_banner", "-loglevel", "info", "-stats", "-stats_period", "1", *map(str, way[2]), "-map", "[v]", *map(str, squeeze or _encoder(way[1], fps, quality)),
                                         *map(str, out or ["-movflags", "+frag_keyframe+empty_moov+default_base_moof"]), str(path)], stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.PIPE if take else None, **quiet(low=False))
        if take:
            threading.Thread(target=self._pass, args=(take,), daemon=True).start()
        threading.Thread(target=self._listen, daemon=True).start()

    def _pass(self, take):
        while data := self.process.stdout.read1(1 << 16):
            take(data)

    def _listen(self):
        line = b""
        while byte := self.process.stderr.read(1):
            if byte not in b"\r\n":
                line += byte
                continue
            text, line = line.decode(errors="replace").strip(), b""
            if self.started is None and (found := re.search(r"\b(\d{16})(?:\.\d+)?$", text)):
                self.started = int(found[1]) / 1e6
                self.ready.set()
            elif found := re.search(r"speed=\s*([\d.]+)x", text):
                self.speed = float(found[1])
            elif text:
                self.said = [*self.said[-20:], text]
        self.ready.set()

    def wait(self, seconds=10):
        self.ready.wait(seconds)
        if self.started is None:
            self.stop()
            raise Oops("The screen recording didn't start. " + (self.said[-1][:200] if self.said else ""))

    def alive(self):
        return self.process.poll() is None

    def stop(self):
        if self.alive():
            try:
                self.process.stdin.write(b"q")
                self.process.stdin.flush()
                self.process.wait(15)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(5)


# ---------------------------------------------------------------- the program's own window, and keys

def own_window(show):
    """Puts the program's window away while recording, and brings it back."""
    if not WINDOWS:
        return
    from ctypes import wintypes as w
    user = ctypes.windll.user32

    def look(handle, _):
        title = ctypes.create_unicode_buffer(60)
        user.GetWindowTextW(handle, title, 60)
        # The black window goes away too, but only the program's own window comes back.
        if (title.value.startswith("Capture Studio") if show else "Capture Studio" in title.value) and user.IsWindowVisible(handle):
            user.ShowWindow(handle, 9 if show else 6)
            if show:
                user.SetForegroundWindow(handle)
        return True
    user.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(look), 0)


def hotkeys(press):
    """Ctrl+Shift+F9 records or stops, F10 pauses, F11 marks a spot and F12 saves an instant replay, whatever program is in front."""
    if not WINDOWS:
        return

    def listen():
        from ctypes import wintypes as w
        user, message = ctypes.windll.user32, w.MSG()
        for number, key in ((1, 0x78), (2, 0x79), (3, 0x7A), (4, 0x7B)):
            if not user.RegisterHotKey(None, number, 0x4000 | 0x2 | 0x4, key):
                log(f"Ctrl+Shift+F{number + 8} is used by another program")
        while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == 0x312:
                try:
                    press({1: "record", 2: "pause", 3: "mark", 4: "replay"}[message.wParam])
                except Exception as err:
                    log("Shortcut:", err)
    threading.Thread(target=listen, daemon=True).start()


def clicks(area, found, running):
    """Notes where the mouse is clicked while recording: the time, and where in the picture."""
    if not WINDOWS:
        return

    def look():
        from ctypes import wintypes as w
        user, spot, down = ctypes.windll.user32, w.POINT(), False
        while running():
            pressed = bool(user.GetAsyncKeyState(1) & 0x8000)
            if pressed and not down and user.GetCursorPos(ctypes.byref(spot)):
                found.append((time.time(), (spot.x - area["x"]) / area["w"], (spot.y - area["y"]) / area["h"]))
            down = pressed
            time.sleep(.012)
    threading.Thread(target=look, daemon=True).start()


def ask_native(text):
    """A plain yes-or-no question from Windows itself, for when the program's window is already gone."""
    if not WINDOWS:
        return False
    return ctypes.windll.user32.MessageBoxW(None, text, "Capture Studio", 0x4 | 0x20 | 0x100 | 0x10000 | 0x40000) == 6


def now():
    return time.time()
