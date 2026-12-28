"""Going live. The screen, camera and sound are put together as they happen and sent to YouTube, Twitch or anywhere else.

The camera's video arrives about a second behind, so everything is matched by the clock
and viewers get it all in step, a few seconds later.
"""
import collections
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

import brand
import layout
import looks
import render
import screen
import voice
from base import MODELS, Oops, ff, graph, log, quiet, replace, tool

SERVICES = {"youtube": "rtmps://a.rtmps.youtube.com/live2", "twitch": "rtmp://live.twitch.tv/app", "other": ""}
RATES = {(720, 30): 4000, (720, 60): 5500, (1080, 30): 6000, (1080, 60): 6000}
MORE = {(1080, 30): 9000, (1080, 60): 11000}        # YouTube takes more than Twitch does


class Feed:
    """Hands live data to ffmpeg over a connection inside this computer."""

    def __init__(self):
        self.door = socket.create_server(("127.0.0.1", 0))
        self.address = f"tcp://127.0.0.1:{self.door.getsockname()[1]}"
        self.line, self.bell, self.size, self.ended = collections.deque(), threading.Condition(), 0, False
        threading.Thread(target=self._run, daemon=True).start()

    def put(self, data):
        with self.bell:
            if not self.ended:
                self.line.append(data)
                self.size += len(data)
                self.bell.notify()

    def close(self):
        with self.bell:
            self.ended = True
            self.bell.notify()

    def _run(self):
        try:
            self.door.settimeout(20)
            line, _ = self.door.accept()
            with line:
                line.settimeout(None)
                while True:
                    with self.bell:
                        self.bell.wait_for(lambda: self.line or self.ended)
                        if not self.line:
                            return
                        data = self.line.popleft()
                        self.size -= len(data)
                    line.sendall(data)
        except OSError:
            pass
        finally:
            with self.bell:
                self.ended = True
                self.line.clear()
            self.door.close()


class Sound:
    """One sound, kept in step with the clock. Missing sound becomes silence, so the stream never waits for it."""

    def __init__(self, begin, rate, channels, late):
        self.feed, self.begin, self.rate, self.channels, self.late, self.count, self.lock = Feed(), begin, rate, channels, late, 0, threading.Lock()

    def add(self, block, at):
        with self.lock:
            first = round((at - self.late - self.begin) * self.rate) - len(block)       # where this block belongs
            if first < 0 and self.count == 0:
                block = block[-first:]
                first = 0
            if len(block):
                self._fill(first, .25)
                self._send(block)

    def tick(self, now):
        with self.lock:
            self._fill(round((now - self.begin - .8) * self.rate), .02)

    def _fill(self, want, slack):
        gap = want - self.count
        if gap > slack * self.rate or (self.count == 0 and gap > 0):
            self._send(np.zeros((gap, self.channels), np.float32))

    def _send(self, block):
        self.feed.put(np.asarray(block, np.float32).tobytes())
        self.count += len(block)


def squeeze(name, rate, fps):
    """Settings for a steady stream."""
    steady = ["-b:v", f"{rate}k", "-maxrate", f"{rate}k", "-bufsize", f"{rate * 2}k"]
    kind = {"h264_qsv": ["-preset", "veryfast"], "h264_amf": ["-quality", "speed", "-rc", "cbr"], "h264_nvenc": ["-preset", "p4", "-rc", "cbr"], "h264_mf": ["-hw_encoding", 1, "-rate_control", "cbr"],
            "libx264": ["-preset", "veryfast", "-x264-params", "nal-hrd=cbr:scenecut=0"]}[name]
    return ["-c:v", name, *kind, *steady, "-g", fps * 2, "-bf", 0, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def picture(edit, looks_, size, fps, shapes, order, folder, marks, home):
    """The filter instructions that put the live pictures together. order says which input is which."""
    w, h = size
    plan = layout.boxes(edit, edit["layout"], w, h, shapes.get("screen", 0), shapes.get("camera", 0))
    inputs, steps, count = [], [], len(order)

    def still(image, name):
        nonlocal count
        image.save(folder / name)
        inputs.extend(["-i", name])
        count += 1
        return count - 1
    drop, main = edit["backdrop"], order[0]
    whole = any(b["x"] <= 0 and b["y"] <= 0 and b["w"] >= w and b["h"] >= h and not b["round"] for b in plan.values())
    steps.append(f"[0:v]trim=start=0,fps={fps}:start_time=0,setsar=1,split[m0][m1]")
    if drop["kind"] == "blur" and not whole:
        cx, cy, cw, ch = layout.cover(shapes[main], w / h)
        steps.append(f"[m1]crop=iw*{cw:.5f}:ih*{ch:.5f}:iw*{cx:.5f}:ih*{cy:.5f},scale={w // 32 * 2}:{h // 32 * 2}:flags=area,gblur=sigma=3,format=gbrp,colorlevels=romax=.72:gomax=.72:bomax=.72,"
                     f"scale={w}:{h}:flags=bilinear:out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1[on]")
    else:
        number = still(render.backdrop("color" if drop["kind"] == "blur" else drop["kind"], drop["value"], size, folder), "live-back.png")
        steps.append(f"[m1]scale={w}:{h}:flags=neighbor,format=yuv420p[tempo];[{number}:v]{render.TO_VIDEO},format=yuv420p,setsar=1[still];[tempo][still]overlay=0:0:eof_action=repeat[on]")
    streams = {main: "[m0]"}
    if len(order) > 1:
        steps.append(f"[1:v]trim=start=0,fps={fps}:start_time=0,setsar=1[c0]")
        streams[order[1]] = "[c0]"
    for kind in ("screen", "camera"):
        if kind not in streams:
            continue
        box = plan.get(kind)
        if not box:
            steps.append(f"{streams[kind]}nullsink")
            continue
        cx, cy, cw, ch = box["crop"]
        flip = kind == "camera" and edit["cam"]["mirror"]
        cx = 1 - cx - cw if flip else cx
        look = looks_.get(kind, {})
        color = []
        if not looks.plain(look):
            looks.write(look, folder / f"live-{kind}.cube")
            color = [f"lut3d=file=live-{kind}.cube:interp=trilinear", render.TO_VIDEO]
        steps.append(f"{streams[kind]}crop=iw*{cw:.5f}:ih*{ch:.5f}:iw*{cx:.5f}:ih*{cy:.5f},{'hflip,' if flip else ''}scale={box['w']}:{box['h']}:flags=bilinear:out_color_matrix=bt709:out_range=tv,setsar=1,{','.join([*color, 'format=yuv420p'])}[{kind}]")
        name = f"[{kind}]"
        if box["round"]:
            number = still(render.rounded((box["w"], box["h"]), box["round"]), f"live-mask-{kind}.png")
            under, x, y = render.frame_under(box, size, edit["cam"]["border"] if kind == "camera" else 0)
            below = still(under, f"live-under-{kind}.png")
            steps.append(f"[{number}:v]format=gray[{kind}m];{name}[{kind}m]alphamerge[{kind}z];[{below}:v]{render.TO_VIDEO},format=yuva420p[{kind}u];[on][{kind}u]overlay={x}:{y}:eof_action=repeat[on]")
            name = f"[{kind}z]"
        steps.append(f"[on]{name}overlay={box['x']}:{box['y']}:eof_action={'pass' if kind != main else 'endall'}[on]")
    if marks["logo"]["file"] and edit["brand"]["logo"]:
        image, x, y = brand.logo(marks, home, size)
        number = still(image, "live-logo.png")
        steps.append(f"[{number}:v]{render.TO_VIDEO},format=yuva420p[logo];[on][logo]overlay={x}:{y}:eof_action=repeat[on]")
    # Each step needs its own name for the picture so far.
    text, k, out = ";".join(steps), 0, ""
    for bit in re.split(r"(\[on\])", text):
        if bit != "[on]":
            out += bit
        elif out.endswith(";"):
            out += f"[on{k - 1}]"
        else:
            out += f"[on{k}]"
            k += 1
    return inputs, out, f"[on{k - 1}]"


class Live:
    def __init__(self, studio, address, key, tall, fps, keep):
        self.s, self.address, self.key, self.tall, self.fps, self.keep = studio, address, key, tall, fps, keep
        self.state, self.note, self.began, self.speed, self.tries, self.stopping = "connecting", "", 0.0, 1.0, 0, False
        self.folder, self.saved = studio.home / "live", ""
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "voice.rnnn").write_bytes((MODELS / "voice.rnnn").read_bytes())
        self.recorder = self.process = None
        self.feeds, self.sounds, self.said, self.part = [], [], [], 0
        try:
            self._go()
        except BaseException:
            self._end()
            raise
        threading.Thread(target=self._watch, daemon=True).start()

    def _go(self):
        s, prefs = self.s, self.s.prefs
        edit, source, filming = layout.tidy(prefs["edit"], 1), s.source(), s.camera.connected()
        marks, home = prefs["brand"], s.home / "brand"
        rate = {**RATES, **(MORE if "youtube" in self.address else {})}[self.tall, self.fps]
        want = layout.size(edit, source["w"] / source["h"] if source else 0, self.tall)
        self.feeds, self.sounds, self.said = [], [], []
        # A screen by itself is sent just as it's recorded, which is much less work.
        plain = source and (not filming or edit["layout"] == "screen") and not (marks["logo"]["file"] and edit["brand"]["logo"]) and looks.plain(prefs["looks"].get("screen", {})) \
            and abs(source["w"] / source["h"] - want[0] / want[1]) < .02 and not edit["pad"] and not edit["round"]
        order, args, starts = [], [], {}
        if source:
            size = want if plain else screen.size_for(source, self.tall)
            way = s._way(source, size, self.fps)
            feed = Feed()
            self.feeds.append(feed)
            self.recorder = screen.ScreenRecorder(way, "pipe:1", self.fps, "standard", ["-f", "mpegts", "-flush_packets", 1, "-muxdelay", 0, "-muxpreload", 0], squeeze(way[1], rate, self.fps) if plain else None, feed.put)
            order.append("screen")
        if filming and not plain:
            feed = Feed()
            self.feeds.append(feed)
            s.camera.tap = feed.put
            s.camera_for = str(self.folder)
            if not s.camera.begin("live"):
                raise Oops("The camera didn't start. Check that its page is open, then try again.")
            order.append("camera")
            starts["camera"] = s.camera.shot["began"] - .1         # a camera shows things about this late
        if not order:
            raise Oops("There's nothing to stream. Pick a screen, or connect a camera.")
        if source:
            self.recorder.wait()
            starts["screen"] = self.recorder.started
        self.begin = begin = max(starts.values()) + .1
        for kind, feed in zip(order, self.feeds):
            form = "mpegts" if kind == "screen" else "matroska" if s.camera.shot["kind"] == "webm" else "mov"
            args += ["-thread_queue_size", 1024, "-itsoffset", f"{starts[kind] - begin:.4f}", "-probesize", "2M", "-analyzeduration", "1500000", "-f", form, "-i", feed.address]
        ears, count = [], len(order)
        for name, ear, channels in (("mic", s.mic, 1), ("computer", s.loop, 2)):
            if name == "mic" and s.mic.stream or name == "computer" and (s.loop.thread or not s.mic.stream):
                one = Sound(begin, s.mic.rate if name == "mic" else 48000, channels, min(.2, s.mic.late) if name == "mic" else 0)
                args += ["-thread_queue_size", 4096, "-f", "f32le", "-ar", one.rate, "-ac", channels, "-i", one.feed.address]
                self.sounds.append(one)
                ears.append(name)
                ear.tap = one.add
        steps, asks = [], {k: voice.tidy(prefs["sounds"].get(k, {})) for k in ("mic", "computer")}
        for k, name in enumerate(ears):
            level = "dynaudnorm=f=250:g=9:p=.5:m=14," if name == "mic" else ("volume=-11dB," if "mic" in ears else "")
            steps.append(f"[{count + k}:a]aresample=48000,{''.join(c + ',' for c in voice.chain(asks[name]))}aformat=sample_fmts=fltp:channel_layouts=stereo,{level}volume={asks[name]['gain']:.1f}dB[{name}]")
        if len(ears) == 2:
            steps.append(f"[mic]asplit[mic1][mic2];[computer][mic2]sidechaincompress=threshold=.03:ratio={1 + max(20, asks['computer']['duck']) / 100 * 9:.1f}:attack=40:release=500[low];[mic1][low]amix=2:normalize=0,alimiter=limit=.89:level=0[a]")
        else:
            steps.append(f"[{ears[0]}]alimiter=limit=.89:level=0[a]")
        if plain:
            video = ["-map", "0:v:0", "-c:v", "copy", "-tag:v", 7]       # 7 is H.264 in a live stream
        else:
            shapes = {"screen": source["w"] / source["h"] if source else 0, "camera": s.cam_shape}
            pictures, text, last = self._picture(edit, prefs, want, shapes, order, len(ears), marks, home)
            args += pictures
            pixels, _ = render.encoder("standard", self.folder)
            steps.append(f"{text};{last}format={pixels}[v]")
            video = ["-map", "[v]", *squeeze(render._encoders.get("name", "libx264"), rate, self.fps)]
        link = f"{self.address.rstrip('/')}/{self.key}"
        self.part += 1
        copy = f"copy-{self.part}.ts"
        out = ["-f", "tee", f"[f=flv:onfail=abort:flvflags=no_duration_filesize]{link}|[f=mpegts:onfail=ignore]{copy}"] if self.keep else ["-f", "flv", "-flvflags", "no_duration_filesize", link]
        self.process = subprocess.Popen([tool(), "-y", "-hide_banner", "-nostdin", "-loglevel", "warning", "-stats", "-stats_period", "1", *map(str, args), *map(str, graph(";".join(steps), self.folder, "live.txt")), *map(str, video), "-map", "[a]",
                                         "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-flags", "+global_header", "-max_interleave_delta", "0", *out], stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, cwd=self.folder, **quiet(low=False))
        self.ready, self.process_began = 0.0, time.time()
        threading.Thread(target=self._listen, args=(self.process,), daemon=True).start()

    def _picture(self, edit, prefs, want, shapes, order, sounds, marks, home):
        # Still pictures come after the live inputs, so their numbers start later.
        inputs, text, last = picture(edit, prefs["looks"], want, self.fps, {k: shapes[k] for k in order}, order, self.folder, marks, home)
        first = len(order)
        text = re.sub(r"\[(\d+):v\]", lambda m: f"[{int(m[1]) + (sounds if int(m[1]) >= first else 0)}:v]", text)
        return inputs, text, last

    def _listen(self, process):
        line = b""
        while byte := process.stderr.read(1):
            if byte not in b"\r\n":
                line += byte
                continue
            text, line = line.decode(errors="replace").strip().replace(self.key, "•••"), b""
            if found := re.search(r"time=(\d+):(\d+):([\d.]+).*speed=\s*([\d.]+)x", text):
                sent = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
                if sent > 1 and not self.ready:
                    self.ready = time.time()
                    self.state, self.note = "live", ""
                    self.began = self.began or time.time()
                    log("Live")
                self.speed = float(found[4])
            elif text:
                self.said = [*self.said[-12:], text]

    def _watch(self):
        while not self.stopping:
            time.sleep(.2)
            now = time.time()
            for one in self.sounds:
                one.tick(now)
            shot = self.s.camera.shot
            if len(self.feeds) > 1 and shot and now - shot["heard"] > 6 and not self.feeds[-1].ended:
                self.note = "The camera dropped out, so the stream carries on without it."
                self.feeds[-1].close()
            behind = max((f.size for f in self.feeds), default=0) > 80 << 20
            gone = self.process.poll() is not None or (self.recorder and not self.recorder.alive()) or behind or (not self.ready and now - self.process_began > 30)
            if gone and not self.stopping:
                reason = " ".join(self.said[-3:])
                log("The stream stopped:", reason[:300] or "no reason given")
                lasted = self.ready and now - self.ready > 20
                self.tries = 0 if lasted else self.tries + 1
                self._end()
                if not self.began or self.tries > 4:
                    self.state = "failed"
                    self.note = ("The stream couldn't start. Check the stream key and your internet, and that streaming is switched on for your account." if not self.began else "The connection was lost and wouldn't come back.")
                    break
                self.state, self.note = "reconnecting", "The connection dropped. Trying again…"
                time.sleep(min(10, 2 + self.tries * 2))
                if self.stopping:
                    break
                try:
                    self._go()
                except Exception as err:
                    log("Trying again:", err)
        self._save_copy()
        if not self.stopping:
            self.s.phase = "idle"
            self.s.renew_replay()

    def _end(self):
        s = self.s
        s.mic.tap = s.loop.tap = s.camera.tap = None
        if self.recorder:
            self.recorder.stop()
        for feed in (*self.feeds, *(one.feed for one in self.sounds)):
            feed.close()
        s.camera.finish(keep=False)
        if self.process and self.process.poll() is None:
            try:
                self.process.wait(8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        self.recorder = None

    def stop(self):
        self.stopping = True
        self._end()

    def _save_copy(self):
        """Keeps the stream as a normal video in the save folder."""
        parts = [p for p in sorted(self.folder.glob("copy-*.ts")) if p.stat().st_size > 50000]
        try:
            home = Path(self.s.prefs["save"])
            for k, part in enumerate(parts):
                name = time.strftime("Live stream %Y-%m-%d %H.%M", time.localtime(self.began or time.time())) + (f" part {k + 1}" if len(parts) > 1 else "")
                target, n = home / f"{name}.mp4", 2
                while target.exists():
                    target, n = home / f"{name} ({n}).mp4", n + 1
                home.mkdir(parents=True, exist_ok=True)
                spare = target.with_name(target.name + ".part")
                ff("-loglevel", "error", "-i", part, "-c", "copy", "-movflags", "+faststart", "-f", "mp4", spare)
                replace(spare, target)
                self.saved = str(target)
                log("Saved", target)
        except (Oops, OSError) as err:
            log("The copy of the stream couldn't be saved:", err)
            self.note = "The copy of the stream couldn't be saved."
        if self.state != "failed":
            self.state = "ended"
        for old in self.folder.glob("*"):
            if old.suffix != ".ts" or self.saved:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass                # still being let go of; the next stream clears it
