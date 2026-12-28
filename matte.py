"""Finds the person in the camera's picture, so the background can be blurred, replaced or removed.

It runs once after recording, on the processor, and the result is kept as a small black
and white video. Changing your mind about the background afterwards costs nothing.
"""
import subprocess

import numpy as np

from base import MODELS, Oops, ff, length, quiet, replace, tool

SIZES = {"quick": (384, .7, 2), "best": (640, .6, 1)}       # longest side, how much smaller the first look is, and to look at every how many pictures
FPS = 30


class Finder:
    """Person or not, picture by picture. It remembers the last few, which keeps edges steady."""

    def __init__(self, ratio, threads=0):
        import onnxruntime
        ways = onnxruntime.SessionOptions()
        ways.intra_op_num_threads = threads
        ways.log_severity_level = 3
        self.net = onnxruntime.InferenceSession(str(MODELS / "person.onnx"), ways, providers=["CPUExecutionProvider"])
        self.ratio, self.memory = np.array([ratio], np.float32), None

    def look(self, picture):
        """picture is height x width x 3 bytes. Returns height x width bytes."""
        if self.memory is None:
            self.memory = [np.zeros((1, 1, 1, 1), np.float32)] * 4
        x = np.ascontiguousarray(picture.transpose(2, 0, 1)[None], np.float32) / 255
        try:
            pha, *self.memory = self.net.run(["pha", "r1o", "r2o", "r3o", "r4o"], {"src": x, "downsample_ratio": self.ratio, **{f"r{k + 1}i": m for k, m in enumerate(self.memory)}})
        except Exception:
            self.memory = None          # the picture changed size
            raise
        return (pha[0, 0] * 255).astype(np.uint8)


def make(folder, video, quality, job):
    """Writes matte.mp4 (the person in white) and look.mp4 (a light copy for the editor)."""
    about = length(folder / video)
    if not about["w"]:
        raise Oops("The camera's video couldn't be read.")
    side, ratio, every = SIZES[quality]
    scale = side / max(about["w"], about["h"])
    w, h = (max(64, round(about[k] * scale / 16) * 16) for k in "wh")
    finder, total = Finder(ratio), max(1, int(about["seconds"] * FPS / every))
    source = subprocess.Popen([tool(), "-nostdin", "-loglevel", "error", "-i", video, "-map", "0:v:0", "-vf", f"fps={FPS // every}:start_time=0,scale={w}:{h}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, cwd=folder, **quiet())
    sink = subprocess.Popen([tool(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                             "-crf", "12", "-g", str(FPS), "-f", "mp4", "matte.part"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=folder, **quiet())
    count, before = 0, None
    try:
        while len(data := source.stdout.read(w * h * 3)) == w * h * 3:
            if job.cancelled:
                raise Oops("Cancelled.")
            mask = finder.look(np.frombuffer(data, np.uint8).reshape(h, w, 3))
            if every == 2 and before is not None:       # the pictures in between are halfway between
                sink.stdin.write(((before.astype(np.uint16) + mask) // 2).astype(np.uint8).tobytes())
            sink.stdin.write(mask.tobytes())
            before = mask
            count += 1
            job.tell(min(.94, count / total * .94))
        sink.stdin.close()
        if sink.wait(60) or not count:
            raise Oops("The background couldn't be found in this video.")
    finally:
        for process in (source, sink):
            if process.poll() is None:
                process.kill()
                process.wait(5)
        source.stdout.close()
        if job.cancelled:
            (folder / "matte.part").unlink(missing_ok=True)
    tall = 540 if about["w"] >= about["h"] else 960
    wide = round(about["w"] * tall / about["h"] / 2) * 2
    ff("-loglevel", "error", "-i", video, "-i", "matte.part", "-filter_complex",
       f"[0:v]fps={FPS}:start_time=0,scale={wide}:{tall},format=yuv420p,setsar=1[a];[1:v]scale={wide}:{tall},format=yuv420p,setsar=1[b];[a][b]vstack=shortest=1[v]",
       "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", 21, "-g", FPS, "-movflags", "+faststart", "-f", "mp4", "look.part", cwd=folder)
    replace(folder / "look.part", folder / "look.mp4")
    replace(folder / "matte.part", folder / "matte.mp4")
    return {"quality": quality}


_live = {}


def cutout(jpeg):
    """The live picture with the background gone, as a WebP with see-through parts."""
    import io
    from PIL import Image
    picture = Image.open(io.BytesIO(jpeg)).convert("RGB")
    w, h = (round(v * 256 / max(picture.size) / 16) * 16 for v in picture.size)
    if _live.get("size") != (w, h):
        _live.update(size=(w, h), finder=Finder(1.0, 2))
    mask = _live["finder"].look(np.asarray(picture.resize((w, h))))
    picture.putalpha(Image.fromarray(mask).resize(picture.size, Image.BILINEAR))
    out = io.BytesIO()
    picture.save(out, "WEBP", quality=70, method=0)
    return out.getvalue()
