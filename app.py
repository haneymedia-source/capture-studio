"""Capture Studio: records the screen, a camera, a microphone and the computer's sound,
and finishes them into one video.

    python app.py        start it

Everything stays on this computer, unless you press Go live.
"""
import argparse
import io
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

import brand
import camera
import layout
import live
import looks
import matte
import render
import screen
import voice
from base import HERE, WINDOWS, Oops, log, quiet
from studio import Studio

KINDS = {".mp4": "video/mp4", ".webm": "video/webm", ".flac": "audio/flac", ".jpg": "image/jpeg", ".png": "image/png"}
SAFE = re.compile(r"(screen|camera|look)\.(mp4|webm)|(clean-)?(mic|computer|phone)\.flac|music-\d+\.flac|thumb\.jpg|picture-\w+\.jpg")


class App:
    def __init__(self, studio):
        self.studio, self.pages, self.seen, self.leaving, self.window = studio, 0, 0.0, threading.Event(), None
        self.cut_number, self.cut = -1, b""

    def state(self):
        s = self.studio
        now, peaks = s.now, (s.mic.peak, s.loop.peak)
        s.mic.peak = s.loop.peak = 0.0
        paused = bool(now and now["pauses"] and now["pauses"][-1][1] is None)
        gone = sum((b or time.time()) - a for a, b in now["pauses"]) if now else 0
        for key, entry in list(s.jobs.items()):
            if entry["state"] in ("done", "cancelled") and entry["kind"] != "export" and time.time() - entry.get("ended", 0) > 4:
                s.jobs.pop(key, None)
        quiet_mic = bool(s.mic.stream) and time.monotonic() - s.mic.heard > 2.5
        return {"phase": s.phase, "seconds": time.time() - now["began"] - gone if now else 0, "paused": paused, "marks": len(now["marks"]) if now else 0, "slow": bool(now and now["recorder"] and now["recorder"].speed < .93 and time.time() - now["began"] > 8),
                "replay": {"on": bool(s.replay and s.replay.alive()), "note": s.replay_note}, "keys": {k: s._key_file(k).exists() for k in live.SERVICES},
                "live": {"state": s.live.state, "note": s.live.note, "seconds": time.time() - s.live.began if s.live.began else 0, "slow": s.live.speed < .95 and s.live.state == "live" and time.time() - s.live.began > 12, "saved": s.live.saved} if s.live else None,
                "films": [{"id": f["id"], "name": f["name"], "saved": f["saved"], "count": len(f["clips"]), "first": f["clips"][0]["id"] if f["clips"] else ""} for f in reversed(list(s.films.values()))],
                "note": s.note, "way": s.way_note, "prefs": s.prefs, "sources": [{k: x[k] for k in ("id", "kind", "name", "w", "h")} for x in s.sources],
                "mics": [{k: d[k] for k in ("id", "name", "channels", "ours", "asio")} for d in s.mic.list], "mic": {"on": bool(s.mic.stream), "peak": peaks[0], "clipped": time.monotonic() - s.mic.clipped < 1.5 and s.mic.clipped > 0,
                                                                                                                          "problem": s.mic.problem or ("The microphone stopped sending sound. Check its cable, then press Look again." if quiet_mic else "")},
                "speakers": s.loop.list, "computer": {"on": s.loop.on, "peak": peaks[1], "problem": s.loop.problem}, "camera": s.camera.snapshot(), "windows": WINDOWS,
                "projects": [{"id": p["id"], "name": p["name"], "status": p["status"], "saved": p.get("saved", False), "seconds": p["seconds"], "step": p.get("step"), "imported": bool(p.get("imported")), "problem": p.get("problem", "")} for p in reversed(list(s.projects.values()))],
                "jobs": [{k: v for k, v in e.items() if k != "job"} for e in s.jobs.values()]}

    def disk(self):
        import shutil
        s = self.studio
        used = s.used()
        return {"free": shutil.disk_usage(s.shelf).free, "unsaved": [{"id": n, "name": s.projects[n]["name"], "seconds": s.projects[n]["seconds"], "size": s.size(n), "status": s.projects[n]["status"], "used": used.get(n, "")} for n in s.unsaved()],
                "all": sum(s.size(n) for n in s.projects), "count": len(s.projects)}

    def boxes(self, ask):
        """Where everything goes, for the previews."""
        edit = layout.tidy(ask.get("edit"), 1e9)
        a, b = (min(8.0, max(0.0, float(ask.get(k) or 0))) for k in ("screen", "camera"))
        w, h = layout.size(edit, a, 1080)
        return {"w": w, "h": h, "layouts": {name: layout.boxes(edit, name, w, h, a, b) if a or b else {} for name in layout.LAYOUTS}}

    def upload(self, name, body, what="", title=""):
        if what == "film":
            return self.studio.film_music(name, body, title)
        if what in brand.BRAND:
            return {"file": brand.add(what, body, self.studio.home / "brand")}
        if what == "music":
            return self.studio.add_music(name, body, title)
        from PIL import Image, ImageOps
        _, folder = self.studio.project(name)
        try:
            picture = ImageOps.exif_transpose(Image.open(io.BytesIO(body))).convert("RGB")
        except Exception as err:
            raise Oops("That picture couldn't be opened. Use a JPG or PNG.") from err
        picture.thumbnail((3840, 3840))
        target = folder / f"picture-{secrets.token_hex(4)}.jpg"
        picture.save(target, quality=92)
        return {"file": target.name}

    def pick_folder(self):
        """Opens the normal choose-a-folder window."""
        code = ("import tkinter as t, tkinter.filedialog as f, sys\nr = t.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
                "sys.stdout.buffer.write((f.askdirectory(initialdir=sys.argv[1], title='Save finished videos in') or '').encode())")
        done = subprocess.run([sys.executable, "-c", code, self.studio.prefs["save"]], capture_output=True, **quiet(low=False))
        if done.returncode:
            raise Oops("The folder window wouldn't open. Type the folder's path instead.")
        if path := done.stdout.decode().strip():
            self.studio.set("save", str(Path(path)))
        return {"save": self.studio.prefs["save"]}

    def show(self, path):
        path = Path(path)
        if WINDOWS:
            subprocess.Popen(["explorer", "/select,", str(path)] if path.is_file() else ["explorer", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])

    def quit(self, ask):
        if self.studio.phase != "idle":
            raise Oops("End the stream first." if self.studio.phase == "live" else "Stop recording first.")
        if any(p["status"] == "preparing" for p in self.studio.projects.values()):
            raise Oops("Your last recording is still getting ready. Try again in a moment.")
        if any(e["state"] == "working" and e["kind"] == "export" for e in self.studio.jobs.values()) and not ask.get("sure"):
            raise Oops("A video is still being saved.")
        self.studio.remove([n for n in ask.get("delete", []) if n in self.studio.unsaved()])
        threading.Timer(.4, self.leaving.set).start()

    # -- the window ------------------------------------------------------------

    def open_window(self, address):
        """A window of its own, without tabs, using Edge or Chrome. Any browser will do if neither is there."""
        self.seen = time.time()
        if WINDOWS:
            for base in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
                for inside in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
                    path = Path(os.environ.get(base, "C:\\")) / inside
                    if path.exists():
                        # Its own profile keeps the preview smooth and the webcam filming while the window is minimized.
                        subprocess.Popen([str(path), f"--app={address}", f"--user-data-dir={self.studio.home / 'window'}", "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
                                          "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "--disable-extensions", "--window-size=1440,900"])
                        return
        webbrowser.open(address)

    def watch(self, address):
        """Notices when the window is closed, asks about unsaved recordings, and ends the program."""
        s, met = self.studio, False
        while not self.leaving.wait(.5):
            met = met or self.pages > 0
            if self.pages or not met or time.time() - self.seen < 4:
                continue
            if s.phase == "live":
                log("The window was closed, so the stream ends.")
                s.end_live()
                continue
            if s.phase != "idle":
                log("The window was closed while recording, so it's opening again.")
                self.open_window(address)
                met = False
                continue
            if any(p["status"] == "preparing" for p in s.projects.values()) or any(e["state"] == "working" and e["kind"] == "export" for e in s.jobs.values()):
                continue            # finish the work first
            used = s.used()             # these are still needed by a combined video
            names = [n for n in s.unsaved() if n not in used]
            if names:
                size = sum(s.size(n) for n in names) / 1e9
                many = f"{len(names)} recordings that you haven't saved" if len(names) > 1 else "1 recording that you haven't saved"
                if screen.ask_native(f"You have {many} ({size:.1f} GB):\n\n" + "\n".join("•  " + s.projects[n]["name"] for n in names[:12]) + ("\n…" if len(names) > 12 else "")
                                     + "\n\nDelete them now? This can't be undone.\n\nChoose No to keep them for next time."):
                    try:
                        s.remove(names)
                        log("Deleted the unsaved recordings")
                    except Oops as err:
                        log(err)
            self.leaving.set()


def make_server(app, port):
    s = app.studio
    simple = {"/start": lambda a: s.start(), "/stop": lambda a: s.stop(), "/pause": lambda a: s.pause(), "/mark": lambda a: s.mark(), "/scan": lambda a: s.scan(), "/windows": lambda a: s.look_windows(),
              "/set": lambda a: s.set(a["name"], a["value"]), "/boxes": app.boxes, "/edit": lambda a: s.edit(a["id"], a["edit"]), "/clean": lambda a: s.clean(a["id"]), "/matte": lambda a: s.start_matte(a["id"], a["quality"]),
              "/auto": lambda a: s.auto_color(a["id"], a["kind"]), "/quiet": lambda a: s.quiet_parts(a["id"], min(3, max(.3, float(a.get("wait", .7))))), "/export": lambda a: s.export(a["id"], a), "/pick": lambda a: app.pick_folder(),
              "/captions": lambda a: s.make_captions(a["id"]), "/zooms": lambda a: s.click_zooms(a["id"]), "/replay": lambda a: s.save_replay(), "/live/start": lambda a: s.go_live(), "/live/stop": lambda a: s.end_live(), "/live/key": lambda a: s.keep_key(a["service"], str(a["key"])),
              "/shape": lambda a: setattr(s, "cam_shape", min(4.0, max(.25, float(a["camera"])))),
              "/film/new": lambda a: s.new_film([str(c) for c in a.get("clips", [])]), "/film/save": lambda a: s.save_film(a["id"], a["film"]), "/film/drop": lambda a: s.drop_film(a["id"]), "/film/export": lambda a: s.export_film(a["id"], a),
              "/quit": app.quit, "/camera/use": lambda a: s.camera.use(a["source"], bool(a.get("fresh")))}

    def cancel(a):
        entry = s.jobs.get(f"{a['id']}/{a['kind']}")
        if entry and entry["state"] == "working":
            entry["job"].cancel()
        else:
            s.jobs.pop(f"{a['id']}/{a['kind']}", None)

    def keep(a):
        s.project(a["id"], False)[0]["saved"] = bool(a["on"])
        s._keep(a["id"])

    def rename(a):
        s.project(a["id"], False)[0]["name"] = str(a["name"]).strip()[:80] or "Recording"
        s._keep(a["id"])
    simple.update({"/cancel": cancel, "/keep": keep, "/rename": rename, "/remove": lambda a: s.remove([a["id"]]), "/show": lambda a: app.show(s.prefs["save"] if a.get("what") == "save" else next(e["note"] for e in s.jobs.values() if e["id"] == a["id"] and e["kind"] == "export"))})

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def reply(self, body, kind="application/json", code=200, keep=False):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-cache" if keep else "no-store")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def refuse(self, text, code):
            self.close_connection = True        # the request body may be unread
            self.reply({"error": text}, code=code)

        def allowed(self):
            # Only answer to this computer's own address, so a web site can't reach the program.
            return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")

        def do_GET(self):
            path, _, query = self.path.partition("?")
            path = urllib.parse.unquote(path)
            if not self.allowed() or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return self.refuse("not allowed", 403)
            try:
                if path == "/":
                    self.reply((HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
                elif path in ("/camera.js", "/page.js", "/film.js"):
                    self.reply((HERE / path[1:]).read_bytes(), "text/javascript; charset=utf-8")
                elif path == "/state":
                    self.reply(app.state())
                elif path == "/disk":
                    self.reply(app.disk())
                elif path == "/menu":
                    self.reply({"looks": [{"id": a, "name": b, "for": c, "set": d} for a, b, c, d in looks.PRESETS], "look": looks.SLIDERS, "voices": [{"id": a, "name": b, "for": c, "set": d} for a, b, c, d in voice.PRESETS], "voice": voice.SLIDERS,
                                "gradients": render.GRADIENTS, "edit": layout.EDIT, "brand": brand.BRAND})
                elif path == "/alive":
                    self.alive()
                elif path == "/peek":
                    source = s.source()
                    if re.search(r"(^|&)whole=", query):
                        source = next(x for x in s.sources if x["id"] == urllib.parse.parse_qs(query)["whole"][0])
                    self.reply(screen.peek(source, 1280 if "big" in query else 720) if source else b"", "image/jpeg")
                elif path == "/camera/view":
                    s.camera.watching = time.time()
                    self.reply(s.camera.picture, "image/jpeg")
                elif path == "/camera/cut":
                    s.camera.watching = time.time()
                    if s.camera.picture and app.cut_number != s.camera.picture_number and s.phase == "idle":
                        app.cut_number, app.cut = s.camera.picture_number, matte.cutout(s.camera.picture)
                    self.reply(app.cut, "image/webp")
                elif path.startswith("/brand/card-"):
                    which = path[12:].removesuffix(".jpg")
                    back, top = brand.card(s.prefs["brand"][which], s.prefs["brand"], s.home / "brand", (640, 360))
                    back.paste(top, (0, 0), top)
                    picture = io.BytesIO()
                    back.save(picture, "JPEG", quality=85)
                    self.reply(picture.getvalue(), "image/jpeg")
                elif path.startswith("/brand/"):
                    if not re.fullmatch(r"(logo|intro|outro)-\d+\.(png|mp4)", path[7:]) or not (s.home / path[1:]).exists():
                        return self.refuse("not found", 404)
                    self.send_file(s.home / path[1:])
                elif path.startswith("/film/"):
                    self.reply(s.look_film(path[6:]))
                elif path.startswith("/draft/"):
                    if not re.fullmatch(r"[0-9a-f]{24}\.mp4", path[7:]) or not (s.home / "drafts" / path[7:]).exists():
                        return self.refuse("not found", 404)
                    self.send_file(s.home / "drafts" / path[7:])
                elif path.startswith("/filmmusic/"):
                    _, _, name, file = path.split("/", 3)
                    if name not in s.films or not re.fullmatch(r"music-\d+\.flac", file) or not (s.reel / name / file).exists():
                        return self.refuse("not found", 404)
                    self.send_file(s.reel / name / file)
                elif path.startswith("/project/"):
                    project = dict(s.project(path[9:])[0])
                    project["levels"] = render.balance(project)
                    self.reply(project)
                elif path.startswith("/media/"):
                    _, _, name, file = path.split("/", 3)
                    if name not in s.projects or not SAFE.fullmatch(file) or not (s.shelf / name / file).exists():
                        return self.refuse("not found", 404)
                    self.send_file(s.shelf / name / file)
                else:
                    self.refuse("not found", 404)
            except ConnectionError:
                raise
            except Oops as err:
                self.refuse(str(err), 400)
            except Exception as err:
                log("Problem:", path, repr(err))
                self.refuse("Something went wrong.", 500)

        def alive(self):
            """Stays open as long as the window does."""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            app.pages += 1
            try:
                while not app.leaving.is_set():
                    self.wfile.write(b".")
                    self.wfile.flush()
                    app.leaving.wait(1)
            except OSError:
                pass
            finally:
                app.pages -= 1
                app.seen = time.time()

        def send_file(self, path):
            with open(path, "rb") as file:
                size = path.stat().st_size
                part = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
                start, end = (int(part[1]), min(int(part[2] or size - 1), size - 1)) if part else (0, size - 1)
                if start > end:
                    return self.refuse("out of range", 416)
                self.send_response(206 if part else 200)
                for name, value in (("Content-Type", KINDS[path.suffix]), ("Accept-Ranges", "bytes"), ("Content-Length", str(end - start + 1)), ("Cache-Control", "no-store")):
                    self.send_header(name, value)
                if part:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                file.seek(start)
                left = end - start + 1
                while left and (data := file.read(min(left, 1 << 18))):
                    self.wfile.write(data)
                    left -= len(data)

        def do_POST(self):
            size = self.headers.get("Content-Length") or "0"
            path, _, query = self.path.partition("?")
            asked = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
            # Other sites can't send this header, so they can't press buttons.
            if not self.allowed() or self.headers.get("X-Capture") != "1" or not size.isdigit():
                return self.refuse("not allowed", 403)
            if path == "/import":               # these can be huge, so they go straight to the disk
                try:
                    return self.reply({"ok": True, "result": s.bring_in(self.rfile.read, int(size), re.sub(r"\.\w{2,5}$", "", asked.get("name", "")))})
                except (Oops, OSError) as err:
                    self.close_connection = True
                    return self.reply({"error": str(err)}, code=400)
            footage = path.startswith("/camera/") and path != "/camera/use"
            if int(size) > (camera.MAX_PIECE if footage else 400 << 20 if path == "/upload" else 2 << 20):
                return self.refuse("too big", 413)
            body = self.rfile.read(int(size))
            try:
                if footage:
                    return self.reply(s.camera.ask(path[8:], asked, body, "pc"))
                if path == "/upload":
                    return self.reply(app.upload(asked.get("id", ""), body, asked.get("what", ""), asked.get("name", "")))
                ask = json.loads(body or b"{}")
                if path == "/table":
                    return self.reply((np.round(looks.table(ask) * 255)).astype(np.uint8).tobytes(), "application/octet-stream")
                if path not in simple:
                    return self.refuse("not found", 404)
                answer = simple[path](ask)
                self.reply({"ok": True, "result": answer})
            except Oops as err:
                self.reply({"error": str(err)}, code=400)
            except ConnectionError:
                raise
            except Exception as err:
                log("Problem:", path, repr(err))
                self.reply({"error": f"Something went wrong: {err}"}, code=500)

        def log_message(self, *_):
            pass

        def handle(self):
            try:
                super().handle()
            except ConnectionError:
                pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = not WINDOWS       # on Windows, reuse would let two copies share one port
    return Server(("127.0.0.1", port), Handler)


def main():
    ask = argparse.ArgumentParser(description="Records the screen, a camera and sound, and finishes them into one video.")
    ask.add_argument("--port", type=int, default=8790)
    ask.add_argument("--no-window", action="store_true")
    ask = ask.parse_args()
    screen.aware()
    address = f"http://localhost:{ask.port}/"
    videos = Path.home() / ("Movies" if sys.platform == "darwin" else "Videos")
    try:
        import socket
        with socket.create_connection(("127.0.0.1", ask.port), .3):
            log("Capture Studio is already running.")
            webbrowser.open(address)
            return
    except OSError:
        pass
    studio = Studio(Path.home() / ".capturestudio", videos)
    app = App(studio)
    server = make_server(app, ask.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log("Capture Studio is on. Keep this window open; it closes by itself when you quit.")
    if not ask.no_window:
        app.open_window(address)
    threading.Thread(target=lambda: (studio.scan(first=True), studio.camera.resume()), daemon=True).start()

    def press(what):
        try:
            studio.toggle(what)
        except Oops as err:
            studio.note = str(err)
    screen.hotkeys(press)
    threading.Thread(target=app.watch, args=(address,), daemon=True).start()
    try:
        while not app.leaving.wait(1):
            pass
    except KeyboardInterrupt:
        if studio.phase == "recording":
            studio.stop()
            while any(p["status"] == "preparing" for p in studio.projects.values()):
                time.sleep(.2)
    server.shutdown()
    studio.close()


if __name__ == "__main__":
    main()
