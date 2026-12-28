"""Color. Every look becomes one table of colors, used by both the editor and the finished
video, so what you see is what gets saved."""
import numpy as np

SIZE = 33
SLIDERS = {     # name: (lowest, highest)
    "exposure": (-100, 100), "contrast": (-100, 100), "highlights": (-100, 100), "shadows": (-100, 100), "warmth": (-100, 100), "tint": (-100, 100),
    "saturation": (-100, 100), "vibrance": (-100, 100), "fade": (0, 100), "split": (0, 100), "mono": (0, 100),
    "sharpen": (0, 100), "smooth": (0, 100), "vignette": (0, 100)}
PRESETS = [     # id, name, who it's for, settings. split tones: shadows one color, highlights another
    ("none", "Original", "any", {}),
    ("clean", "Studio Clean", "camera", dict(exposure=8, contrast=12, highlights=-18, shadows=14, vibrance=16, sharpen=22, smooth=15)),
    ("skin", "Natural Skin", "camera", dict(exposure=6, contrast=6, highlights=-22, shadows=16, warmth=7, tint=3, vibrance=10, saturation=-4, smooth=25, sharpen=12)),
    ("cinema", "Teal and Orange", "camera", dict(contrast=20, highlights=-15, shadows=-6, saturation=4, vibrance=14, split=62, vignette=28, sharpen=12, tones="teal")),
    ("film", "Warm Film", "camera", dict(contrast=8, highlights=-24, warmth=14, fade=26, saturation=-10, split=30, vignette=18, tones="gold")),
    ("moody", "Dark and Moody", "camera", dict(exposure=-14, contrast=26, highlights=-20, shadows=-14, saturation=-22, split=36, vignette=46, tones="slate")),
    ("airy", "Bright and Airy", "camera", dict(exposure=20, contrast=-10, highlights=-10, shadows=32, warmth=5, vibrance=12, fade=10, smooth=15)),
    ("night", "Neon Night", "camera", dict(contrast=18, shadows=-8, warmth=-14, tint=12, vibrance=30, split=58, vignette=30, tones="neon")),
    ("vintage", "Vintage", "camera", dict(contrast=-6, warmth=20, fade=44, saturation=-26, split=48, vignette=34, tones="faded")),
    ("mono", "Black and White", "any", dict(contrast=26, highlights=-8, shadows=-6, mono=100, vignette=16, sharpen=14)),
    ("crisp", "Crisp Screen", "screen", dict(contrast=8, sharpen=30, vibrance=6)),
    ("vivid", "Vivid Game", "screen", dict(contrast=16, shadows=10, vibrance=36, saturation=8, sharpen=24)),
    ("soft", "Easy on the Eyes", "screen", dict(exposure=-8, contrast=-8, highlights=-26, warmth=12)),
    ("lift", "Brighten Dark Screen", "screen", dict(exposure=14, shadows=40, highlights=-8, contrast=4)),
    ("desk", "Muted Backdrop", "screen", dict(exposure=-10, contrast=-6, saturation=-35, fade=12))]
TONES = {"teal": ((-.10, .02, .10), (.10, .03, -.09)), "gold": ((.02, .00, -.03), (.09, .05, -.06)), "slate": ((-.04, .01, .06), (.02, .01, -.02)),
         "neon": ((.03, -.04, .14), (.10, -.03, .06)), "faded": ((.03, .01, .05), (.08, .05, -.05))}


def tidy(ask):
    """Only known settings, inside their limits."""
    out = {}
    for name, (low, high) in SLIDERS.items():
        value = ask.get(name, 0)
        out[name] = min(high, max(low, float(value))) if isinstance(value, (int, float)) and np.isfinite(value) else 0.0
    out["tones"] = ask.get("tones") if ask.get("tones") in TONES else "teal"
    out["strength"] = min(100.0, max(0.0, float(ask.get("strength", 100))))
    return out


def table(ask):
    """The look as a cube of colors: blue x green x red x 3, from 0 to 1."""
    s = {k: v / 100 if k != "tones" else v for k, v in tidy(ask).items()}
    line = np.linspace(0, 1, SIZE)
    b, g, r = np.meshgrid(line, line, line, indexing="ij")
    start = x = np.stack([r, g, b], axis=-1)
    x = x ** 2.2 * 2 ** (s["exposure"] * 1.5)                           # brightness and white balance act on light itself
    x = x * np.array([1 + .32 * s["warmth"] + .1 * s["tint"], 1 - .16 * s["tint"], 1 - .32 * s["warmth"] + .1 * s["tint"]])
    top = max(1.0, float(x.max()))                                      # bright parts roll off instead of clipping
    part = np.clip((x - .8) / (top - .8), 0, 1)
    bend = (top - .8) / .2 - 1
    x = np.where(x > .8, .8 + .2 * part * (1 + bend) / (1 + bend * part), x)
    x = np.clip(x, 0, None) ** (1 / 2.2)
    light = (x * (.2126, .7152, .0722)).sum(-1, keepdims=True)
    low, high = np.clip(1 - light / .55, 0, 1) ** 1.5, np.clip((light - .45) / .55, 0, 1) ** 1.5
    x = x + s["shadows"] * .22 * low * np.sqrt(np.clip(light, 0, 1)) * 1.6 + s["highlights"] * .2 * high
    c = s["contrast"]
    if c > 0:
        t = np.clip(x, 0, 1)
        x = x + c * .9 * (t * t * (3 - 2 * t) - t)
    else:
        x = .46 + (x - .46) * (1 + c * .55)
    grey = (x * (.2126, .7152, .0722)).sum(-1, keepdims=True)
    colorful = x.max(-1, keepdims=True) - x.min(-1, keepdims=True)
    x = grey + (x - grey) * np.clip((1 + s["saturation"]) * (1 + s["vibrance"] * np.clip(1 - colorful, 0, 1) ** 1.5), 0, 4)
    if s["split"]:
        dark, bright = (np.array(t) for t in TONES[s["tones"]])
        part = np.clip(grey, 0, 1)
        x = x + s["split"] * (dark * (1 - part) ** 1.5 * np.sqrt(part) * 1.6 + bright * part * (1 - part * .55))
    if s["mono"]:
        x = x + s["mono"] * ((x * (.30, .58, .12)).sum(-1, keepdims=True) - x)
    x = x + s["fade"] * (.11 - x * .16)
    return np.clip(start + (np.clip(x, 0, 1) - start) * s["strength"], 0, 1)


def write(ask, path):
    rows = table(ask).reshape(-1, 3)
    path.write_text(f"LUT_3D_SIZE {SIZE}\n" + "\n".join("%.5f %.5f %.5f" % tuple(row) for row in rows) + "\n")


def plain(ask):
    """True if this look changes no colors."""
    s = tidy(ask)
    return not s["strength"] or not any(s[k] for k in ("exposure", "contrast", "highlights", "shadows", "warmth", "tint", "saturation", "vibrance", "fade", "split", "mono"))


def extras(ask, size):
    """The parts of a look that aren't about single colors, as video filters."""
    s, out = tidy(ask), []
    part = s["strength"] / 100
    if s["smooth"] * part >= 1:
        k = s["smooth"] * part / 100
        out.append(f"hqdn3d={2 + 5 * k:.1f}:{1.5 + 3 * k:.1f}:{3 + 6 * k:.1f}:{3 + 5 * k:.1f}")
    if s["sharpen"] * part >= 1:
        side = 5 if size[1] > 500 else 3
        out.append(f"unsharp={side}:{side}:{s['sharpen'] * part / 100 * 1.4:.2f}:3:3:0")
    if s["vignette"] * part >= 1:
        out.append(f"vignette=a={s['vignette'] * part / 100 * .95:.3f}")
    return out


def auto(pictures):
    """Settings that fix the brightness and color of these pictures (rows x 3, 0 to 1)."""
    x = pictures.reshape(-1, 3)
    grey = x @ (.2126, .7152, .0722)
    low, middle, high = np.percentile(grey, (2, 50, 98))
    calm = x[(grey > .12) & (grey < .92) & (np.ptp(x, axis=1) < .28)]      # the least colorful parts show the light's own tint
    out = {}
    if len(calm) > 200:
        light = (calm ** 2.2).mean(axis=0)
        warm = np.log2(light[0] / light[2])
        green = np.log2(light[1] / np.sqrt(light[0] * light[2]))
        out["warmth"] = float(np.clip(-warm * 50, -30, 30))
        out["tint"] = float(np.clip(green * 70, -25, 25))
    out["exposure"] = float(np.clip(np.log2((.44 / max(.05, middle)) ** 2.2) * 42, -40, 55))
    out["contrast"] = float(np.clip((.8 - (high - low)) * 60, -8, 35))
    out["highlights"] = -20.0 if high > .93 else -6.0
    out["shadows"] = 15.0 if low < .05 else 5.0
    out["vibrance"] = 10.0
    return {k: round(v) for k, v in out.items()}
