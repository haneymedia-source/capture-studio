"""Where the screen and the camera go in the finished picture."""
SHAPES = {"wide": (16, 9), "square": (1, 1), "tall": (9, 16), "portrait": (4, 5)}
LAYOUTS = ("corner", "screen", "camera", "side")
CAMS = {"circle": 1.0, "square": 1.0, "tall": .75, "wide": None}
EDIT = {"shape": "wide", "layout": "corner", "fit": "fit", "focus": [.5, .5], "pad": 0, "round": 0, "backdrop": {"kind": "blur", "value": ""},
        "cam": {"x": .86, "y": .8, "size": .34, "shape": "circle", "mirror": True, "zoom": 1.0, "cx": .5, "cy": .5, "border": 0},
        "back": {"kind": "keep", "value": "#1f3b57", "edge": 0}, "fade": False, "texts": [],
        "zooms": [], "music": {"file": "", "gain": 0, "duck": 60}, "captions": {"on": False, "lines": [], "style": "box", "size": 5, "place": "bottom", "caps": False}, "brand": {"logo": True, "intro": True, "outro": True}}


def shape_of(edit, screen):
    """Width over height of the finished picture."""
    if edit["shape"] == "screen" and screen:
        return screen
    a, b = SHAPES.get(edit["shape"], (16, 9))
    return a / b


def size(edit, screen, tall):
    """The finished size in pixels. tall is the shorter side, such as 1080."""
    ratio = shape_of(edit, screen)
    w, h = (tall * ratio, tall) if ratio >= 1 else (tall, tall / ratio)
    return round(w / 2) * 2, round(h / 2) * 2


def cover(source, box, x=.5, y=.5, zoom=1.0):
    """The part of a picture that fills a box of another shape: left, top, width, height, from 0 to 1."""
    w, h = (box / source, 1.0) if box < source else (1.0, source / box)
    w, h = w / zoom, h / zoom
    return [min(1 - w, max(0, x - w / 2)), min(1 - h, max(0, y - h / 2)), w, h]


def boxes(edit, layout, w, h, screen, camera):
    """The boxes for one layout: {"screen": ..., "camera": ...}, each with x, y, w, h, crop and round, in pixels."""
    if not camera:
        layout = "screen"
    elif not screen:
        layout = "camera"
    out, cam, short = {}, edit["cam"], min(w, h)

    def put(name, source, x, y, bw, bh, fill, round_, focus=(.5, .5), zoom=1.0):
        crop = [0, 0, 1, 1]
        if fill:
            crop = cover(source, bw / bh, *focus, zoom)
        elif source > bw / bh:
            tall = bw / source
            y, bh = y + (bh - tall) / 2, tall
        else:
            wide = bh * source
            x, bw = x + (bw - wide) / 2, wide
        x, y, bw, bh = (round(v / 2) * 2 for v in (x, y, bw, bh))
        out[name] = {"x": x, "y": y, "w": max(2, bw), "h": max(2, bh), "crop": [round(v, 5) for v in crop], "round": round(round_)}
    face = ((cam["cx"], cam["cy"]), cam["zoom"])
    pad = edit["pad"] / 100 * short
    area = [pad, pad, w - 2 * pad, h - 2 * pad]
    if layout == "side" and w / h > 1.2:
        gap = max(pad, 0)
        wide = area[2] * .66 - gap / 2
        put("screen", screen, area[0], area[1], wide, area[3], edit["fit"] == "fill", edit["round"] / 100 * short * .08, edit["focus"])
        put("camera", camera, area[0] + wide + gap, area[1], area[2] - wide - gap, area[3], True, edit["round"] / 100 * short * .08, *face)
        return out
    if layout == "side":
        tall = min(area[3] * .6, area[2] / screen) if edit["fit"] == "fit" else area[3] * .5
        put("screen", screen, area[0], area[1], area[2], tall, edit["fit"] == "fill", edit["round"] / 100 * short * .08, edit["focus"])
        put("camera", camera, area[0], area[1] + tall + pad, area[2], area[3] - tall - pad, True, edit["round"] / 100 * short * .08, *face)
        return out
    if layout == "camera":
        put("camera", camera, *area, True, edit["round"] / 100 * short * .08, *face)
        return out
    put("screen", screen, *area, edit["fit"] == "fill", edit["round"] / 100 * short * .08, edit["focus"])
    if layout == "corner":
        ratio = CAMS.get(cam["shape"]) or camera
        bh = cam["size"] * short * (1 if ratio >= 1 else 1.25)
        bw = bh * ratio
        if bw > w:
            bw, bh = w, w / ratio
        x, y = min(w - bw, max(0, cam["x"] * w - bw / 2)), min(h - bh, max(0, cam["y"] * h - bh / 2))
        put("camera", camera, x, y, bw, bh, True, bh / 2 if cam["shape"] == "circle" else bh * .09, *face)
    return out


def tidy(edit, seconds):
    """An edit from the page, with everything unknown or out of range put right."""
    def number(value, low, high, usual):
        return min(high, max(low, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else usual

    def pick(value, options, usual):
        return value if value in options else usual
    ask = edit if isinstance(edit, dict) else {}
    cam, back, drop = ({**EDIT[k], **(ask.get(k) if isinstance(ask.get(k), dict) else {})} for k in ("cam", "back", "backdrop"))
    focus = ask.get("focus") if isinstance(ask.get("focus"), list) and len(ask["focus"]) == 2 else [.5, .5]
    out = {"shape": pick(ask.get("shape"), (*SHAPES, "screen"), "wide"), "layout": pick(ask.get("layout"), LAYOUTS, "corner"), "fit": pick(ask.get("fit"), ("fit", "fill"), "fit"),
           "focus": [number(v, 0, 1, .5) for v in focus], "pad": number(ask.get("pad"), 0, 15, 0), "round": number(ask.get("round"), 0, 100, 0),
           "backdrop": {"kind": pick(drop["kind"], ("blur", "color", "gradient", "image"), "blur"), "value": str(drop["value"])[:80]},
           "cam": {"x": number(cam["x"], 0, 1, .86), "y": number(cam["y"], 0, 1, .8), "size": number(cam["size"], .1, 1, .34), "shape": pick(cam["shape"], CAMS, "circle"), "mirror": bool(cam["mirror"]),
                   "zoom": number(cam["zoom"], 1, 4, 1), "cx": number(cam["cx"], 0, 1, .5), "cy": number(cam["cy"], 0, 1, .5), "border": number(cam["border"], 0, 100, 0)},
           "back": {"kind": pick(back["kind"], ("keep", "blur", "color", "image", "remove"), "keep"), "value": str(back["value"])[:80], "edge": number(back["edge"], -100, 100, 0)},
           "fade": bool(ask.get("fade")), "texts": [], "zooms": [], "parts": [], "looks": {}, "sounds": {}, "marks": [number(m, 0, seconds, 0) for m in ask.get("marks", []) if isinstance(m, (int, float))][:200]}
    for text in (ask.get("texts") if isinstance(ask.get("texts"), list) else [])[:40]:
        if isinstance(text, dict) and str(text.get("text", "")).strip():
            a = number(text.get("a"), 0, seconds, 0)
            out["texts"].append({"text": str(text["text"])[:200], "a": a, "b": max(a + .2, number(text.get("b"), 0, seconds, a + 4)), "place": pick(text.get("place"), ("top", "middle", "bottom", "corner"), "bottom"),
                                 "size": number(text.get("size"), 2, 14, 5), "style": pick(text.get("style"), ("box", "shadow", "bar"), "box")})
    end = 0.0
    for part in sorted((p for p in ask.get("parts") or [] if isinstance(p, dict)), key=lambda p: number(p.get("a"), 0, seconds, 0))[:2000]:
        a, b = max(end, number(part.get("a"), 0, seconds, 0)), number(part.get("b"), 0, seconds, 0)
        if b - a > .04:
            out["parts"].append({"a": round(a, 3), "b": round(b, 3), "speed": number(part.get("speed", 1), .25, 8, 1), "layout": pick(part.get("layout"), LAYOUTS, None)})
            end = b
    if not out["parts"]:
        out["parts"] = [{"a": 0.0, "b": round(seconds, 3), "speed": 1.0, "layout": None}]
    for zoom in (ask.get("zooms") if isinstance(ask.get("zooms"), list) else [])[:500]:
        if isinstance(zoom, dict):
            a, b = number(zoom.get("a"), 0, seconds, 0), number(zoom.get("b"), 0, seconds, 0)
            out["zooms"].append({"a": round(a, 3), "b": round(b, 3), "x": number(zoom.get("x"), 0, 1, .5), "y": number(zoom.get("y"), 0, 1, .5), "s": number(zoom.get("s"), 1.1, 4, 1.8)})
    out["zooms"] = sorted((z for z in out["zooms"] if z["b"] - z["a"] > .4), key=lambda z: z["a"])
    for before, after in zip(out["zooms"], out["zooms"][1:]):
        before["b"] = min(before["b"], after["a"])
    out["zooms"] = [z for z in out["zooms"] if z["b"] - z["a"] > .4]
    music, brand, said = ({**EDIT[k], **(ask.get(k) if isinstance(ask.get(k), dict) else {})} for k in ("music", "brand", "captions"))
    out["music"] = {"file": str(music["file"])[:40], "gain": number(music["gain"], -30, 20, 0), "duck": number(music["duck"], 0, 100, 60)}
    out["brand"] = {k: bool(brand[k]) for k in ("logo", "intro", "outro")}
    out["captions"] = {"on": bool(said["on"]), "style": pick(said["style"], ("box", "outline", "pop"), "box"), "size": number(said["size"], 2, 14, 5), "place": pick(said["place"], ("top", "middle", "bottom"), "bottom"), "caps": bool(said["caps"]), "lines": []}
    for line in (said["lines"] if isinstance(said["lines"], list) else [])[:8000]:
        words = [[str(w[0])[:60], number(w[1], 0, seconds, 0), number(w[2], 0, seconds, 0)] for w in line.get("words", []) if isinstance(w, list) and len(w) == 3 and str(w[0]).strip()] if isinstance(line, dict) else []
        if words:
            out["captions"]["lines"].append({"words": words})
    for group in ("looks", "sounds"):
        given = ask.get(group) if isinstance(ask.get(group), dict) else {}
        out[group] = {str(k)[:12]: v for k, v in given.items() if isinstance(v, dict)}
    return out
