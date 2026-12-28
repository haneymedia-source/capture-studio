"""Recordings: making them, getting them ready to edit, and keeping track of them."""
import copy
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

import brand
import camera
import captions
import combine
import layout
import live
import looks
import matte
import replay
import screen
import sound
import sync
import voice
import zoom
from base import Job, Oops, ff, length, log, quiet, replace, seal, tool, unseal

PREFS = {"source": "", "area": None, "tall": 0, "fps": 30, "quality": "standard", "cursor": True, "mic": "", "input": 1, "computer": "default", "cam_tall": 1080, "cam_fps": 30, "matte": "quick",
         "hide": True, "count": 3, "edit": {}, "save": "", "looks": {"camera": {}, "screen": {}}, "sounds": {}, "clicks": True, "replay": 0, "brand": brand.tidy({}, Path(".")), "live": {"service": "youtube", "address": "", "tall": 720, "fps": 30, "keep": True}, "export": {"tall": 1080, "fps": 30, "quality": "standard"}}
CHOICES = {"replay": (0, 15, 30, 60, 120), "tall": (0, 720, 1080, 1440, 2160), "fps": (15, 24, 30, 60), "quality": ("high", "standard", "small"), "cam_tall": (720, 1080, 2160), "cam_fps": (30, 60), "matte": tuple(matte.SIZES), "count": (0, 3, 5, 10)}


class Studio(combine.Films):
    def __init__(self, home, videos, sounds=None, cards=None):
        self.home, self.file, self.lock = home, home / "settings.json", threading.RLock()
        home.mkdir(parents=True, exist_ok=True)
        self.prefs, self.ways = {**copy.deepcopy(PREFS), "save": str(videos / "Capture Studio"), "edit": layout.tidy({}, 1)}, {}
        self.shelf = videos / "Capture Studio" / "Recordings"
        try:
            kept = json.loads(self.file.read_text("utf-8"))
            self.ways = {k: v for k, v in kept.get("ways", {}).items() if isinstance(v, int)}
            for name, value in kept.get("prefs", {}).items():
                try:
                    self.check(name, value)
                except Oops:
                    pass
        except FileNotFoundError:
            pass
        except (ValueError, OSError, AttributeError) as err:
            log("Starting with fresh settings:", err)
        self.shelf.mkdir(parents=True, exist_ok=True)
        self.mic, self.loop = sound.Mic(sounds or sound.load_sounddevice), sound.Loopback(cards or sound.load_soundcard)
        self.camera = camera.Camera(home, self._arrived, self._camera_says)
        self.camera.folder = lambda _: self.shelf / self.camera_for
        self.camera_for, self.landed = "", {}
        self.sources, self.note, self.phase, self.way, self.way_note = [], "", "idle", None, ""
        self.replay, self.live, self.cam_shape, self.replay_note = None, None, 16 / 9, ""
        self.now, self.jobs, self.jobs_lock = None, {}, threading.Lock()
        self.heavy, self.trying = threading.Lock(), threading.Lock()
        self.projects = {}
        self.load_films()
        for folder in sorted(self.shelf.iterdir()):
            if (folder / "project.json").exists():
                try:
                    self.projects[folder.name] = json.loads((folder / "project.json").read_text("utf-8"))
                except (OSError, ValueError) as err:
                    log("Couldn't open a recording:", folder.name, err)
        for name, project in self.projects.items():
            if project["status"] == "ready":
                project["edit"] = layout.tidy(project["edit"], project["seconds"])      # made by an older version, perhaps
            else:
                threading.Thread(target=self._prepare, args=(name, None), daemon=True).start()

    # -- settings --------------------------------------------------------------

    def check(self, name, value):
        if name not in PREFS:
            raise Oops("That setting doesn't exist.")
        if name in CHOICES:
            if value not in CHOICES[name]:
                raise Oops("That choice doesn't exist.")
        elif name == "edit":
            value = layout.tidy(value, 1)
            value.update(parts=[], texts=[], marks=[])
        elif name == "brand":
            value = brand.tidy(value, self.home / "brand")
        elif name == "live":
            value = {**self.prefs["live"], **{k: v for k, v in dict(value).items() if k in PREFS["live"]}}
            if value["service"] not in live.SERVICES or (value["tall"], value["fps"]) not in live.RATES or not isinstance(value["keep"], bool):
                raise Oops("That choice doesn't exist.")
            value["address"] = str(value["address"]).strip()[:300]
        elif name == "area":
            if value is not None:
                value = {k: int(value[k]) for k in ("screen", "x", "y", "w", "h")}
        elif name == "save":
            path = Path(value)
            if not path.is_absolute():
                raise Oops("Give the whole path of a folder, such as D:\\Videos.")
            try:
                path.mkdir(parents=True, exist_ok=True)
                (path / ".try").write_text("")
                (path / ".try").unlink()
            except OSError as err:
                raise Oops(f"I can't save files there ({err.strerror or err}).") from err
        elif type(value) is not type(PREFS[name]):
            raise Oops("That isn't a valid setting.")
        self.prefs[name] = value

    def save(self):
        with self.lock:
            try:
                spare = self.file.with_suffix(".new")
                spare.write_text(json.dumps({"prefs": self.prefs, "ways": self.ways}), "utf-8")
                replace(spare, self.file)
            except OSError as err:
                log("Couldn't save the settings:", err)

    def set(self, name, value):
        if self.phase != "idle" and name not in ("brand", "edit", "hide", "save", "export", "count"):
            raise Oops("Stop recording first.")
        self.check(name, value)
        self.save()
        if name in ("mic", "input"):
            self.mic.call(self.mic.open, self.prefs["mic"], self.prefs["input"])
        elif name == "computer":
            self.loop.open(value)
        elif name in ("cam_tall", "cam_fps"):
            self.camera.want = {"tall": self.prefs["cam_tall"], "fps": self.prefs["cam_fps"]}
        elif name in ("source", "area", "tall", "fps", "quality", "cursor"):
            self.warm()
        if name in ("replay", "source", "area", "tall", "fps", "quality", "cursor"):
            threading.Thread(target=self.renew_replay, daemon=True).start()

    def scan(self, first=False):
        """Looks for screens, windows and sound devices."""
        try:
            self.sources = screen.monitors() + screen.windows()
        except Exception as err:
            log("Looking for screens:", repr(err))
            self.sources = []
        ids = [s["id"] for s in self.sources]
        if self.prefs["source"] not in (*ids, "area", "none"):
            self.prefs["source"] = ids[0] if ids else "none"
        try:
            self.mic.call(self.mic.scan)
        except Exception as err:
            self.mic.problem = "I couldn't look for microphones."
            log("Looking for microphones:", repr(err))
        if first and not self.prefs["mic"] and not self.file.exists() and self.mic.list:
            self.prefs["mic"] = self.mic.list[0]["id"]
        self.mic.call(self.mic.open, self.prefs["mic"], self.prefs["input"])
        self.loop.scan()
        self.loop.open(self.prefs["computer"])
        self.camera.want = {"tall": self.prefs["cam_tall"], "fps": self.prefs["cam_fps"]}
        self.save()
        self.warm()
        threading.Thread(target=self.renew_replay, daemon=True).start()

    def look_windows(self):
        self.sources = screen.monitors() + screen.windows()

    def source(self):
        """What to record, or None for only the camera."""
        name = self.prefs["source"]
        if name == "none":
            return None
        if name == "area" and self.prefs["area"]:
            area = self.prefs["area"]
            home = next((s for s in self.sources if s["id"] == f"monitor-{area['screen']}"), None)
            if home:
                w, h = min(area["w"], home["w"]) // 2 * 2, min(area["h"], home["h"]) // 2 * 2
                x, y = min(max(0, area["x"]), home["w"] - w), min(max(0, area["y"]), home["h"] - h)
                return {**home, "id": "area", "kind": "area", "name": "Part of the screen", "x": home["x"] + x, "y": home["y"] + y, "w": max(64, w), "h": max(64, h), "screen_x": home["x"], "screen_y": home["y"]}
        found = next((s for s in self.sources if s["id"] == name), None)
        if not found:
            raise Oops("That screen or window isn't there any more. Pick what to record again.")
        return found

    def warm(self):
        """Finds the lightest way to record with these settings, before it's needed."""
        def job():
            with self.trying:
                if self.phase == "idle":
                    try:
                        source = self.source()
                        if source:
                            self.way_note = "Checking the lightest way to record…"
                            way = self._way(source)
                            self.way_note = f"Uses your {screen.NICE[way[1]]}" + (" (very light)" if way[0] == "graphics" else "")
                            self.save()
                        else:
                            self.way_note = ""
                    except Exception as err:
                        self.way_note = str(err)
        threading.Thread(target=job, daemon=True).start()

    def _way(self, source, size=None, fps=None):
        p = self.prefs
        size, fps = size or screen.size_for(source, p["tall"]), fps or p["fps"]
        key = (json.dumps(source, sort_keys=True), size, fps, p["quality"], p["cursor"])
        if not self.way or self.way[0] != key:
            self.way = key, screen.choose(source, size, fps, p["quality"], p["cursor"], self.home, self.ways)
        return self.way[1]

    # -- instant replay --------------------------------------------------------

    def renew_replay(self):
        """Starts, changes or stops the memory of the last moments, to match the settings."""
        with self.trying:
            old, self.replay = self.replay, None
            if old:
                old.stop()
            self.replay_note = ""
            if self.prefs["replay"] and self.phase == "idle":
                try:
                    source = self.source()
                    if source:
                        self.replay = replay.Replay(self.home / "replay", self._way(source), self.prefs["replay"], self.prefs["fps"], self.prefs["quality"], self.mic, self.loop)
                    else:
                        self.replay_note = "Instant replay needs a screen to watch."
                except Exception as err:
                    log("Instant replay:", repr(err))
                    self.replay_note = str(err) if isinstance(err, Oops) else "Instant replay couldn't start."

    def save_replay(self):
        memory = self.replay
        if not memory or not memory.alive():
            raise Oops("Instant replay isn't on.")
        name = time.strftime("%Y-%m-%d %H.%M.%S") + " replay"
        folder = self.shelf / name
        folder.mkdir(parents=True)
        try:
            started, sounds = memory.save(folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        now = {"camera": False, "tracks": {}, "clicks": []}
        raw = {"screen": started, "camera": 0, "mic": 0, "computer": 0}
        for kind, blocks in sounds.items():
            if blocks:
                track = sound.Track(folder / f"{kind}.raw", blocks[0][2], blocks[0][0].shape[1], min(.2, self.mic.late) if kind == "mic" else 0)
                for block, at, rate in blocks:
                    if rate == track.rate:
                        track.add(block, at)
                now["tracks"][kind] = track
                raw[kind] = [blocks[0][1], track.rate]
        edit = layout.tidy({**self.prefs["edit"], "looks": self.prefs["looks"], "sounds": self.prefs["sounds"]}, 1)
        self.projects[name] = {"id": name, "name": time.strftime("Replay %b %d, %H.%M"), "status": "preparing", "saved": False, "made": time.time(), "sources": {}, "raw": raw, "clean": {}, "edit": {**edit, "parts": []}, "seconds": 0}
        self._keep(name)
        threading.Thread(target=self._prepare, args=(name, now), daemon=True).start()
        return {"id": name}

    # -- going live ------------------------------------------------------------

    def _key_file(self, service):
        return self.home / f"stream-{service}.key"

    def keep_key(self, service, key):
        """Remembers a stream key, locked to this Windows account."""
        if service not in live.SERVICES:
            raise Oops("That choice doesn't exist.")
        key = key.strip()
        if not key:
            self._key_file(service).unlink(missing_ok=True)
            return
        if not re.fullmatch(r"[\w\-?=&./]{4,300}", key):
            raise Oops("That doesn't look like a stream key. Copy it again, without spaces.")
        self._key_file(service).write_bytes(seal(key))

    def go_live(self):
        ask = self.prefs["live"]
        address = live.SERVICES[ask["service"]] or ask["address"]
        if not re.fullmatch(r"rtmps?://[\w.\-:]+/[\w./\-]+", address):
            raise Oops("Type the server address your site gives you. It starts with rtmp:// or rtmps://.")
        try:
            key = unseal(self._key_file(ask["service"]).read_bytes())
        except (OSError, UnicodeDecodeError) as err:
            raise Oops("Paste your stream key first.") from err
        with self.lock:
            if self.phase != "idle":
                raise Oops("Stop recording first.")
            self.phase = "live"
        try:
            self.renew_replay()             # it can't run at the same time
            with self.trying:
                self.live = live.Live(self, address, key, ask["tall"], ask["fps"], ask["keep"])
        except BaseException:
            self.phase = "idle"
            threading.Thread(target=self.renew_replay, daemon=True).start()
            raise

    def end_live(self):
        now = self.live
        if now:
            now.stop()
        self.phase = "idle"
        threading.Thread(target=self.renew_replay, daemon=True).start()

    # -- recording -------------------------------------------------------------

    def _camera_says(self, text, ok=True):
        self.note = text
        log(text)

    def _arrived(self, name, path, began):
        kept = self.shelf / name / f"camera{path.suffix}"
        replace(path, kept)
        self.landed[name] = {"file": kept.name, "start": began}

    def start(self):
        with self.lock:
            if self.phase != "idle":
                raise Oops("A recording is already on its way.")
            self.phase = "starting"
        self.note, name, folder = "", "", None
        try:
            self.renew_replay()             # it can't run at the same time
            source, filming = self.source(), self.camera.connected()
            if not source and not filming:
                raise Oops("There's nothing to record. Pick a screen, or connect a camera.")
            if self.camera.source != "off" and not filming:
                raise Oops("The camera isn't connected yet. Wait for its picture, or turn the camera off.")
            if self.prefs["mic"] and not self.mic.stream:
                raise Oops(self.mic.problem or "The microphone isn't on. Pick it again, or choose No microphone.")
            free = shutil.disk_usage(self.shelf).free
            if free < 1.5e9:
                raise Oops("This disk is almost full. Free up some space first.")
            with self.trying:
                way = self._way(source) if source else None
            name = time.strftime("%Y-%m-%d %H.%M.%S")
            folder = self.shelf / name
            folder.mkdir(parents=True)
            if self.prefs["hide"] and source:
                screen.own_window(False)
                time.sleep(.45)                 # let the window finish leaving
            project = {"id": name, "name": time.strftime("Recording %b %d, %H.%M"), "status": "recording", "saved": False, "made": time.time(), "sources": {}, "raw": {}, "clean": {}, "edit": {}, "seconds": 0}
            now = {"id": name, "folder": folder, "project": project, "recorder": None, "began": 0.0, "pauses": [], "marks": [], "clicks": [], "camera": False}
            self.camera_for = name
            self.projects[name] = project
            if filming:
                now["camera"] = self.camera.begin(name)
                if not now["camera"]:
                    raise Oops("The camera didn't start filming. Check that its page is open, then try again.")
            self.mic.begin(folder / "mic.raw")
            self.loop.begin(folder / "computer.raw")
            if source:
                now["recorder"] = screen.ScreenRecorder(way, folder / "screen.raw.mp4", self.prefs["fps"], self.prefs["quality"])
                now["recorder"].wait()
            now["began"] = time.time()
            edit = layout.tidy({**self.prefs["edit"], "looks": self.prefs["looks"], "sounds": self.prefs["sounds"]}, 1)
            edit["parts"] = []
            project.update(edit=edit, matte=self.prefs["matte"])
            project["raw"] = {"screen": now["recorder"].started if now["recorder"] else 0, "camera": self.camera.shot["began"] if now["camera"] and self.camera.shot else 0,
                              "mic": [self.mic.track.started, self.mic.rate] if self.mic.track else 0, "computer": [self.loop.track.started, 48000] if self.loop.track else 0}
            self._keep(name)
            with self.lock:
                self.now, self.phase = now, "recording"
            threading.Thread(target=self._guard, args=(now,), daemon=True).start()
            if source and self.prefs["clicks"]:
                screen.clicks(source, now["clicks"], lambda: self.now is now)
            log("Recording")
        except BaseException:
            self.camera.finish(keep=False)
            for track in (self.mic.end(), self.loop.end()):
                if track:
                    track.blocks.put(None)
                    track.writer.join(5)
                    track.file.close()
            recorder = locals().get("now") and now["recorder"]
            if recorder:
                recorder.stop()
            self.projects.pop(name, None)
            if folder:
                shutil.rmtree(folder, ignore_errors=True)
            self.phase = "idle"
            threading.Thread(target=self.renew_replay, daemon=True).start()
            screen.own_window(True)
            raise
        return {"id": name}

    def _guard(self, now):
        """Watches a recording, and saves what there is if something breaks."""
        while self.now is now and self.phase == "recording":
            time.sleep(1)
            free = shutil.disk_usage(self.shelf).free
            if now["recorder"] and not now["recorder"].alive() and self.now is now and self.phase == "recording":
                self.note = "The screen recording stopped by itself. Everything up to then is safe."
                self.stop()
            elif free < 4e8:
                self.note = "The disk is full, so the recording was stopped. Everything up to then is safe."
                self.stop()

    def pause(self):
        now = self.now
        if not now:
            return
        if now["pauses"] and now["pauses"][-1][1] is None:
            now["pauses"][-1][1] = time.time()
        else:
            now["pauses"].append([time.time(), None])

    def mark(self):
        if self.now:
            self.now["marks"].append(time.time())

    def stop(self):
        with self.lock:
            if self.phase != "recording":
                raise Oops("Nothing is being recorded.")
            self.phase, now, self.now = "stopping", self.now, None
        name = now["id"]
        ended = time.time()
        if now["pauses"] and now["pauses"][-1][1] is None:
            now["pauses"][-1][1] = ended + 60
        try:
            self.camera.finish()
            if now["recorder"]:
                now["recorder"].stop()
            now["tracks"] = {"mic": self.mic.end(), "computer": self.loop.end()}
        finally:
            screen.own_window(True)
            self.projects[name].update(status="preparing", pauses=now["pauses"], marks=now["marks"], clicks=now["clicks"], ended=ended)
            self._keep(name)
            self.phase = "idle"
            threading.Thread(target=self.renew_replay, daemon=True).start()
        threading.Thread(target=self._prepare, args=(name, now), daemon=True).start()
        log("Stopped")
        return {"id": name}

    def toggle(self, what):
        """From the keyboard shortcuts."""
        if what == "record":
            (self.stop if self.phase == "recording" else self.start)()
        elif what == "replay":
            self.save_replay()
        elif what == "pause":
            self.pause()
        else:
            self.mark()

    # -- getting a recording ready ---------------------------------------------

    def _keep(self, name):
        with self.lock:
            folder, project = self.shelf / name, self.projects.get(name)
            if project and folder.exists():
                spare = folder / "project.new"
                spare.write_text(json.dumps(project), "utf-8")
                replace(spare, folder / "project.json")

    def _step(self, name, text, part=0.0):
        self.projects[name]["step"] = [text, round(part, 3)]

    def _prepare(self, name, now):
        """Turns what was recorded into files that line up. now is None after a crash."""
        project, folder = self.projects[name], self.shelf / name
        try:
            with self.heavy:
                self._ready(name, project, folder, now)
            project["status"] = "ready"
            log("Ready to edit:", project["name"])
        except Exception as err:
            log("Couldn't get the recording ready:", repr(err))
            project.update(status="broken", problem=str(err) if isinstance(err, Oops) else f"This recording couldn't be read ({err}).")
        project.pop("step", None)
        if name in self.projects:
            self._keep(name)
        if project["status"] == "ready" and "camera" in project["sources"] and project["edit"]["back"]["kind"] != "keep":
            self.start_matte(name, project.get("matte", "quick"))

    def _ready(self, name, project, folder, now):
        if project.get("imported"):
            return self._ready_file(name, project, folder)
        raw, found = project.get("raw", {}), {}
        self._step(name, "Saving the screen", .05)
        rough = folder / "screen.raw.mp4"
        if rough.exists():
            ff("-loglevel", "error", "-i", rough, "-c", "copy", "-movflags", "+faststart", folder / "screen.mp4")
            rough.unlink()
        if (folder / "screen.mp4").exists():
            found["screen"] = {"file": "screen.mp4", "start": raw["screen"], **length(folder / "screen.mp4")}
        self._step(name, "Saving the sound", .2)
        for kind, channels in (("mic", 1), ("computer", 2)):
            track, path, kept = (now or {}).get("tracks", {}).get(kind), folder / f"{kind}.raw", folder / f"{kind}.flac"
            if track:
                got = track.finish(kept)
                if got:
                    found[kind] = got
            elif path.exists() and raw.get(kind):
                sound.convert(path, kept, raw[kind][1], channels)
                found[kind] = {"file": kept.name, "start": raw[kind][0]}
            elif kept.exists() and raw.get(kind):
                found[kind] = {"file": kept.name, "start": raw[kind][0]}
            if kind in found:
                found[kind].update({"seconds": length(kept)["seconds"]})
        self._step(name, "Getting the camera's video", .3)
        if now and now["camera"]:
            while name not in self.landed and (shot := self.camera.shot) and shot["song"] == name:
                self._step(name, f"Getting the camera's video ({shot['next']} s so far)", .35)
                time.sleep(.3)
            if name in self.landed:
                found["camera"] = self.landed.pop(name)
        elif not now:
            for old in folder.glob(".filming-*"):
                try:
                    kind = "webm" if old.read_bytes()[:4] == b"\x1aE\xdf\xa3" else "mp4"
                    replace(camera.tidy(old, kind), folder / f"camera.{kind}")
                    old.unlink(missing_ok=True)
                except Oops as err:
                    log("The camera's video was lost:", err)
            for kept in (*folder.glob("camera.mp4"), *folder.glob("camera.webm")):
                found["camera"] = {"file": kept.name, "start": raw.get("camera") or raw["screen"]}
        if "camera" in found:
            about = length(folder / found["camera"]["file"])
            if about["w"]:
                found["camera"].update(about)
            else:
                del found["camera"]
        pictures = [found[k] for k in ("screen", "camera") if k in found]
        if not pictures:
            raise Oops("Nothing was recorded.")
        zero = max(s["start"] for s in found.values())
        end = min(s["start"] + s["seconds"] for s in pictures)
        if end - zero < .3:             # a source that barely overlaps shouldn't ruin the rest
            zero, end = pictures[0]["start"], pictures[0]["start"] + pictures[0]["seconds"]
        for source in found.values():
            source.update(at=zero - source["start"], pace=1.0)
        seconds = end - zero
        if "camera" in found:
            self._step(name, "Lining everything up", .55)
            cam, trusted = found["camera"], next((found[k] for k in ("mic", "computer") if k in found), None)
            cam["by"] = "clock"
            if cam["sound"] and trusted:
                move, cam["pace"], cam["by"] = sync.camera_line((folder / trusted["file"], trusted["at"]), (folder / cam["file"], cam["at"]), seconds)
                cam["at"] += move
            if cam["at"] < 0:           # the camera began a touch late: start everything when it does
                late = -cam["at"]
                for source in found.values():
                    source["at"] += late * source["pace"]
                zero, seconds = zero + late, seconds - late
            seconds = min(seconds, (cam["seconds"] - cam["at"]) / cam["pace"])
            if cam["sound"]:
                found["phone"] = {k: cam[k] for k in ("file", "at", "pace", "seconds")}
        project.update(sources=found, seconds=round(seconds, 3))
        project["spots"] = [[round(t - zero, 3), round(x, 4), round(y, 4)] for t, x, y in project.get("clicks", []) if 0 < t - zero < seconds]
        cuts = [[max(0, a - zero), min(seconds, b - zero)] for a, b in project.get("pauses", []) if b]
        parts, at = [], 0.0
        for a, b in cuts:
            if a > at:
                parts.append({"a": at, "b": a})
            at = max(at, b)
        parts.append({"a": at, "b": seconds})
        edit = project.get("edit") or {}
        edit["parts"], edit["marks"] = parts, [m - zero for m in project.get("marks", []) if 0 < m - zero < seconds]
        project["edit"] = layout.tidy(edit, seconds)
        for k, kind in enumerate(k for k in ("mic", "computer", "phone") if k in found):
            self._step(name, "Cleaning up the sound", .65 + .1 * k)
            self._clean(name, project, folder, kind, Job())
        self._step(name, "Almost ready", .95)
        ff("-loglevel", "error", "-ss", min(seconds / 2, 3), "-i", folder / pictures[0]["file"], "-frames:v", 1, "-vf", "scale=320:-2", folder / "thumb.jpg")

    def _clean(self, name, project, folder, kind, job):
        source, ask = project["sources"][kind], voice.tidy(project["edit"]["sounds"].get(kind, {}))
        key = {k: v for k, v in ask.items() if k not in ("duck", "gain")}
        old = project["clean"].get(kind)
        if old and old["key"] == key and (folder / f"clean-{kind}.flac").exists():
            return
        got = voice.clean(folder, source["file"], f"clean-{kind}.flac", ask, job, source["seconds"])
        got.update(key=key, version=(old or {}).get("version", 0) + 1, peaks=sync.peaks(folder / f"clean-{kind}.flac", source["at"], project["seconds"] * source["pace"]))
        project["clean"][kind] = got

    # -- editing ---------------------------------------------------------------

    def project(self, name, ready=True):
        project = self.projects.get(name)
        if not project:
            raise Oops("That recording isn't here any more.")
        if ready and project["status"] != "ready":
            raise Oops("That recording isn't ready yet.")
        return project, self.shelf / name

    def edit(self, name, edit):
        project, _ = self.project(name)
        project["edit"] = layout.tidy(edit, project["seconds"])
        self._keep(name)
        for group in ("looks", "sounds"):           # the next recording starts with the same look
            self.prefs[group] = copy.deepcopy(project["edit"][group])
        return project["edit"]

    def start_job(self, name, kind, text, work):
        """Runs one long task for a recording at a time."""
        if name not in self.films:
            self.project(name)
        key = f"{name}/{kind}"
        with self.jobs_lock:
            old = self.jobs.get(key)
            if old and old["state"] == "working":
                if kind == "export":
                    raise Oops("That one is already being saved.")
                old["job"].cancel()
            entry = {"id": name, "kind": kind, "text": text, "part": 0.0, "state": "working", "note": "", "at": time.time()}
            entry["job"] = Job(lambda part: entry.update(part=round(part, 3)))
            self.jobs[key] = entry

        def run():
            try:
                with self.heavy:
                    if entry["job"].cancelled:
                        raise Oops("Cancelled.")
                    entry["note"] = work(entry["job"]) or ""
                entry["state"] = "done"
            except Exception as err:
                entry.update(state="cancelled" if entry["job"].cancelled else "failed", note=str(err) if isinstance(err, Oops) else f"Something went wrong: {err}")
                if entry["state"] == "failed":
                    log(text, "failed:", repr(err))
            entry["part"] = 1.0
            entry["ended"] = time.time()
        threading.Thread(target=run, daemon=True).start()
        return entry

    def clean(self, name):
        """Applies changed sound settings."""
        project, folder = self.project(name)

        def work(job):
            for kind in ("mic", "phone", "computer"):
                if kind in project["sources"]:
                    self._clean(name, project, folder, kind, job)
            self._keep(name)
        self.start_job(name, "clean", "Cleaning up the sound", work)

    def start_matte(self, name, quality):
        project, folder = self.project(name)
        if "camera" not in project["sources"]:
            raise Oops("This recording has no camera.")
        if quality not in matte.SIZES:
            raise Oops("That choice doesn't exist.")

        def work(job):
            if project.get("cut", {}).get("quality") != quality or not (folder / "matte.mp4").exists():
                project["cut"] = {**matte.make(folder, project["sources"]["camera"]["file"], quality, job), "version": project.get("cut", {}).get("version", 0) + 1}
                self._keep(name)
        self.start_job(name, "matte", "Finding the person", work)

    def auto_color(self, name, kind):
        project, folder = self.project(name)
        if kind not in ("screen", "camera") or kind not in project["sources"]:
            raise Oops("That recording doesn't have one.")
        got, source = [], project["sources"][kind]
        for k in range(8):
            done = subprocess.run([tool(), "-nostdin", "-loglevel", "error", "-ss", f"{source['at'] + project['seconds'] * (k + .5) / 8:.2f}", "-i", source["file"], "-frames:v", "1", "-vf", "scale=160:90", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                                  capture_output=True, stdin=subprocess.DEVNULL, cwd=folder, **quiet())
            if len(done.stdout) == 160 * 90 * 3:
                got.append(np.frombuffer(done.stdout, np.uint8) / 255)
        if not got:
            raise Oops("I couldn't look at that video.")
        return looks.auto(np.concatenate(got))

    def quiet_parts(self, name, wait=.7, room=.18):
        """The stretches worth keeping, with long silences taken out."""
        project, _ = self.project(name)
        kind = next((k for k in ("mic", "phone", "computer") if k in project["clean"]), None)
        if not kind:
            raise Oops("There's no sound to go by.")
        level = np.array(project["clean"][kind]["peaks"], float)
        if len(level) < 20:
            raise Oops("This recording is too short.")
        floor, loud = np.percentile(level, 10), np.percentile(level, 95)
        if loud - floor < 25:
            raise Oops("I can't tell talking from silence in this one.")
        talking, step = level > floor + (loud - floor) * .4, .05
        keep, at = [], None
        for k, on in enumerate([*talking, False]):
            if on and at is None:
                at = k * step
            elif not on and at is not None:
                if k * step - at > .08:
                    a, b = max(0, at - room), min(project["seconds"], k * step + room)
                    if keep and a - keep[-1][1] < max(.05, wait - 2 * room):
                        keep[-1][1] = b
                    else:
                        keep.append([a, b])
                at = None
        out = []
        for part in project["edit"]["parts"]:
            out += [{**part, "a": round(max(a, part["a"]), 3), "b": round(min(b, part["b"]), 3)} for a, b in keep if min(b, part["b"]) - max(a, part["a"]) > .1]
        if not out:
            raise Oops("That would remove everything.")
        return out

    def make_captions(self, name):
        project, folder = self.project(name)
        kind = next((k for k in ("mic", "phone", "computer") if k in project["clean"] and not project["edit"]["sounds"].get(k, {}).get("off", False)), None)
        if not kind:
            raise Oops("There's no talking to write down.")

        def work(job):
            source = project["sources"][kind]
            words = captions.listen(captions.fetch(self.home, job), folder / f"clean-{kind}.flac", source["at"], project["seconds"] * source["pace"], job)
            if not words:
                raise Oops("I didn't hear any words.")
            tall = layout.shape_of(project["edit"], 1.78) < 1.2
            lines = captions.lines([[w, a / source["pace"], b / source["pace"]] for w, a, b in words], 20 if tall else 34)
            project["edit"]["captions"].update(on=True, lines=lines)
            project["heard"] = {"version": project.get("heard", {}).get("version", 0) + 1, "lines": lines}      # the editor takes them from here
            self._keep(name)
        self.start_job(name, "captions", "Writing captions", work)

    def click_zooms(self, name):
        project, _ = self.project(name)
        if "screen" not in project["sources"]:
            raise Oops("This recording has no screen.")
        found = zoom.from_clicks(project.get("spots", []), project["seconds"])
        if not found:
            raise Oops("There are no mouse clicks in this recording. You can add a zoom by hand instead.")
        return found

    def add_music(self, name, body, title=""):
        project, folder = self.project(name)
        raw, file = folder / "music.new", f"music-{time.time_ns() // 1000000}.flac"
        try:
            raw.write_bytes(body)
            try:
                ff("-loglevel", "error", "-i", raw, "-map", "0:a:0", "-vn", "-ar", 48000, "-ac", 2, "-sample_fmt", "s16", "-compression_level", 2, folder / file)
            except Oops as err:
                raise Oops("That song couldn't be opened. Use an MP3, WAV, M4A or FLAC.") from err
        finally:
            raw.unlink(missing_ok=True)
        project.setdefault("music", {})[file] = {"loud": voice.loudness(file, folder)[0], "seconds": length(folder / file)["seconds"], "name": title[:120] or "Your song"}
        self._keep(name)
        return {"file": file, **project["music"][file]}

    def export(self, name, ask):
        import render
        project, folder = self.project(name)
        tall, fps, quality, kind = ask.get("tall"), ask.get("fps"), ask.get("quality"), ask.get("kind")
        if tall not in (720, 1080, 1440, 2160) or fps not in (24, 30, 60) or quality not in render.QUALITY or kind not in ("mp4", "mp3", "wav", "srt"):
            raise Oops("Pick a size, frame rate and quality.")
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(ask.get("name", ""))).strip(" .")[:80] or project["name"]
        project["name"] = title
        self.prefs["export"] = {"tall": tall, "fps": fps, "quality": quality}
        self.save()
        frozen = copy.deepcopy(project)
        for entry in list(self.jobs.values()):
            if entry["kind"] == "draft":
                entry["job"].cancel()

        def work(job):
            if kind == "mp4" and frozen["edit"]["back"]["kind"] != "keep" and "camera" in frozen["sources"] and not (folder / "matte.mp4").exists():
                raise Oops("The background isn't ready yet. Press Try again under Background first.")
            for one in ("mic", "phone", "computer"):
                if one in frozen["sources"]:
                    self._clean(name, frozen, folder, one, job)
            home = Path(self.prefs["save"])
            home.mkdir(parents=True, exist_ok=True)
            target, k = home / f"{title}.{kind}", 2
            while target.exists():
                target, k = home / f"{title} ({k}).{kind}", k + 1
            if kind == "srt":
                if not frozen["edit"]["captions"]["lines"]:
                    raise Oops("Make the captions first, under Text.")
                captions.srt(frozen["edit"]["captions"], render.timeline(frozen["edit"]["parts"])[0], target)
                return str(target)
            render.finish(frozen, folder, target, tall, fps, quality, kind, job, self.prefs["brand"], self.home / "brand")
            project["clean"], project["saved"] = frozen["clean"], True
            self._keep(name)
            log("Saved", target)
            return str(target)
        self.start_job(name, "export", "Saving " + title, work)

    def remove(self, names):
        for name in names:
            project = self.projects.get(name)
            if not project or self.now and self.now["id"] == name:
                continue
            for key, entry in list(self.jobs.items()):
                if entry["id"] == name:
                    entry["job"].cancel()
                    del self.jobs[key]
            if project["status"] == "preparing":
                raise Oops("That one is still getting ready. Try again in a moment.")
            folder = self.shelf / name
            if folder.parent == self.shelf and folder.is_dir():
                shutil.rmtree(folder, ignore_errors=True)
                if folder.exists():
                    time.sleep(.6)
                    shutil.rmtree(folder, ignore_errors=True)
                if folder.exists() and (folder / "project.json").exists():
                    raise Oops("Windows is still using that recording. Close anything that's playing it and try again.")
            self.projects.pop(name, None)

    def size(self, name):
        try:
            return sum(f.stat().st_size for f in (self.shelf / name).iterdir() if f.is_file())
        except OSError:
            return 0

    def unsaved(self):
        return [name for name, project in self.projects.items() if not project.get("saved")]

    def close(self):
        if self.live and self.phase == "live":
            self.end_live()
        self.prefs, keep = {**self.prefs, "replay": 0}, self.prefs
        self.renew_replay()
        self.prefs = keep
        brand.clear(self.prefs["brand"], self.home / "brand")
        self.clear_drafts()
        for entry in list(self.jobs.values()):
            entry["job"].cancel()
        self.camera.close()
        self.loop.close()
        try:
            self.mic.call(self.mic._close)
        except Exception as err:
            log("While closing:", err)
        self.save()
