"""Sound cleanup. Each source has its own settings, and the work is done by ffmpeg, so even
an hour of recording needs very little memory."""
import re

import numpy as np

from base import MODELS, ff

SLIDERS = {"noise": (0, 100), "gate": (0, 100), "rumble": (0, 200), "warmth": (-12, 12), "mud": (-12, 6), "presence": (-12, 12), "air": (-12, 12), "deess": (0, 100), "compress": (0, 100), "even": (0, 100), "duck": (0, 100), "gain": (-30, 20)}
PRESETS = [     # id, name, who it's for, settings
    ("none", "Original", "any", {}),
    ("studio", "Studio Voice", "voice", dict(noise=55, rumble=80, warmth=2, mud=-3, presence=3, air=3, deess=30, compress=45)),
    ("podcast", "Podcast", "voice", dict(noise=60, gate=25, rumble=80, warmth=3, mud=-3, presence=2, air=1, deess=35, compress=65)),
    ("radio", "Radio Host", "voice", dict(noise=60, gate=30, rumble=70, warmth=5.5, mud=-4, presence=4, air=2, deess=45, compress=85)),
    ("bright", "Clear Tutorial", "voice", dict(noise=70, gate=20, rumble=100, warmth=-1, mud=-4, presence=4.5, air=4, deess=40, compress=55)),
    ("noisy", "Noisy Room Rescue", "voice", dict(noise=100, gate=45, rumble=120, mud=-3, presence=3, air=1, deess=25, compress=45)),
    ("phone", "Phone Mic Rescue", "voice", dict(noise=80, gate=15, rumble=110, warmth=4, mud=-2, presence=-1.5, air=3, deess=30, compress=50)),
    ("gentle", "Just Tidy Up", "voice", dict(noise=35, rumble=70, compress=25)),
    ("sing", "Singing", "voice", dict(noise=15, rumble=80, mud=-2, presence=2.5, air=4, deess=30, compress=40)),
    ("under", "Under My Voice", "computer", dict(duck=70, gain=-4)),
    ("level", "Even Volume", "computer", dict(even=60, compress=25)),
    ("game", "Game Punch", "computer", dict(warmth=3, presence=1.5, air=1.5, compress=40, duck=45)),
    ("call", "Clean Up a Call", "computer", dict(noise=75, rumble=100, mud=-2, presence=3, deess=20, compress=55, even=50)),
    ("late", "Late Night", "computer", dict(warmth=-3, presence=-2, air=-3, compress=80, even=40, gain=-4))]


def tidy(ask):
    out = {}
    for name, (low, high) in SLIDERS.items():
        value = ask.get(name, 0)
        out[name] = min(high, max(low, float(value))) if isinstance(value, (int, float)) and np.isfinite(value) else 0.0
    return out


def chain(ask):
    """The cleanup as sound filters. Volume and ducking happen later, in the mix."""
    s, out = tidy(ask), []
    if s["rumble"]:
        out.append(f"highpass=f={max(20, s['rumble']):.0f}")
    if s["noise"]:
        # The first removes sounds that aren't a voice, the second removes steady hiss.
        out.append(f"arnndn=m=voice.rnnn:mix={min(1, s['noise'] / 85):.2f}")
        if s["noise"] > 25:
            out.append(f"afftdn=nr={(s['noise'] - 25) * .2 + 3:.1f}:nf=-50:tn=1")
    if s["gate"]:
        k = s["gate"] / 100
        out.append(f"agate=threshold={10 ** ((-58 + 24 * k) / 20):.5f}:range={10 ** (-(6 + 24 * k) / 20):.4f}:ratio=2.5:attack=8:release=220:knee=4")
    for name, text in (("mud", "equalizer=f=320:t=q:w=1:g={}"), ("warmth", "bass=f=160:g={}:w=.7"), ("presence", "equalizer=f=3600:t=q:w=.8:g={}"), ("air", "treble=f=9500:g={}:w=.7")):
        if s[name]:
            out.append(text.format(f"{s[name]:.1f}"))
    if s["deess"]:
        out.append(f"deesser=i={s['deess'] / 100 * .6:.2f}:m=.5:f=.5:s=o")
    if s["even"]:
        out.append(f"dynaudnorm=f=400:g=15:p=.7:m={1 + s['even'] / 100 * 5:.1f}:s={s['even'] / 100 * 8:.1f}")
    if s["compress"]:
        k = s["compress"] / 100
        out.append(f"acompressor=threshold={10 ** ((-16 - 12 * k) / 20):.4f}:ratio={1.6 + 2.9 * k:.2f}:attack={18 - 10 * k:.0f}:release=160:knee=5:makeup=1")
    return out


def loudness(path, folder, form=()):
    """How loud a sound is, the way streaming sites measure it, and its highest peak."""
    said = ff(*form, "-i", path, "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-", cwd=folder)
    tail = said[said.rfind("Summary:"):]
    level, peak = re.search(r"I:\s+(-?[\d.]+) LUFS", tail), re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", tail)
    return float(level[1]) if level else -70.0, float(peak[1]) if peak and peak[1] != "-inf" else -90.0


def clean(folder, source, target, ask, job, seconds):
    """One cleaned-up copy of a source. Returns how loud it came out."""
    model = folder / "voice.rnnn"
    if not model.exists():          # beside the recording, so its path needs no special care on Windows
        model.write_bytes((MODELS / "voice.rnnn").read_bytes())
    steps = ["aresample=48000:async=1:first_pts=0", "aformat=sample_fmts=fltp", *chain(ask), "alimiter=limit=.97:level=0"]
    spare = target + ".part"
    job.run(["-i", source, "-map", "0:a:0", "-vn", "-af", ",".join(steps), "-ar", 48000, "-sample_fmt", "s16", "-c:a", "flac", "-compression_level", 2, "-f", "flac", spare], seconds, cwd=folder)
    from base import replace
    level, peak = loudness(spare, folder)
    replace(folder / spare, folder / target)
    return {"loud": level, "peak": peak}
