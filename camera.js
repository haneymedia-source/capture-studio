// Runs the camera, both on the phone's page and for a webcam on this computer.
class LiveCamera {
  constructor(base, video, say, frames) { Object.assign(this, { base, video, say, frames, stream: null, order: 0, alive: false, rec: null, queue: [], sending: false, watching: false, failed: 0, want: { tall: 1080, fps: 30 } }); }
  post(what, body, q = {}) { return fetch(`${this.base}/${what}?${new URLSearchParams(q)}`, { method: "POST", headers: { "X-Capture": "1" }, body }).then(async r => { const x = await r.json(); if (!r.ok) throw Object.assign(new Error(x.error || "refused"), { refused: true }); return x.result ?? x; }); }
  async open(video, audio) {
    this.shut();
    const plain = audio && { ...(audio === true ? {} : audio), echoCancellation: false, noiseSuppression: false, autoGainControl: true };
    const want = { ...video, ...this.size() };
    try { this.stream = await navigator.mediaDevices.getUserMedia({ video: want, audio: plain || false }); }
    catch (e) { if (!plain || e.name === "NotAllowedError") throw e; this.stream = await navigator.mediaDevices.getUserMedia({ video: want }); }   // no usable mic: the picture alone still works
    this.video.srcObject = this.stream; this.video.muted = true; await this.video.play().catch(() => {});
    this.stream.getVideoTracks()[0].onended = () => { this.say("lost"); this.post("note", JSON.stringify({ text: "The camera stopped. Turn it on again." })).catch(() => {}); };
    if (!this.alive) { this.alive = true; this.listen(); if (this.frames) this.glance(); }
  }
  size() { return { width: { ideal: Math.round(this.want.tall * 16 / 9) }, height: { ideal: this.want.tall }, frameRate: { ideal: this.want.fps } }; }
  shut() { if (this.rec) this.end(); this.stream?.getTracks().forEach(t => { t.onended = null; t.stop(); }); this.stream = null; }
  stop() { this.alive = false; this.shut(); }
  async listen() {
    while (this.alive) {
      try {
        const r = await this.post("wait", null, { order: this.order }); this.failed = 0; this.order = r.order; this.watching = r.watching;
        if (r.want && !this.rec && (r.want.tall !== this.want.tall || r.want.fps !== this.want.fps)) { this.want = r.want; await this.stream?.getVideoTracks()[0].applyConstraints(this.size()).catch(() => {}); }
        if (r.on && !this.rec) this.begin(r.id); else if (!r.on && this.rec && !this.rec.ending) { const x = this.rec; x.ending = true; setTimeout(() => this.rec === x && this.end(), 500); }   // a little extra, so the end isn't clipped
        this.say(this.rec ? "filming" : this.queue.length ? "sending" : "ready");
      } catch (e) { this.failed++; this.say(e.refused ? "refused" : "offline"); await new Promise(r => setTimeout(r, 800)); }
    }
  }
  begin(id) {
    if (!this.stream) return;
    const kind = ["video/mp4;codecs=avc1.640028,mp4a.40.2", "video/mp4;codecs=avc1.42E01E,mp4a.40.2", "video/mp4;codecs=avc1", "video/mp4", "video/webm;codecs=h264", "video/webm"].find(k => MediaRecorder.isTypeSupported(k)) || "";
    const m = new MediaRecorder(this.stream, { ...(kind && { mimeType: kind }), videoBitsPerSecond: this.want.tall > 1080 ? 32e6 : this.want.fps > 30 ? 18e6 : this.want.tall > 720 ? 12e6 : 7e6, audioBitsPerSecond: 128000 }), x = { id, m, n: 0, ending: false }; this.rec = x;
    m.onstart = () => { const at = performance.now(); this.put("began", null, { id, kind: m.mimeType || kind }, at); };
    m.ondataavailable = e => { if (e.data.size) this.put("piece", e.data, { id, n: x.n++ }); };
    m.onstop = () => { this.put("done", null, { id, count: x.n }); if (this.rec === x) this.rec = null; };
    m.onerror = () => this.end();
    m.start(1000);
  }
  end() { const x = this.rec; this.rec = null; if (x && x.m.state !== "inactive") x.m.stop(); }
  put(what, body, q, at) { this.queue.push({ what, body, q, at }); this.send(); }
  async send() {     // one at a time and in order, trying again if the Wi-Fi hiccups
    if (this.sending) return; this.sending = true;
    while (this.queue.length) {
      const j = this.queue[0];
      try { const r = await this.post(j.what, j.body, j.at ? { ...j.q, ago: Math.round(performance.now() - j.at) } : j.q); if (r.gone) this.queue = this.queue.filter(k => k.q.id !== j.q.id); else this.queue.shift(); }
      catch (e) { if (e.refused) this.queue.shift(); else await new Promise(r => setTimeout(r, 700)); }
    }
    this.sending = false; if (!this.rec) this.say("ready");
  }
  async glance() {   // small quick pictures, so you can see yourself on the computer
    const c = document.createElement("canvas"), g = c.getContext("2d");
    while (this.alive) {
      const v = this.video, began = performance.now();
      if (this.stream && this.watching && v.videoWidth && this.queue.length < 3 && !document.hidden) {
        const s = 480 / Math.max(v.videoWidth, v.videoHeight); c.width = v.videoWidth * s; c.height = v.videoHeight * s; g.drawImage(v, 0, 0, c.width, c.height);
        const b = await new Promise(r => c.toBlob(r, "image/jpeg", .6)); if (b) await this.post("frame", b).catch(() => {});
      }
      await new Promise(r => setTimeout(r, Math.max(20, 100 - (performance.now() - began))));
    }
  }
}
