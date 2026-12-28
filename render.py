"""Makes the finished video out of the separate recordings."""
import subprocess

import numpy as np

import brand
import captions
import layout
import looks
import screen
import voice
import zoom
from base import WINDOWS, Job, Oops, ff, graph, log, quiet, replace, tool

GRADIENTS = {"dusk": ("#2b1b4d", "#c2506b"), "ocean": ("#0c2a4a", "#1f8a8c"), "ember": ("#3a1010", "#e0762f"), "mint": ("#0f3b33", "#8fd3a8"), "slate": ("#15181d", "#4a5563"), "paper": ("#e9e4da", "#c9c2b4")}
RAW = ["-f", "f32le", "-ar", 48000, "-ac", 2]           # how sound is kept between steps: plain numbers, nothing to misread
TO_VIDEO = "scale=out_color_matrix=bt709:out_range=tv"


def hexed(text, usual="#1f3b57"):
    text = text if isinstance(text, str) and len(text) == 7 and text[0] == "#" else usual
    try:
        return tuple(int(text[k:k + 2], 16) for k in (1, 3, 5))
    except ValueError:
        return hexed(usual)


def backdrop(kind, value, size, folder):
    """A still picture for behind things."""
    from PIL import Image, ImageOps
    if kind == "image" and value and (folder / value).is_file() and "/" not in value and "\\" not in value:
        return ImageOps.fit(ImageOps.exif_transpose(Image.open(folder / value)).convert("RGB"), size)
    if kind == "gradient":
        a, b = (np.array(hexed(c), float) for c in GRADIENTS.get(value, GRADIENTS["dusk"]))
        y, x = np.mgrid[0:size[1], 0:size[0]]
        part = ((x / size[0] + y / size[1]) / 2)[..., None]
        grain = np.random.default_rng(1).uniform(-.6, .6, (size[1], size[0], 1))       # hides the steps between colors
        return Image.fromarray(np.clip(a + (b - a) * part + grain, 0, 255).astype(np.uint8))
    return Image.new("RGB", size, hexed(value, "#101317"))


def rounded(size, corner):
    from PIL import Image, ImageDraw
    big = Image.new("L", (size[0] * 3, size[1] * 3), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, size[0] * 3 - 1, size[1] * 3 - 1), corner * 3, 255)
    return big.resize(size, Image.LANCZOS)


def frame_under(box, size, border):
    """A soft shadow, and a white edge if wanted, that sits below a box."""
    from PIL import Image, ImageFilter
    room = max(8, round(min(size) * .03)) // 2 * 2
    whole = Image.new("RGBA", (box["w"] + 2 * room, box["h"] + 2 * room), (0, 0, 0, 0))
    mask = Image.new("L", whole.size, 0)
    mask.paste(rounded((box["w"], box["h"]), box["round"]), (room, room))
    whole.putalpha(mask.filter(ImageFilter.GaussianBlur(room * .4)).point(lambda v: int(v * .55)))
    edge = round(border / 100 * min(size) * .02)
    if edge:
        ring = rounded((box["w"] + 2 * edge, box["h"] + 2 * edge), box["round"] + edge)
        whole.paste(Image.new("RGBA", ring.size, (255, 255, 255, 255)), (room - edge, room - edge), ring)
    return whole, box["x"] - room, box["y"] - room


def font(tall):
    from PIL import ImageFont
    for name in ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, tall)
        except OSError:
            continue
    return ImageFont.load_default(tall)


def title(text, size):
    """A line or two of text as a picture, and where it goes."""
    from PIL import Image, ImageDraw
    w, h = size
    tall = max(12, round(text["size"] / 100 * min(size) * 1.25))
    letters = font(tall)
    lines, draw = [], ImageDraw.Draw(Image.new("L", (1, 1)))
    for line in text["text"].splitlines():
        now = ""
        for word in line.split():
            if now and draw.textlength(f"{now} {word}", letters) > w * .84:
                lines.append(now)
                now = word
            else:
                now = f"{now} {word}".strip()
        lines.append(now)
    step, room = round(tall * 1.28), round(tall * .5)
    wide = round(max(draw.textlength(line, letters) for line in lines)) + 2 * room
    high = step * len(lines) + room
    picture = Image.new("RGBA", (wide // 2 * 2 + 2, high // 2 * 2 + 2), (0, 0, 0, 0))
    draw, left = ImageDraw.Draw(picture), text["place"] == "corner"
    if text["style"] == "box":
        draw.rounded_rectangle((0, 0, picture.width - 1, picture.height - 1), round(tall * .3), (14, 16, 20, 215))
    elif text["style"] == "bar":
        draw.rectangle((0, 0, picture.width - 1, picture.height - 1), (14, 16, 20, 215))
        draw.rectangle((0, 0, round(tall * .16), picture.height), (255, 178, 36, 255))
    for k, line in enumerate(lines):
        x = room if left else (picture.width - draw.textlength(line, letters)) / 2
        y = room / 2 + k * step
        if text["style"] == "shadow":
            for spread in (3, 2, 1):
                draw.text((x + tall * .02 * spread, y + tall * .03 * spread), line, (0, 0, 0, 90), letters)
            draw.text((x, y), line, (255, 255, 255, 255), letters, stroke_width=max(1, tall // 24), stroke_fill=(0, 0, 0, 170))
        else:
            draw.text((x, y), line, (255, 255, 255, 255), letters)
    edge = round(min(size) * .06)
    x = edge if left else (w - picture.width) // 2
    y = {"top": edge, "middle": (h - picture.height) // 2}.get(text["place"], h - picture.height - edge)
    return picture, max(0, x) // 2 * 2, max(0, y) // 2 * 2


# ---------------------------------------------------------------- the picture

def timeline(parts):
    """Each part with where it lands in the finished video."""
    out, at = [], 0.0
    for part in parts:
        long = (part["b"] - part["a"]) / part["speed"]
        out.append({**part, "out": at, "end": at + long})
        at += long
    return out, at


def spans(parts, wanted):
    """The stretches of the finished video whose parts are wanted, as an on/off rule for a filter."""
    joined = []
    for part in parts:
        if wanted(part):
            if joined and abs(joined[-1][1] - part["out"]) < 1e-6:
                joined[-1][1] = part["end"]
            else:
                joined.append([part["out"], part["end"]])
    return joined


def rule(joined, total):
    if len(joined) == 1 and joined[0][0] < 1e-6 and joined[0][1] > total - 1e-6:
        return ""
    return ":enable='" + "+".join(f"gte(t,{a:.4f})*lt(t,{b:.4f})" for a, b in joined) + "'"


def cutting(parts, first, pace, fps):
    """Keeps only the wanted parts of a recording, at their speeds, in step with everything else."""
    out = [f"setpts=PTS/{pace:.8f}"]
    if len(parts) > 1 or parts[0]["speed"] != 1:
        out.append("select='" + "+".join(f"gte(t,{p['a'] - first:.4f})*lt(t,{p['b'] - first:.4f})" for p in parts) + "'")
        out.append("setpts='(" + "+".join(f"gte(T,{p['a'] - first:.4f})*lt(T,{p['b'] - first:.4f})*({p['out']:.4f}+(T-{p['a'] - first:.4f})/{p['speed']:g})" for p in parts) + ")/TB'")
    return ",".join([*out, f"fps={fps}:start_time=0", "tpad=stop_mode=clone:stop_duration=30", "setsar=1"])


def picture(project, folder, size, fps, marks, home, soft=(0, 0)):
    """The inputs and the filter instructions for the finished picture."""
    edit, sources = project["edit"], project["sources"]
    parts, total = timeline(edit["parts"])
    first, last = parts[0]["a"], parts[-1]["b"]
    inputs, steps, w, h = [], [], *size
    shapes = {k: sources[k]["w"] / sources[k]["h"] if k in sources else 0 for k in ("screen", "camera")}

    def file(name, start=None, pace=1.0):
        cut = [] if start is None else ["-ss", f"{max(0, start):.4f}", "-t", f"{(last - first) * pace + 1:.4f}"]
        inputs.append([*cut, "-i", name])
        return len(inputs) - 1

    def still(image, name):
        image.save(folder / name)
        return file(name)
    plans = {}
    for part in parts:
        name = part["layout"] or edit["layout"]
        plans.setdefault(name, layout.boxes(edit, name, w, h, shapes["screen"], shapes["camera"]))
    where = {name: spans(parts, lambda p, name=name: (p["layout"] or edit["layout"]) == name) for name in plans}
    # The same box in two layouts is only made once.
    jobs = {"screen": [], "camera": []}
    for name, plan in plans.items():
        for kind, box in plan.items():
            same = next((j for j in jobs[kind] if j["box"] == box), None)
            if same:
                same["when"] = sorted(same["when"] + where[name])
            else:
                jobs[kind].append({"box": box, "when": list(where[name])})
    drop, streams = edit["backdrop"], {}
    full = all(any(j["box"]["x"] <= 0 and j["box"]["y"] <= 0 and j["box"]["w"] >= w and j["box"]["h"] >= h and j["box"]["round"] == 0 and not (k == "camera" and edit["back"]["kind"] == "remove")
                   for k in jobs for j in jobs[k] if any(a <= x < b for a, b in j["when"])) for x in [p["out"] for p in parts])
    back = edit["back"]["kind"] if (folder / "matte.mp4").exists() else "keep"
    for kind in ("screen", "camera"):
        if not jobs[kind]:
            continue
        source = sources[kind]
        start, pace = source["at"] + first * source.get("pace", 1), source.get("pace", 1)
        number, uses = file(source["file"], start, pace), len(jobs[kind]) + (kind == "screen" and drop["kind"] == "blur" and not full)
        names = [f"[{kind}{k}]" for k in range(uses)]
        steps.append(f"[{number}:v:0]{cutting(parts, first, pace, fps)}" + (f",split={uses}" if uses > 1 else "") + "".join(names))
        streams[kind] = names
        if kind == "camera" and back != "keep":
            number = file("matte.mp4", start, pace)
            names = [f"[matte{k}]" for k in range(len(jobs[kind]))]
            steps.append(f"[{number}:v:0]{cutting(parts, first, pace, fps)}" + (f",split={len(names)}" if len(names) > 1 else "") + "".join(names))
            streams["matte"] = names
    if drop["kind"] == "blur" and "screen" in streams and not full:
        cx, cy, cw, ch = layout.cover(shapes["screen"], w / h)
        steps.append(f"{streams['screen'].pop()}crop=iw*{cw:.5f}:ih*{ch:.5f}:iw*{cx:.5f}:ih*{cy:.5f},scale={w // 16 * 2}:{h // 16 * 2}:flags=area,gblur=sigma={max(2, min(w, h) / 90):.1f},format=gbrp,colorlevels=romax=.72:gomax=.72:bomax=.72,scale={w}:{h}:flags=bicubic:out_color_matrix=bt709:out_range=tv,format=yuv420p[base]")
    else:
        number = still(backdrop("color" if drop["kind"] == "blur" or full else drop["kind"], drop["value"], size, folder), "back.png")
        steps.append(f"[{number}:v]{TO_VIDEO},format=yuv420p,setsar=1,loop=loop=-1:size=1,setpts=N/{fps}/TB,fps={fps},trim=duration={total:.4f}[base]")
    now, count = "[base]", 0

    def lay(top, x, y, when):
        nonlocal now, count
        count += 1
        steps.append(f"{now}{top}overlay={x}:{y}:eof_action=repeat{rule(when, total)}[on{count}]")
        now = f"[on{count}]"
    for kind in ("screen", "camera"):
        look = edit["looks"].get(kind, {})
        colors = not looks.plain(look)
        if jobs[kind] and colors:
            looks.write(look, folder / f"{kind}.cube")
        for k, job in enumerate(jobs[kind]):
            box, tag = job["box"], f"{kind[0]}{k}"
            cx, cy, cw, ch = box["crop"]
            flip = kind == "camera" and edit["cam"]["mirror"]
            if flip:
                cx = 1 - cx - cw
            shape = f"crop=iw*{cw:.5f}:ih*{ch:.5f}:iw*{cx:.5f}:ih*{cy:.5f}," + ("hflip," if flip else "")
            color = [f"lut3d=file={kind}.cube:interp=trilinear", TO_VIDEO] if colors else []
            closer = zoom.filter_(zoom.moves(edit["zooms"], parts), fps) if kind == "screen" else ""
            steps.append(f"{streams[kind][k]}{closer}{',' * bool(closer)}{shape}scale={box['w']}:{box['h']}:flags=bicubic:out_color_matrix=bt709:out_range=tv,setsar=1,"
                         + ",".join([*color, "format=yuv420p", *looks.extras(look, (box["w"], box["h"]))]) + f"[{tag}a]")
            ready, clear = f"[{tag}a]", None
            if kind == "camera" and back != "keep":
                edge = edit["back"]["edge"] / 100
                steps.append(f"{streams['matte'][k]}{shape}scale={box['w']}:{box['h']}:flags=bicubic,format=gray,lut=y='clip((val-{128 + 70 * edge:.0f})*{1.25 + abs(edge):.2f}+128\\,0\\,255)'[{tag}m]")
                if back == "remove":
                    clear = f"[{tag}m]"
                else:
                    if back == "blur":
                        steps.append(f"{ready}split[{tag}b][{tag}c];[{tag}c]scale={max(16, box['w'] // 12 * 2)}:{max(16, box['h'] // 12 * 2)}:flags=area,gblur=sigma={max(1.5, box['h'] / 110):.1f},scale={box['w']}:{box['h']}:flags=bicubic[{tag}d]")
                        ready = f"[{tag}b]"
                    else:
                        number = still(backdrop("image" if back == "image" else "gradient" if edit["back"]["value"] in GRADIENTS else "color", edit["back"]["value"], (box["w"], box["h"]), folder), f"behind-{k}.png")
                        steps.append(f"[{number}:v]{TO_VIDEO},format=yuv420p,setsar=1,loop=loop=-1:size=1,setpts=N/{fps}/TB,fps={fps},trim=duration={total:.4f}[{tag}d]")
                    steps.append(f"{ready}[{tag}m]alphamerge[{tag}e];[{tag}d][{tag}e]overlay=0:0:shortest=0:eof_action=repeat,format=yuv420p[{tag}f]")
                    ready = f"[{tag}f]"
            if box["round"] and not (kind == "camera" and back == "remove" and edit["cam"]["shape"] == "wide"):
                number = still(rounded((box["w"], box["h"]), box["round"]), f"mask-{tag}.png")
                if clear:
                    steps.append(f"[{number}:v]format=gray[{tag}n];{clear}[{tag}n]blend=all_mode=multiply:eof_action=repeat[{tag}o]")
                    clear = f"[{tag}o]"
                else:
                    steps.append(f"[{number}:v]format=gray[{tag}n]")
                    clear = f"[{tag}n]"
            if clear:
                steps.append(f"{ready}{clear}alphamerge[{tag}z]")
                ready = f"[{tag}z]"
            if box["round"] and not (kind == "camera" and back == "remove"):
                under, x, y = frame_under(box, size, edit["cam"]["border"] if kind == "camera" else 0)
                number = still(under, f"under-{tag}.png")
                steps.append(f"[{number}:v]{TO_VIDEO},format=yuva420p[{tag}u]")
                lay(f"[{tag}u]", x, y, job["when"])
            lay(ready, box["x"], box["y"], job["when"])
    for k, text in enumerate(edit["texts"]):
        when = [[max(p["out"], p["out"] + (text["a"] - p["a"]) / p["speed"]), min(p["end"], p["out"] + (text["b"] - p["a"]) / p["speed"])] for p in parts if text["b"] > p["a"] and text["a"] < p["b"]]
        if when:
            image, x, y = title(text, size)
            number = still(image, f"text-{k}.png")
            steps.append(f"[{number}:v]{TO_VIDEO},format=yuva420p[t{k}]")
            lay(f"[t{k}]", x, y, when)
    if marks["logo"]["file"] and edit["brand"]["logo"]:
        image, x, y = brand.logo(marks, home, size)
        number = still(image, "logo.png")
        steps.append(f"[{number}:v]{TO_VIDEO},format=yuva420p[logo]")
        lay("[logo]", x, y, [[0, total]])
    end = ""
    if edit["captions"]["on"] and edit["captions"]["lines"]:
        captions.ass(edit["captions"], parts, size, folder / "captions.ass")
        end = ",ass=captions.ass"
    end += f",fade=t=in:d=0.6,fade=t=out:st={max(0, total - .8):.3f}:d=0.8" if edit["fade"] else ""
    end += f",fade=t=in:d={soft[0]:.4f}" if soft[0] else ""
    end += f",fade=t=out:st={max(0, total - soft[1]):.4f}:d={soft[1]:.4f}" if soft[1] else ""
    steps.append(f"{now}trim=duration={total:.4f}{end}")
    return [str(x) for one in inputs for x in one], len(inputs), steps, total


# ---------------------------------------------------------------- the sound

def balance(project):
    """How loud each source should be, in decibels, before your own changes."""
    voices, out = [k for k in ("mic", "phone") if on(project, k)], {}
    for name, stem in project.get("clean", {}).items():
        aim = -16 if name in ("mic", "phone") else (-27 if voices else -16)
        out[name] = max(-20.0, min(32.0, aim - stem["loud"])) if stem["loud"] > -60 else 0.0
    return out


def on(project, name):
    return name in project["sources"] and not project["edit"]["sounds"].get(name, {}).get("off", name == "phone" and "mic" in project["sources"])


def sound(project, folder, job):
    """The finished sound as final.pcm, and how much to turn it up. None if there's no sound."""
    edit, inputs, steps, total = project["edit"], [], [], project["seconds"]
    names, parts = [k for k in ("mic", "phone", "computer") if on(project, k) and k in project.get("clean", {})], edit["parts"]
    music = project.get("music", {}).get(edit["music"]["file"]) if (folder / (edit["music"]["file"] or "-")).is_file() else None
    if not names and not music:
        return None
    levels, voices, long = balance(project), [n for n in names if n != "computer"], timeline(parts)[1]
    for k, name in enumerate(names):
        source, ask = project["sources"][name], voice.tidy(edit["sounds"].get(name, {}))
        pace = source.get("pace", 1)
        inputs += ["-ss", f"{max(0, source['at']):.4f}", "-t", f"{total * pace:.4f}", "-i", f"clean-{name}.flac"]
        turn = f"asetrate={round(48000 * pace)},aresample=48000," if abs(pace - 1) > 1e-5 else ""
        steps.append(f"[{k}:a]{turn}aformat=sample_fmts=fltp:channel_layouts=stereo,volume={levels[name] + ask['gain']:.2f}dB,alimiter=limit=.95:level=0,apad,atrim=0:{total:.4f}[{name}]")
    if names:
        duck, ready, outs = voice.tidy(edit["sounds"].get("computer", {}))["duck"] if "computer" in names else 0, {n: f"[{n}]" for n in names}, []
        if voices and (duck or music):          # a copy of the voices tells the rest when to dip
            for n in voices:
                steps.append(f"[{n}]asplit[{n}1][{n}2]")
                ready[n] = f"[{n}1]"
            steps.append("".join(f"[{n}2]" for n in voices) + f"amix={len(voices)}:normalize=0[key]")
            if duck and music:
                steps.append("[key]asplit[key1][key2]")
            if duck:
                steps.append(f"[computer]{'[key1]' if music else '[key]'}sidechaincompress=threshold=.02:ratio={1 + duck / 100 * 9:.1f}:attack=40:release=500:knee=4[low]")
                ready["computer"] = "[low]"
            if music:
                outs = ["-map", "[key2]" if duck else "[key]", *RAW, "voices-long.pcm"]
        steps.append("".join(ready.values()) + f"amix={len(names)}:normalize=0:duration=longest[a]")
        job.run([*inputs, *graph(";".join(steps), folder, "sound.txt"), "-map", "[a]", *RAW, "mix.pcm", *outs], total, cwd=folder)
        _cut(folder, "mix.pcm", "final.pcm", parts)
        if outs:
            _cut(folder, "voices-long.pcm", "voices.pcm", parts)
    if music:
        aim = -31 if voices else -24 if names else -16
        level = max(-40.0, min(20.0, aim - music["loud"])) + edit["music"]["gain"]
        song = (f"[0:a]aformat=sample_fmts=fltp:channel_layouts=stereo,volume={level:.2f}dB,alimiter=limit=.9:level=0,atrim=0:{long:.4f},afade=t=in:d=1,afade=t=out:st={max(0, long - 2.5):.3f}:d=2.5[song]")
        deep = edit["music"]["duck"]
        if voices and deep:
            song += f";[song][2:a]sidechaincompress=threshold=.015:ratio={1 + deep / 100 * 7:.1f}:attack=80:release=900:knee=5[song2]"
        last = "[song2]" if voices and deep else "[song]"
        song += f";[1:a]{last}amix=2:normalize=0:duration=first[a]" if names else f";{last}anull[a]"
        job.run(["-stream_loop", -1, "-i", edit["music"]["file"], *([*RAW, "-i", "final.pcm"] if names else []), *([*RAW, "-i", "voices.pcm"] if voices and deep else []), *graph(song, folder, "sound.txt"), "-map", "[a]", "-t", f"{long:.4f}", *RAW, "with-music.pcm"], long, cwd=folder)
        replace(folder / "with-music.pcm", folder / "final.pcm")
    level, _ = voice.loudness("final.pcm", folder, RAW)
    return max(-12.0, min(14.0, -14 - level)) if level > -60 else 0.0


def _cut(folder, name, target, parts):
    """Keeps only the wanted parts of a sound, at their speeds."""
    with open(folder / name, "rb") as whole, open(folder / target, "wb") as out:
        for k, part in enumerate(parts):
            whole.seek(round(part["a"] * 48000) * 8)
            left, want = round((part["b"] - part["a"]) * 48000), round((part["b"] - part["a"]) / part["speed"] * 48000)
            soft = np.linspace(0, 1, min(240, left // 2), dtype=np.float32)[:, None]         # 5 ms, so cuts don't click
            start = out.tell()
            if part["speed"] != 1:
                _faster(folder, name, part, out)
            else:
                begin = True
                while left > 0:
                    x = np.frombuffer(whole.read(min(left, 48000 * 20) * 8), np.float32).reshape(-1, 2).copy()
                    if not len(x):
                        break
                    if k and begin:
                        x[:len(soft)] *= soft[:len(x)]
                    begin, left = False, left - len(x)
                    if left <= 0 and k < len(parts) - 1 and len(x) >= len(soft):
                        x[-len(soft):] *= soft[::-1]
                    out.write(x.tobytes())
            missing = want * 8 - (out.tell() - start)
            if missing > 0:
                out.write(bytes(missing))
            elif missing < 0:
                out.seek(missing, 1)
                out.truncate()
    (folder / name).unlink()


def _faster(folder, name, part, out):
    speed, steps = part["speed"], []
    while speed > 2 or speed < .5:
        steps.append("atempo=2" if speed > 2 else "atempo=.5")
        speed = speed / 2 if speed > 2 else speed * 2
    process = subprocess.Popen([tool(), "-nostdin", "-loglevel", "error", "-ss", f"{part['a']:.4f}", "-t", f"{part['b'] - part['a']:.4f}", *map(str, RAW), "-i", name, "-af", ",".join([*steps, f"atempo={speed:.4f}"]), "-f", "f32le", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, cwd=folder, **quiet())
    while data := process.stdout.read(48000 * 8 * 10):
        out.write(data[:len(data) // 8 * 8])
    process.wait()


# ---------------------------------------------------------------- putting it together

QUALITY = {"high": 18, "standard": 22, "small": 27}
_encoders = {}


def encoder(quality, folder):
    """The fastest way to compress the finished video on this computer."""
    if "name" not in _encoders:
        for name in ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264") if WINDOWS else ("libx264",):
            try:
                ff("-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=0.5", "-pix_fmt", "yuv420p" if name == "libx264" else "nv12", "-c:v", name, "-f", "null", "-", timeout=15)
                _encoders["name"] = name
                log(f"Finished videos are compressed by the {screen.NICE[name]}")
                break
            except (Oops, subprocess.TimeoutExpired):
                continue
    name, q = _encoders.get("name", "libx264"), QUALITY[quality]
    kind = {"h264_qsv": ["-preset", "medium", "-global_quality", q], "h264_amf": ["-quality", "quality", "-rc", "cqp", "-qp_i", q, "-qp_p", q, "-qp_b", q + 2], "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", q + 1, "-b:v", 0],
            "h264_mf": ["-hw_encoding", 1, "-rate_control", "quality", "-quality", {18: 88, 22: 76, 27: 60}[q]], "libx264": ["-preset", "veryfast", "-crf", q]}[name]
    return "yuv420p" if name == "libx264" else "nv12", ["-c:v", name, *kind, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def bookend(which, marks, home, size, fps, folder, number):
    """An intro or outro: its inputs, its steps, the names of its picture and sound, and its length."""
    ask, w, h = marks[which], *size
    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:out_color_matrix=bt709:out_range=tv,pad={w}:{h}:-1:-1,setsar=1"
    if ask["kind"] == "video":
        from base import length
        about = length(home / ask["file"])
        long = round(about["seconds"], 3)
        steps = [f"[{number}:v:0]{fit},fps={fps}:start_time=0,tpad=stop_mode=clone:stop_duration=1,trim=duration={long},setpts=PTS-STARTPTS[{which}v]"]
        steps.append(f"[{number}:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=0:{long},asetpts=PTS-STARTPTS[{which}a]" if about["sound"] else f"anullsrc=r=48000:cl=stereo,atrim=0:{long}[{which}a]")
        return ["-i", str(home / ask["file"])], steps, long, 1
    long = ask["seconds"]
    back, top = brand.card(ask, marks, home, size)
    back.save(folder / f"{which}-back.png")
    top.save(folder / f"{which}-top.png")
    still = f"loop=loop=-1:size=1,setpts=N/{fps}/TB,fps={fps},trim=duration={long}"
    steps = [f"[{number}:v]{TO_VIDEO},format=yuv420p,setsar=1,{still}[{which}b]", f"[{number + 1}:v]{TO_VIDEO},format=yuva420p,setsar=1,{still},fade=t=in:st=0.15:d=0.5:alpha=1[{which}t]",
             # The words slide up a little as they appear.
             f"[{which}b][{which}t]overlay=0:'{h * .05:.0f}*pow(1-clip((t-.15)/.8\\,0\\,1)\\,3)',fade=t=in:d=0.35,fade=t=out:st={long - .45:.3f}:d=0.45,setpts=PTS-STARTPTS[{which}v]", f"anullsrc=r=48000:cl=stereo,atrim=0:{long}[{which}a]"]
    return ["-i", f"{which}-back.png", "-i", f"{which}-top.png"], steps, long, 2


def sweep(folder):
    """Clears away what was only needed while finishing a video."""
    for old in (*folder.glob("*.png"), *folder.glob("*.cube"), *folder.glob("*.pcm"), *folder.glob("graph.txt"), *folder.glob("sound.txt"), folder / "captions.ass"):
        old.unlink(missing_ok=True)


def finish(project, folder, target, tall, fps, quality, kind, job, marks, home):
    """Writes the finished file. kind is mp4, or mp3 or wav for only the sound."""
    whole = job.tell
    spare = folder / f"finished.{kind}"
    try:
        job.tell = lambda part: whole(part * .12)
        turn = sound(project, folder, job)
        louder = ["-af", f"volume={turn:.2f}dB,alimiter=limit=.89:level=0:attack=3:release=80"] if turn is not None else []
        job.tell = lambda part: whole(.12 + part * .87)
        if kind != "mp4":
            if turn is None:
                raise Oops("This recording has no sound that's turned on.")
            job.run([*RAW, "-i", "final.pcm", *louder, *(["-c:a", "libmp3lame", "-q:a", 1] if kind == "mp3" else ["-c:a", "pcm_s24le"]), spare.name], timeline(project["edit"]["parts"])[1], cwd=folder)
        else:
            shape = project["sources"]["screen"]["w"] / project["sources"]["screen"]["h"] if "screen" in project["sources"] else 0
            size = layout.size(project["edit"], shape, tall)
            inputs, number, steps, total = picture(project, folder, size, fps, marks, home)
            pixels, squeeze = encoder(quality, folder)
            heard = turn is not None
            ends = [k for k in ("intro", "outro") if marks[k]["kind"] != "none" and project["edit"]["brand"][k]]
            if heard:
                inputs += [*RAW, "-i", "final.pcm"]
                steps.append(f"[{number}:a]{louder[1]},aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[ma]")
                number += 1
            if not ends:
                steps[-1 - heard] += f",format={pixels}[v]"
                sound_name = "[ma]"
            else:
                steps[-1 - heard] += ",format=yuv420p,setsar=1[mv]"
                if not heard:
                    steps.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{total:.4f}[ma]")
                    heard = True
                order = ["m"]
                for which in ends:
                    more, extra, long, used = bookend(which, marks, home, size, fps, folder, number)
                    inputs, number, total = inputs + more, number + used, total + long
                    steps += extra
                    order = [which, *order] if which == "intro" else [*order, which]
                steps.append("".join(f"[{o}v][{o}a]" for o in order) + f"concat=n={len(order)}:v=1:a=1[jv][ja];[jv]format={pixels}[v]")
                sound_name = "[ja]"
            job.run([*inputs, *graph(";".join(steps), folder), "-map", "[v]", *(["-map", sound_name, "-c:a", "aac", "-b:a", "256k"] if heard else []), *squeeze, "-g", fps * 2, "-r", fps,
                     "-t", f"{total:.4f}", "-movflags", "+faststart", spare.name], total, cwd=folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        import shutil
        half = target.with_name(target.name + ".part")
        shutil.copyfile(spare, half)
        replace(half, target)
        whole(1.0)
    finally:
        job.tell = whole
        sweep(folder)
        spare.unlink(missing_ok=True)


__all__ = ["finish", "Job"]
