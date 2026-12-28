"""A live camera: your iPhone over Wi-Fi, or any webcam on this computer.

The camera's own page records at full quality and sends the video over in small pieces
while you record. The picture you see meanwhile is just a small, quick copy.
"""
import datetime
import ipaddress
import json
import os
import secrets
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from base import Oops, address, log, quiet, tool

HERE = Path(__file__).resolve().parent
MAX_PIECE, MAX_FRAME = 256 << 20, 2 << 20


class Camera:
    def __init__(self, home, arrived, tell):
        self.home, self.arrived, self.tell = home, arrived, tell
        self.bell = threading.Condition()
        self.source, self.door = "off", None
        self.seen, self.note = 0.0, ""
        self.order, self.on, self.watching = int(time.time()), False, 0.0
        self.shot = None                # what is being filmed or still arriving
        self.picture, self.picture_number = b"", 0
        self.tap = None                 # gets the video as it arrives, while live
        self.want = {"tall": 1080, "fps": 30}

    # -- turning it on and off -------------------------------------------------

    def use(self, source, fresh=False):
        if source not in ("off", "phone", "pc"):
            raise Oops("Pick a camera from the list.")
        if self.on:
            raise Oops("Stop recording first.")
        if source != self.source or fresh or source == "phone" and not self.door:
            self.close()
            kept = self._kept()
            if source == "phone":
                self.door = Door(self, self.home, {} if fresh else kept)
                kept.update(secret=self.door.secret, port=self.door.server.server_port)
            self.source, self.seen, self.note = source, 0.0, ""
            kept["phone"] = source == "phone"
            try:
                self.home.mkdir(parents=True, exist_ok=True)
                (self.home / "camera.json").write_text(json.dumps(kept), "utf-8")
            except OSError as err:
                log("Couldn't remember the camera:", err)

    def _kept(self):
        """The link stays the same from day to day, so a page left open on the phone reconnects."""
        try:
            kept = json.loads((self.home / "camera.json").read_text("utf-8"))
            return kept if isinstance(kept, dict) else {}
        except (OSError, ValueError):
            return {}

    def resume(self):
        """Opens the phone's link again if it was in use last time."""
        if self._kept().get("phone"):
            try:
                self.use("phone")
            except (Oops, OSError) as err:
                log("Couldn't open the phone camera:", err)

    def close(self):
        door, self.door = self.door, None
        if door:
            door.close()
        self.seen, self.source, self.picture = 0.0, "off", b""

    def connected(self):
        return self.source != "off" and time.time() - self.seen < 4.5

    # -- around a take ---------------------------------------------------------

    def begin(self, song):
        """Starts filming, and waits a moment for the camera to say it's rolling."""
        if not self.connected():
            return self.source == "off"
        with self.bell:
            self.order += 1
            self.on = True
            folder = self.folder(song)
            self.shot = {"id": self.order, "song": song, "file": folder / f".filming-{self.order}", "next": 0, "count": None, "began": None, "kind": "mp4",
                         "ended": None, "heard": time.time(), "dropped": False}
            self.bell.notify_all()
            shot = self.shot
            self.bell.wait_for(lambda: shot["began"], 4)
            return bool(shot["began"])

    def finish(self, keep=True):
        with self.bell:
            if not self.on:
                return
            self.on, self.shot["ended"], self.shot["heard"] = False, time.time(), time.time()
            self.shot["dropped"] = not keep
            self.order += 1
            self.bell.notify_all()
            threading.Thread(target=self._collect, args=(self.shot,), daemon=True).start()

    def discard(self):
        """The take wasn't kept, so its picture isn't either."""
        with self.bell:
            if self.shot:
                self.shot["dropped"] = True

    folder = None                       # set by the program

    def _collect(self, shot):
        """Waits for the last pieces, then hands the video over."""
        with self.bell:
            while shot["count"] is None or shot["next"] < shot["count"]:
                self.bell.wait(1)
                if time.time() - shot["heard"] > (90 if shot["next"] else 15):
                    break
            whole = shot["count"] is not None and shot["next"] >= shot["count"]
        raw = shot["file"]
        try:
            if shot["dropped"]:
                return
            if not shot["next"] or not raw.exists():
                return self.tell("The camera's video didn't arrive. Everything else in the recording is safe.", ok=False)
            if not whole:
                self.tell("The camera dropped out, so its video ends early.", ok=False)
            path = tidy(raw, shot["kind"])
            try:
                self.arrived(shot["song"], path, shot["began"] or shot["ended"])
            finally:
                path.unlink(missing_ok=True)
        except (Oops, OSError) as err:
            log("Camera problem:", repr(err))
            self.tell("I couldn't use the camera's video. Everything else in the recording is safe.", ok=False)
        finally:
            raw.unlink(missing_ok=True)
            with self.bell:             # only now is it no longer on its way
                if self.shot is shot:
                    self.shot = None

    # -- what the camera's page calls ------------------------------------------

    def ask(self, what, query, body, source):
        """One message from the camera's page. Returns what to answer."""
        if source != self.source:
            raise Oops("This camera isn't in use. Choose it again on the computer.")
        self.seen = time.time()
        if what == "wait":
            known = int(query.get("order", 0))
            with self.bell:
                self.bell.wait_for(lambda: self.order != known or self.source != source, 2.5)
                self.seen = time.time()
                return {"order": self.order, "on": self.on, "id": self.shot["id"] if self.on else 0, "watching": time.time() - self.watching < 3, "want": self.want}
        if what == "note":
            self.note = str(json.loads(body or b"{}").get("text", ""))[:200]
            return {}
        if what == "frame":
            self.picture, self.picture_number = body, self.picture_number + 1
            return {}
        with self.bell:
            shot = self.shot
            if not shot or int(query.get("id", 0)) != shot["id"]:
                return {"gone": True}           # nobody is waiting for this any more
            shot["heard"] = time.time()
            if what == "began":
                shot["began"] = time.time() - min(5.0, max(0.0, float(query.get("ago", 0)) / 1000))
                shot["kind"] = "webm" if "webm" in query.get("kind", "") else "mp4"
            elif what == "piece":
                number = int(query["n"])
                if number == shot["next"]:      # a repeat of an earlier piece is ignored
                    if self.tap:
                        self.tap(body)
                    else:
                        with open(shot["file"], "ab") as out:
                            out.write(body)
                    shot["next"] += 1
                elif number > shot["next"]:
                    return {"want": shot["next"]}
            elif what == "done":
                shot["count"] = int(query["count"])
            else:
                raise Oops("I don't know that message.")
            self.bell.notify_all()
            return {}

    def snapshot(self):
        shot = self.shot
        return {"source": self.source, "connected": self.connected(), "filming": self.on, "note": self.note, "picture": self.picture_number,
                "arriving": bool(shot and not self.on), "order": self.order,
                "url": self.door.url if self.door else "", "reached": self.door.reached if self.door else "", "code": self.door.code if self.door and not self.connected() else ""}


def tidy(raw, kind):
    """The pieces joined into a proper file, with a length and a table of contents."""
    target = raw.with_name(raw.name.lstrip(".") + "." + kind)
    done = subprocess.run([tool(), "-y", "-loglevel", "error", "-fflags", "+genpts", "-f", "mov" if kind == "mp4" else "matroska", "-i", str(raw), "-map", "0:v:0", "-map", "0:a:0?",
                           "-c", "copy", *(["-movflags", "+faststart"] if kind == "mp4" else []), str(target)], capture_output=True, stdin=subprocess.DEVNULL, **quiet())
    if done.returncode or not target.exists():
        target.unlink(missing_ok=True)
        raise Oops("bad video: " + done.stderr.decode(errors="replace")[-300:])
    return target


# ---------------------------------------------------------- the phone's own door --

def certificate(home, host):
    """A certificate for this computer's address. Phones only share a camera over a private connection."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    path, now = home / "camera.pem", datetime.datetime.now(datetime.timezone.utc)
    address = ipaddress.ip_address(host)
    try:
        old = x509.load_pem_x509_certificate(path.read_bytes())
        names = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
        if address in names and old.not_valid_after_utc > now + datetime.timedelta(days=2):
            return path
    except (OSError, ValueError, x509.ExtensionNotFound):
        pass
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Capture Studio on this computer")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=390))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(key, hashes.SHA256()))
    home.mkdir(parents=True, exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
        out.write(cert.public_bytes(serialization.Encoding.PEM))
        out.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return path


class Door:
    """The one page the phone can open. It can send camera pictures, and nothing else."""

    def __init__(self, camera, home, kept):
        host = address()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate(home, host))
        secret = kept.get("secret")
        self.secret = secret if isinstance(secret, str) and len(secret) >= 12 else secrets.token_urlsafe(9)
        self.reached = ""               # how far a phone got: knocked, then opened
        door = self

        class Handler(BaseHTTPRequestHandler):
            timeout, protocol_version = 40, "HTTP/1.1"

            def setup(self):
                # The greeting happens here, in its own thread, so a stuck phone can't block others.
                self.request.settimeout(10)
                door.reached = door.reached or "knocked"
                self.request = context.wrap_socket(self.request, server_side=True)
                super().setup()

            def _say(self, code, body, kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _path(self):
                path, _, query = self.path.partition("?")
                bits = path.strip("/").split("/")
                if not secrets.compare_digest(bits[0].encode(), door.secret.encode()) or len(bits) > 2:
                    return None, {}
                return bits[1] if len(bits) == 2 else "", {k: v[0] for k, v in parse_qs(query).items()}

            def do_GET(self):
                if self._path()[0] != "":
                    return self._say(404, b"Not found", "text/plain")
                door.reached = "opened"
                page = (HERE / "phone.html").read_text("utf-8").replace("/*camera.js*/", (HERE / "camera.js").read_text("utf-8"))
                self._say(200, page.encode(), "text/html; charset=utf-8")

            def do_POST(self):
                what, query = self._path()
                size = int(self.headers.get("Content-Length") or 0)
                if not what or not 0 <= size <= (MAX_PIECE if what == "piece" else MAX_FRAME):
                    self.close_connection = True
                    return self._say(404, b"{}")
                body = self.rfile.read(size)
                if len(body) < size:
                    self.close_connection = True
                    return
                try:
                    self._say(200, json.dumps(camera.ask(what, query, body, "phone")).encode())
                except (Oops, ValueError, KeyError) as err:
                    self._say(400, json.dumps({"error": str(err)}).encode())

            def log_message(self, *_):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_):
                pass
        try:
            self.server = Server(("0.0.0.0", int(kept.get("port") or 0)), Handler)
        except (OSError, ValueError, OverflowError):
            self.server = Server(("0.0.0.0", 0), Handler)       # something else has that spot now
        self.url = f"https://{host}:{self.server.server_port}/{self.secret}"
        import segno
        self.code = segno.make(self.url, micro=False).svg_inline(scale=5, border=3, dark="#120c16", light="#ffffff")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
