"""Several clips put together into one video. Each clip is a recording, or a video file that was
brought in, with its own edit. The clips are finished one by one and then joined."""
import copy
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

import layout
import render
import voice
from base import Job, Oops, ff, graph, length, log, quiet, replace, tool
from render import RAW

FILM = {"shape": "wide", "clips": [], "cross": .7, "fade": False, "music": {"file": "", "name": "", "loud": -20.0, "seconds": 1.0, "gain": 0, "duck": 60}, "brand": {"logo": True, "intro": True, "outro": True}}
JOINS = ("cut", "cross", "black")
HDR = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv,"


# ---------------------------------------------------------------- the plan

def tidy(ask):
    """A film from the page, with everything unknown or out of range put right."""
    def number(value, low, high, usual):
        return min(high, max(low, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else usual
    music, mark = ({**FILM[k], **(ask.get(k) if isinstance(ask.get(k), dict) else {})} for k in ("music", "brand"))
    out = {"shape": ask.get("shape") if ask.get("shape") in layout.SHAPES else "wide", "cross": number(ask.get("cross"), .2, 3, .7), "fade": bool(ask.get("fade")), "clips": [],
           "music": {"file": str(music["file"])[:40], "name": str(music["name"])[:120], "loud": number(music["loud"], -90, 10, -20), "seconds": number(music["seconds"], .05, 1e6, 1), "gain": number(music["gain"], -30, 20, 0), "duck": number(music["duck"], 0, 100, 60)},
           "brand": {k: bool(mark[k]) for k in ("logo", "intro", "outro")}}
    for clip in (ask.get("clips") if isinstance(ask.get("clips"), list) else [])[:200]:
        if isinstance(clip, dict) and clip.get("id"):
            a, b = number(clip.get("a"), 0, 1e6, 0), number(clip.get("b"), 0, 1e6, None)
            out["clips"].append({"id": str(clip["id"])[:80], "a": a, "b": b if b is None or b > a + .2 else a + .2, "to": clip.get("to") if clip.get("to") in JOINS else "cut", "gain": number(clip.get("gain"), -30, 20, 0), "mute": bool(clip.get("mute"))})
    return out


def cutdown(parts, a, b):
    """The parts of a recording between two moments of its finished video."""
    out = []
    for part in render.timeline(parts)[0]:
        start, end = max(a, part["out"]), min(b, part["end"])
        if end - start > .02:
            piece = {k: v for k, v in part.items() if k not in ("out", "end")}
            piece.update(a=part["a"] + (start - part["out"]) * part["speed"], b=part["a"] + (end - part["out"]) * part["speed"])
            out.append(piece)
    return out


def joints(clips, longs, cross):
    """How long each change to the next clip takes. The page has the same rule."""
    return [min(cross, longs[k] * .4, longs[k + 1] * .4) if clip["to"] != "cut" and k + 1 < len(clips) else 0.0 for k, clip in enumerate(clips)]


# ---------------------------------------------------------------- making it

def piece(project, folder, work, name, size, fps, quality, job, marks, home, soft=(0, 0), gain=0.0, mute=False, wanted=True):
    """One clip as a picture without sound, and its sound as plain numbers. Returns how many frames it has."""
    whole = job.tell
    long = render.timeline(project["edit"]["parts"])[1]
    frames = max(2, round(long * fps))
    try:
        job.tell = lambda part: whole(part * .15)
        turn = None if mute else render.sound(project, folder, job)
        target = work / f"{name}.pcm"
        if turn is None:
            with open(target, "wb") as out:
                out.truncate(round(frames / fps * 48000) * 8)
        else:
            job.run([*RAW, "-i", folder / "final.pcm", "-af", f"volume={turn:.2f}dB,alimiter=limit=.89:level=0:attack=3:release=80,volume={gain:.1f}dB,apad", "-t", f"{frames / fps:.6f}", *RAW, target], frames / fps)
        if wanted:
            job.tell = lambda part: whole(.15 + part * .85)
            inputs, _, steps, _ = render.picture(project, folder, size, fps, marks, home, soft)
            pixels, squeeze = render.encoder(quality, folder)
            steps[-1] += f",tpad=stop_mode=clone:stop_duration=1,format={pixels}[v]"
            job.run([*inputs, *graph(";".join(steps), folder), "-map", "[v]", *squeeze, "-g", fps * 2, "-r", fps, "-frames:v", frames, "-video_track_timescale", 90000, work / f"{name}.mp4"], long, cwd=folder)
        whole(1.0)
        return frames
    finally:
        job.tell = whole
        render.sweep(folder)


def bookend(which, marks, home, work, size, fps, quality, job):
    """The intro or outro as a piece."""
    inputs, steps, long, _ = render.bookend(which, marks, home, size, fps, work, 0)
    pixels, squeeze = render.encoder(quality, work)
    frames = round(long * fps)
    steps[-1] += f";[{which}v]tpad=stop_mode=clone:stop_duration=1,format={pixels}[v];[{which}a]apad[a]"
    job.run([*inputs, *graph(";".join(steps), work), "-map", "[v]", *squeeze, "-g", fps * 2, "-r", fps, "-frames:v", frames, "-video_track_timescale", 90000, f"{which}.mp4", "-map", "[a]", "-t", f"{frames / fps:.6f}", *RAW, f"{which}.pcm"], long, cwd=work)
    return frames


def _mix(pieces, work, fps):
    """All the sound on one track, each piece starting exactly with its picture."""
    many = round((pieces[-1]["at"] + pieces[-1]["frames"]) / fps * 48000)
    with open(work / "final.pcm", "wb") as out:
        out.truncate(many * 8)
    whole = np.memmap(work / "final.pcm", np.float32, "r+", shape=(many, 2))
    for p in pieces:
        x, start = np.memmap(work / f"{p['name']}.pcm", np.float32, "r").reshape(-1, 2), round(p["at"] / fps * 48000)
        n = min(len(x), many - start)
        up, down = (max(1, min(n // 2, round(t * 48000))) for t in (p["in"] or .005, p["out"] or .005))
        for a in range(0, n, 480000):
            b = min(n, a + 480000)
            k = np.arange(a, b, dtype=np.float64)
            # Crossing sounds keep the same power, so there's no dip in the middle.
            shape = np.sin(np.clip((k + .5) / up, 0, 1) * np.pi / 2) * np.sin(np.clip((n - k - .5) / down, 0, 1) * np.pi / 2)
            whole[start + a:start + b] += x[a:b] * shape[:, None].astype(np.float32)
        del x
    whole.flush()
    del whole


def _music(film, folder, work, seconds, job):
    """Lays the background music under everything. It dips when there's sound in the clips."""
    ask = film["music"]
    if not ask["file"] or not (folder / ask["file"]).is_file():
        return
    level = max(-40.0, min(20.0, -29 - ask["loud"])) + ask["gain"]
    steps = (f"[0:a]aformat=sample_fmts=fltp:channel_layouts=stereo,volume={level:.2f}dB,alimiter=limit=.9:level=0,atrim=0:{seconds:.4f},afade=t=in:d=1,afade=t=out:st={max(0, seconds - 2.5):.3f}:d=2.5[song];[1:a]asplit[x][key];"
             + (f"[song][key]sidechaincompress=threshold=.018:ratio={1 + ask['duck'] / 100 * 7:.1f}:attack=80:release=900:knee=5[low]" if ask["duck"] else "[key]anullsink;[song]anull[low]") + ";[x][low]amix=2:normalize=0:duration=first[a]")
    job.run(["-stream_loop", -1, "-i", folder / ask["file"], *RAW, "-i", "final.pcm", *graph(steps, work, "sound.txt"), "-map", "[a]", "-t", f"{seconds:.4f}", *RAW, "with-music.pcm"], seconds, cwd=work)
    replace(work / "with-music.pcm", work / "final.pcm")


def finish(film, clips, folder, work, target, tall, fps, quality, kind, job, marks, home):
    """Writes the whole film. clips: [(project, its folder), ...], already copies that can be changed."""
    whole, size, sees = job.tell, layout.size({"shape": film["shape"]}, 0, tall), kind == "mp4"
    crossing = any(c["to"] == "cross" for c in film["clips"][:-1])
    between = "high" if crossing else quality           # it's only compressed twice where clips blend
    ends = [k for k in ("intro", "outro") if marks[k]["kind"] != "none" and film["brand"][k]]
    longs = []
    for (project, _), clip in zip(clips, film["clips"]):
        edit = project["edit"]
        full = render.timeline(edit["parts"])[1]
        edit["parts"] = cutdown(edit["parts"], min(clip["a"], full - .2), min(clip["b"] or full, full))
        if not edit["parts"]:
            raise Oops(f"\"{project['name']}\" has nothing left in it. Trim it less, or remove it.")
        edit.update(shape=film["shape"], fade=False, brand={**edit["brand"], "logo": film["brand"]["logo"]})
        longs.append(render.timeline(edit["parts"])[1])
    changes, pieces, at = joints(film["clips"], longs, film["cross"]), [], 0
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    room = sum(longs) * (1.2e6 if tall <= 720 else 2.5e6 if tall <= 1080 else 6e6) * 2
    if shutil.disk_usage(work).free < room:
        raise Oops(f"There isn't enough room on the disk. This needs about {room / 1e9:.0f} GB free while it's being made.")
    try:
        if "intro" in ends:
            frames = bookend("intro", marks, home, work, size, fps, between, job)
            pieces.append({"name": "intro", "at": 0, "frames": frames, "in": 0, "out": 0, "cross": 0})
            at = frames
        for k, ((project, place), clip) in enumerate(zip(clips, film["clips"])):
            job.tell = lambda part, k=k: whole((k + part) / len(clips) * (.7 if crossing else .93))
            before, after = (changes[k - 1], film["clips"][k - 1]["to"]) if k else (0, ""), (changes[k], clip["to"])
            edge = .6 if film["fade"] else 0
            soft = (before[0] / 2 if before[1] == "black" else edge if not k else 0, after[0] / 2 if after[1] == "black" and after[0] else edge if k == len(clips) - 1 else 0)
            frames = piece(project, place, work, f"clip-{k}", size, fps, between, job, marks, home, soft, clip["gain"], clip["mute"], sees)
            over = min(round(before[0] * fps), frames - 1, pieces[-1]["frames"] - 1) if before[1] == "cross" and before[0] else 0
            at -= over
            if over:
                pieces[-1]["out"] = over / fps
            pieces.append({"name": f"clip-{k}", "at": at, "frames": frames, "in": over / fps or soft[0], "out": soft[1], "cross": over})
            at += frames
        if "outro" in ends:
            frames = bookend("outro", marks, home, work, size, fps, between, job)
            pieces.append({"name": "outro", "at": at, "frames": frames, "in": 0, "out": 0, "cross": 0})
            at += frames
        seconds, done = at / fps, .7 if crossing else .93
        job.tell = lambda part: whole(done + part * .03)
        _mix(pieces, work, fps)
        _music(film, folder, work, seconds, job)
        job.tell = lambda part: whole(done + .03 + part * (.96 - done))
        spare, sound = work / f"finished.{kind}", [*RAW, "-i", "final.pcm"]
        level = "alimiter=limit=.89:level=0:attack=3:release=80"
        if not sees:
            job.run([*sound, "-af", level, *(["-c:a", "libmp3lame", "-q:a", 1] if kind == "mp3" else ["-c:a", "pcm_s24le"]), spare.name], seconds, cwd=work)
        elif not crossing:
            (work / "list.txt").write_text("ffconcat version 1.0\n" + "".join(f"file {p['name']}.mp4\nduration {p['frames'] / fps:.6f}\n" for p in pieces), "utf-8")
            job.run(["-f", "concat", "-i", "list.txt", *sound, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", level, "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", spare.name], seconds, cwd=work)
        else:
            steps, now, same = [], "p0", f"fps={fps},settb=1/{fps},format=yuv420p,setsar=1"
            for k in range(len(pieces)):
                steps.append(f"[{k}:v]{same}[p{k}]")
            for k, p in enumerate(pieces[1:], 1):
                steps.append(f"[{now}][p{k}]" + (f"xfade=transition=fade:duration={p['cross'] / fps:.6f}:offset={p['at'] / fps:.6f}" if p["cross"] else "concat=n=2:v=1:a=0") + f",{same}[j{k}]")
                now = f"j{k}"
            pixels, squeeze = render.encoder(quality, work)
            steps.append(f"[{now}]format={pixels}[v];[{len(pieces)}:a]{level}[a]")
            job.run([*(x for p in pieces for x in ("-i", f"{p['name']}.mp4")), *sound, *graph(";".join(steps), work), "-map", "[v]", "-map", "[a]", *squeeze, "-g", fps * 2, "-r", fps, "-c:a", "aac", "-b:a", "256k", "-t", f"{seconds:.6f}", "-movflags", "+faststart", spare.name], seconds, cwd=work)
        target.parent.mkdir(parents=True, exist_ok=True)
        half = target.with_name(target.name + ".part")
        shutil.copyfile(spare, half)
        replace(half, target)
        whole(1.0)
    finally:
        job.tell = whole
        shutil.rmtree(work, ignore_errors=True)


def draft(project, folder, work, target, shape, logo, job, marks, home):
    """A small, quick copy of one finished clip, for the preview."""
    project["edit"].update(shape=shape, fade=False, brand={**project["edit"]["brand"], "logo": logo})
    work.mkdir(parents=True, exist_ok=True)
    try:
        frames = piece(project, folder, work, "draft", layout.size(project["edit"], 0, 480), 30, "small", job, marks, home)
        spare = target.with_suffix(".part")
        job.run(["-i", "draft.mp4", *RAW, "-i", "draft.pcm", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-f", "mp4", spare], frames / 30, cwd=work)
        replace(spare, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- bringing in a file

def take_in(source, folder, job):
    """Turns any video file into one the editor can play. Returns what was found in it."""
    said = subprocess.run([tool(), "-hide_banner", "-nostdin", "-i", str(source)], capture_output=True, stdin=subprocess.DEVNULL, **quiet()).stderr.decode(errors="replace")
    video = next((line for line in said.splitlines() if re.search(r"Stream #.*: Video:", line) and "attached pic" not in line), "")
    about, number = length(source), re.search(r"Stream #0:(\d+)", video)
    if not number or not about["w"] or about["seconds"] < .3:
        raise Oops("That isn't a video I can open. Use an MP4, MOV, MKV or WEBM.")
    stream, sound = f"0:{number[1]}", re.search(r"Stream #.*: Audio:", said)
    ready = re.search(r"Video: h264\b.*?, yuv420p[(,]", video) and "rotation of" not in said and max(about["w"], about["h"]) <= 4096 and not re.search(r"SAR (?!1:1)", video) and about["w"] % 2 == 0 and about["h"] % 2 == 0
    if ready:
        try:
            job.run(["-i", source, "-map", stream, "-c", "copy", "-movflags", "+faststart", folder / "screen.mp4"], about["seconds"])
        except Oops:
            if job.cancelled:
                raise
            ready = False
    if not ready:
        bright = bool(re.search(r"arib-std-b67|smpte2084", video))
        most, pixels = 1920 if bright else 2560, render.encoder("high", folder)
        size = f"scale='trunc(iw*sar*min(1,{most}/max(iw*sar,ih))/2)*2':'trunc(ih*min(1,{most}/max(iw*sar,ih))/2)*2':flags=bicubic" + ("" if bright else ":out_color_matrix=bt709:out_range=tv")
        rate = min(60, round(about["fps"])) if 5 < about["fps"] < 250 else 30
        job.run(["-i", source, "-map", stream, "-vf", f"{size},{HDR if bright else ''}setsar=1,fps={rate},format={pixels[0]}", *pixels[1], "-g", rate * 2, "-movflags", "+faststart", folder / "screen.mp4"], about["seconds"])
    found = {"screen": {"file": "screen.mp4", "start": 0, **length(folder / "screen.mp4"), "sound": False}}
    if sound:
        try:
            ff("-loglevel", "error", "-i", source, "-map", "0:a:0", "-vn", "-af", "aresample=48000:async=1000:first_pts=0", "-ac", 2, "-sample_fmt", "s16", "-compression_level", 2, folder / "phone.flac")
            if length(folder / "phone.flac")["seconds"] > .2:
                found["phone"] = {"file": "phone.flac", "start": 0, "seconds": length(folder / "phone.flac")["seconds"]}
        except Oops as err:
            log("That file's sound couldn't be read:", err)
    return found


# ---------------------------------------------------------------- the list of films

class Films:
    """The part of the studio that looks after combined videos."""

    def load_films(self):
        self.reel, self.films = self.home / "films", {}
        self.reel.mkdir(parents=True, exist_ok=True)
        (self.home / "drafts").mkdir(exist_ok=True)
        for file in sorted(self.reel.glob("*/film.json")):
            try:
                kept = json.loads(file.read_text("utf-8"))
                self.films[file.parent.name] = {"id": file.parent.name, "name": str(kept["name"])[:80], "saved": bool(kept.get("saved")), **tidy(kept)}
            except (OSError, ValueError, KeyError, TypeError) as err:
                log("Couldn't open a combined video:", file.parent.name, err)

    def film(self, name):
        if name not in self.films:
            raise Oops("That video isn't here any more.")
        return self.films[name]

    def _keep_film(self, name):
        with self.lock:
            folder = self.reel / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "film.new").write_text(json.dumps(self.films[name]), "utf-8")
            replace(folder / "film.new", folder / "film.json")

    def new_film(self, clips=()):
        name = f"film-{time.time_ns() // 1000000}"
        self.films[name] = {"id": name, "name": f"My video {len(self.films) + 1}", "saved": False, **tidy({"clips": [{"id": c} for c in clips]})}
        self._keep_film(name)
        return {"id": name}

    def save_film(self, name, ask):
        old = self.film(name)
        title = str(ask.get("name", old["name"])).strip()[:80] or old["name"]
        new = tidy(ask)
        self.films[name] = {"id": name, "name": title, "saved": old["saved"] and new == {k: old[k] for k in new}, **new}
        self._keep_film(name)

    def drop_film(self, name):
        self.film(name)
        key = f"{name}/export"
        if key in self.jobs:
            self.jobs[key]["job"].cancel()
            self.jobs.pop(key, None)
        self.films.pop(name)
        shutil.rmtree(self.reel / name, ignore_errors=True)

    def used(self):
        """Recordings that a combined video still needs, and its name."""
        return {clip["id"]: film["name"] for film in self.films.values() if not film["saved"] for clip in film["clips"]}

    def film_music(self, name, body, title):
        self.film(name)
        folder, file = self.reel / name, f"music-{time.time_ns() // 1000000}.flac"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "music.new").write_bytes(body)
        try:
            ff("-loglevel", "error", "-i", folder / "music.new", "-map", "0:a:0", "-vn", "-ar", 48000, "-ac", 2, "-sample_fmt", "s16", "-compression_level", 2, folder / file)
        except Oops as err:
            raise Oops("That song couldn't be opened. Use an MP3, WAV, M4A or FLAC.") from err
        finally:
            (folder / "music.new").unlink(missing_ok=True)
        return {"file": file, "name": title[:120] or "Your song", "loud": voice.loudness(file, folder)[0], "seconds": length(folder / file)["seconds"]}

    # -- previews --------------------------------------------------------------

    def _draft_name(self, project, shape, logo):
        edit = {k: v for k, v in project["edit"].items() if k not in ("marks", "shape", "fade", "brand")}
        text = json.dumps([edit, shape, self.prefs["brand"]["logo"] if logo else 0, project.get("cut"), project["seconds"]], sort_keys=True)
        return f"{hashlib.sha256((project['id'] + text).encode()).hexdigest()[:24]}.mp4"

    def look_film(self, name):
        """A film, and how each of its clips is doing. Previews that are missing get made, one at a time."""
        film, clips, home = self.film(name), {}, self.home / "drafts"
        busy = self.phase != "idle" or any(e["state"] == "working" and e["kind"] in ("export", "draft") for e in list(self.jobs.values()))
        for one in dict.fromkeys(c["id"] for c in film["clips"]):
            project = self.projects.get(one)
            if not project or project["status"] == "broken":
                clips[one] = {"status": "gone", "name": project["name"] if project else "Deleted recording", "problem": project.get("problem", "") if project else "This recording was deleted. Remove it here too."}
                continue
            info = clips[one] = {"status": project["status"], "name": project["name"], "seconds": 0, "draft": "", "part": 0, "problem": "", "step": (project.get("step") or [""])[0]}
            if project["status"] != "ready":
                info["part"] = (project.get("step") or ["", 0])[1]
                continue
            info["seconds"] = render.timeline(project["edit"]["parts"])[1]
            file, job = self._draft_name(project, film["shape"], film["brand"]["logo"]), self.jobs.get(f"{one}/draft")
            if (home / file).exists():
                info["draft"] = file
            elif job and job.get("want") == file and job["state"] in ("working", "failed"):
                info.update(part=job["part"], problem=job["note"] if job["state"] == "failed" else "")
            elif not busy:
                busy = True
                self._draft(one, file, film["shape"], film["brand"]["logo"])
        return {"film": film, "clips": clips}

    def _draft(self, name, file, shape, logo):
        project, folder = self.project(name)
        frozen = copy.deepcopy(project)

        def work(job):
            if frozen["edit"]["back"]["kind"] != "keep" and "camera" in frozen["sources"] and not (folder / "matte.mp4").exists():
                raise Oops("Its background isn't ready yet. Open it in Finalize first.")
            for one in ("mic", "phone", "computer"):
                if one in frozen["sources"]:
                    self._clean(name, frozen, folder, one, job)
            project["clean"] = frozen["clean"]
            draft(frozen, folder, self.home / "drafting", self.home / "drafts" / file, shape, logo, job, self.prefs["brand"], self.home / "brand")
        self.start_job(name, "draft", "Getting the preview ready", work)["want"] = file

    def clear_drafts(self):
        """Keeps only the previews that are still in use."""
        wanted = {self._draft_name(self.projects[c["id"]], film["shape"], film["brand"]["logo"]) for film in self.films.values() for c in film["clips"] if self.projects.get(c["id"], {}).get("status") == "ready"}
        for old in (self.home / "drafts").glob("*"):
            if old.name not in wanted:
                old.unlink(missing_ok=True)
        for film in self.films.values():
            for old in (self.reel / film["id"]).glob("music-*.flac"):
                if old.name != film["music"]["file"]:
                    old.unlink(missing_ok=True)

    # -- the finished film -----------------------------------------------------

    def export_film(self, name, ask):
        film = copy.deepcopy(self.film(name))
        tall, fps, quality, kind = ask.get("tall"), ask.get("fps"), ask.get("quality"), ask.get("kind")
        if tall not in (720, 1080, 1440, 2160) or fps not in (24, 30, 60) or quality not in render.QUALITY or kind not in ("mp4", "mp3", "wav"):
            raise Oops("Pick a size, frame rate and quality.")
        if not film["clips"]:
            raise Oops("Add a clip first.")
        for clip in film["clips"]:
            project = self.projects.get(clip["id"])
            if not project or project["status"] != "ready":
                raise Oops("One of the clips isn't ready yet." if project and project["status"] == "preparing" else "One of the clips was deleted. Remove it from the timeline first.")
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", film["name"]).strip(" .") or "My video"
        self.prefs["export"] = {"tall": tall, "fps": fps, "quality": quality}
        self.save()
        for entry in list(self.jobs.values()):              # the real thing goes before previews
            if entry["kind"] == "draft":
                entry["job"].cancel()
        frozen = [(copy.deepcopy(self.projects[c["id"]]), self.shelf / c["id"]) for c in film["clips"]]

        def work(job):
            for project, folder in frozen:
                if project["edit"]["back"]["kind"] != "keep" and "camera" in project["sources"] and not (folder / "matte.mp4").exists():
                    raise Oops(f"The background of \"{project['name']}\" isn't ready yet. Open it in Finalize first.")
                for one in ("mic", "phone", "computer"):
                    if one in project["sources"]:
                        project["clean"] = self.projects[project["id"]]["clean"]
                        self._clean(project["id"], project, folder, one, job)
            home = self.prefs["save"]
            target, k = Path(home) / f"{title}.{kind}", 2
            while target.exists():
                target, k = Path(home) / f"{title} ({k}).{kind}", k + 1
            finish(film, frozen, self.reel / name, self.home / "joining", target, tall, fps, quality, kind, job, self.prefs["brand"], self.home / "brand")
            if name in self.films:
                self.films[name]["saved"] = tidy(film) == tidy(self.films[name])
                self._keep_film(name)
            for clip in film["clips"]:
                if clip["id"] in self.projects:
                    self.projects[clip["id"]]["saved"] = True
                    self._keep(clip["id"])
            log("Saved", target)
            return str(target)
        self.start_job(name, "export", "Saving " + title, work)

    # -- files from elsewhere --------------------------------------------------

    def bring_in(self, read, size, title):
        """Copies a video file in and gets it ready. read(n) gives the next bytes."""
        if size < 1000:
            raise Oops("That file is empty.")
        if shutil.disk_usage(self.shelf).free < size * 2 + 5e8:
            raise Oops("There isn't enough room on the disk for that file.")
        name, k = time.strftime("%Y-%m-%d %H.%M.%S") + " file", 2
        with self.lock:
            while (self.shelf / name).exists():
                name, k = time.strftime("%Y-%m-%d %H.%M.%S") + f" file {k}", k + 1
            folder = self.shelf / name
            folder.mkdir(parents=True)
        try:
            with open(folder / "import.part", "wb") as out:
                left = size
                while left:
                    data = read(min(left, 1 << 20))
                    if not data:
                        raise Oops("The file didn't arrive in full. Try again.")
                    out.write(data)
                    left -= len(data)
            replace(folder / "import.part", folder / "import.src")
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self.projects[name] = {"id": name, "name": title.strip()[:80] or "Clip", "status": "preparing", "saved": False, "imported": True, "made": time.time(), "sources": {}, "clean": {}, "edit": layout.tidy({"layout": "screen"}, 1), "seconds": 0}
        self.projects[name]["edit"]["parts"] = []
        self._keep(name)
        threading.Thread(target=self._prepare, args=(name, None), daemon=True).start()
        return {"id": name}

    def _ready_file(self, name, project, folder):
        job = Job(lambda part: self._step(name, "Bringing the file in", part * .8))
        found = take_in(folder / "import.src", folder, job)
        seconds = found["screen"]["seconds"]
        for source in found.values():
            source.update(at=0.0, pace=1.0)
        project.update(sources=found, seconds=round(seconds, 3), spots=[])
        project["edit"] = layout.tidy({**project["edit"], "parts": []}, seconds)
        if "phone" in found:
            self._step(name, "Cleaning up the sound", .85)
            self._clean(name, project, folder, "phone", Job())
        ff("-loglevel", "error", "-ss", min(seconds / 2, 3), "-i", folder / "screen.mp4", "-frames:v", 1, "-vf", "scale=320:-2", folder / "thumb.jpg")
        (folder / "import.src").unlink(missing_ok=True)
