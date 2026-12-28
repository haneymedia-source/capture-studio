"""Your logo, intro and outro. They're set up once and used in every video."""
import time

from base import Oops, ff, length, replace

CARD = {"kind": "none", "title": "", "sub": "", "seconds": 3.5, "colors": "dusk", "file": ""}
BRAND = {"logo": {"file": "", "place": "top-right", "size": 12, "opacity": 90}, "intro": dict(CARD), "outro": dict(CARD)}


def tidy(ask, folder):
    ask, out = ask if isinstance(ask, dict) else {}, {}

    def number(value, low, high, usual):
        return min(high, max(low, float(value))) if isinstance(value, (int, float)) and value == value else usual

    def file(name, start):
        name = str(name)
        return name if name.startswith(start + "-") and "/" not in name and "\\" not in name and (folder / name).is_file() else ""
    logo = {**BRAND["logo"], **(ask.get("logo") if isinstance(ask.get("logo"), dict) else {})}
    out["logo"] = {"file": file(logo["file"], "logo"), "place": logo["place"] if logo["place"] in ("top-left", "top-right", "bottom-left", "bottom-right") else "top-right",
                   "size": number(logo["size"], 3, 40, 12), "opacity": number(logo["opacity"], 10, 100, 90)}
    for end in ("intro", "outro"):
        card = {**CARD, **(ask.get(end) if isinstance(ask.get(end), dict) else {})}
        out[end] = {"kind": card["kind"] if card["kind"] in ("none", "card", "video") else "none", "title": str(card["title"])[:80], "sub": str(card["sub"])[:120], "seconds": number(card["seconds"], 1.5, 12, 3.5),
                    "colors": str(card["colors"])[:20], "file": file(card["file"], end)}
        if out[end]["kind"] == "video" and not out[end]["file"]:
            out[end]["kind"] = "none"
    return out


def add(kind, body, folder):
    """Keeps an uploaded logo, intro or outro. Returns its name."""
    if kind not in BRAND:
        raise Oops("That can't be added.")
    folder.mkdir(parents=True, exist_ok=True)
    raw, name = folder / f"new-{kind}", f"{kind}-{time.time_ns() // 1000000}" + (".png" if kind == "logo" else ".mp4")
    try:
        if kind == "logo":
            import io
            from PIL import Image
            try:
                picture = Image.open(io.BytesIO(body)).convert("RGBA")
            except Exception as err:
                raise Oops("That picture couldn't be opened. Use a PNG or JPG.") from err
            picture.thumbnail((1200, 1200))
            picture.save(folder / name)
        else:
            raw.write_bytes(body)
            about = length(raw)
            if not about["w"] or about["seconds"] > 120:
                raise Oops("Use a video of up to 2 minutes." if about["w"] else "That video couldn't be opened.")
            spare = folder / f"{name}.part"
            ff("-loglevel", "error", "-i", raw, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p,setsar=1",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", 18, "-c:a", "aac", "-ar", 48000, "-ac", 2, "-movflags", "+faststart", "-f", "mp4", spare)
            replace(spare, folder / name)
    finally:
        raw.unlink(missing_ok=True)
    return name


def clear(brand, folder):
    """Deletes uploads that aren't used any more."""
    used = {brand["logo"]["file"], brand["intro"]["file"], brand["outro"]["file"]}
    for old in folder.glob("*-*.*"):
        if old.name not in used and time.time() - old.stat().st_mtime > 3600:
            old.unlink(missing_ok=True)


def logo(brand, folder, size):
    """The logo at its finished size and see-through amount, and where it goes."""
    from PIL import Image
    ask = brand["logo"]
    picture, short = Image.open(folder / ask["file"]).convert("RGBA"), min(size)
    scale = ask["size"] / 100 * short / max(1, (picture.width * picture.height) ** .5)     # the same visual size whatever its shape
    picture = picture.resize((max(2, round(picture.width * scale) // 2 * 2), max(2, round(picture.height * scale) // 2 * 2)), Image.LANCZOS)
    picture.putalpha(picture.getchannel("A").point(lambda v: int(v * ask["opacity"] / 100)))
    edge = round(short * .04) // 2 * 2
    x = edge if "left" in ask["place"] else size[0] - picture.width - edge
    y = edge if "top" in ask["place"] else size[1] - picture.height - edge
    return picture, max(0, x), max(0, y)


def card(ask, brand, folder, size):
    """A title card: its background, and its words and logo on a clear picture."""
    from PIL import Image, ImageDraw
    import render
    back = render.backdrop("gradient" if ask["colors"] in render.GRADIENTS else "color", ask["colors"], size, folder)
    top = Image.new("RGBA", size, (0, 0, 0, 0))
    draw, short, pieces = ImageDraw.Draw(top), min(size), []
    if brand["logo"]["file"]:
        mark, _, _ = logo({"logo": {**brand["logo"], "size": 22, "opacity": 100}}, folder, size)
        pieces.append((mark.height + short * .05, lambda y: top.alpha_composite(mark, (max(0, (size[0] - mark.width) // 2), round(y)))))
    light = sum(back.resize((1, 1)).getpixel((0, 0))) < 420
    for words, tall, color in ((ask["title"], .11, (255, 255, 255, 255) if light else (20, 22, 26, 255)), (ask["sub"], .05, (255, 255, 255, 200) if light else (20, 22, 26, 200))):
        if words.strip():
            font = render.font(max(12, round(short * tall)))
            while draw.textlength(words, font) > size[0] * .86 and font.size > 14:
                font = render.font(font.size - 2)
            pieces.append((font.size * 1.35, lambda y, words=words, font=font, color=color: draw.text(((size[0] - draw.textlength(words, font)) / 2, y), words, color, font)))
    y = (size[1] - sum(p[0] for p in pieces)) / 2
    for tall, paint in pieces:
        paint(y)
        y += tall
    return back, top


__all__ = ["tidy", "add", "logo", "card", "clear"]
