"""Smooth zooms on the screen. page.js has the same rules for the preview."""
EASE = .6


def place(parts, t):
    """Where a moment of the recording falls in the finished video."""
    for part in parts:
        if t < part["a"]:
            return part["out"]
        if t < part["b"]:
            return part["out"] + (t - part["a"]) / part["speed"]
    return parts[-1]["end"]


def moves(zooms, parts):
    """The camera moves: [start, how long, change in zoom, in x, in y], which add up. Also where it starts."""
    spots = [(place(parts, z["a"]), place(parts, z["b"]), z) for z in zooms]
    spots = [s for s in spots if s[1] - s[0] > .4]
    if not spots:
        return [], (.5, .5)
    out, first, now = [], (spots[0][2]["x"], spots[0][2]["y"]), None
    x, y = first
    for k, (a, b, z) in enumerate(spots):
        ease = min(EASE, (b - a) / 2.2)
        if now is None:                     # from the whole picture: aim first, then move in
            out += [[a, 0, 0, z["x"] - x, z["y"] - y], [a, ease, z["s"] - 1, 0, 0]]
        else:                               # from one close-up straight to the next
            out.append([a, ease, z["s"] - now, z["x"] - x, z["y"] - y])
        x, y, now = z["x"], z["y"], z["s"]
        if k + 1 == len(spots) or spots[k + 1][0] - b > .9:
            out.append([b - ease, ease, 1 - now, 0, 0])
            now = None
    return [[round(v, 4) for v in m] for m in out], first


def at(plan, t):
    """Zoom and center at one moment."""
    (z, x, y), steps = (1.0, *plan[1]), plan[0]
    for a, long, dz, dx, dy in steps:
        part = min(1, max(0, (t - a) / long)) if long else float(t >= a)
        part = part * part * (3 - 2 * part)
        z, x, y = z + dz * part, x + dx * part, y + dy * part
    half = .5 / z
    return z, min(1 - half, max(half, x)), min(1 - half, max(half, y))


def filter_(plan, fps):
    """The same thing as instructions for ffmpeg."""
    steps, first = plan
    if not steps:
        return ""

    def total(column, start):
        out = [f"{start:.4f}"]
        for move in steps:
            if move[column]:
                part = f"clip((on/{fps}-{move[0]:.3f})/{move[1]:.3f},0,1)" if move[1] else f"gte(on/{fps},{move[0]:.3f})"
                out.append(f"({move[column]:.4f})*" + (f"(st(5,{part})*0+ld(5)*ld(5)*(3-2*ld(5)))" if move[1] else part))
        return "+".join(out)
    z, x, y = total(2, 1), total(3, first[0]), total(4, first[1])
    start = f"st(0,.5/({z}))*0+"
    left, top = f"W*({start}clip({x},ld(0),1-ld(0))-ld(0))", f"H*({start}clip({y},ld(0),1-ld(0))-ld(0))"
    right, low = f"W*({start}clip({x},ld(0),1-ld(0))+ld(0))", f"H*({start}clip({y},ld(0),1-ld(0))+ld(0))"
    corners = [left, top, right, top, left, low, right, low]
    text = ":".join(f"{name}='{value}'" for name, value in zip(("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"), corners))
    # Outside the zooms the picture passes straight through.
    spans, now = [], None
    level = 1.0
    for a, long, dz, _, _ in steps:
        level += dz
        now = a if now is None else now
        if level < 1.001 and dz:
            spans.append((now, a + long))
            now = None
    when = "+".join(f"between(t,{a:.3f},{b + .02:.3f})" for a, b in spans)
    return f"perspective={text}:interpolation=linear:sense=source:eval=frame:enable='{when}'"


def from_clicks(clicks, seconds):
    """Zooms that follow the mouse clicks."""
    groups = []
    for t, x, y in clicks:
        if not (0 <= x <= 1 and 0 <= y <= 1):
            continue
        near = groups[-1] if groups else None
        if near and t - near[-1][0] < 3 and abs(x - near[0][1]) < .22 and abs(y - near[0][2]) < .22:
            near.append((t, x, y))
        else:
            groups.append([(t, x, y)])
    out = []
    for g in groups:
        a, b = max(0, g[0][0] - .7), min(seconds, g[-1][0] + 2)
        if out and a < out[-1]["b"]:        # the next click is somewhere else: leave a little earlier
            out[-1]["b"] = round(max(out[-1]["a"] + .8, a), 3)
            a = max(a, out[-1]["b"])
        if b - a > .7:
            out.append({"a": round(a, 3), "b": round(b, 3), "x": round(sum(p[1] for p in g) / len(g), 4), "y": round(sum(p[2] for p in g) / len(g), 4), "s": 1.8})
    return out
