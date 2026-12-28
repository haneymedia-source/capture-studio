// Capture Studio's window.
const $ = id => document.getElementById(id), all = (q, home = document) => [...home.querySelectorAll(q)];
const make = (tag, props = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(props)) k in e && k !== "list" ? e[k] = v : e.setAttribute(k, v); e.append(...kids); return e; };
const clone = x => JSON.parse(JSON.stringify(x)), clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const mmss = (s, fine) => { s = Math.max(0, s); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = (fine ? (Math.floor(s * 10) % 600 / 10).toFixed(1).padStart(4, "0") : String(Math.floor(s) % 60).padStart(2, "0")); return (h ? h + ":" : "") + String(m).padStart(2, "0") + ":" + x; };
const giga = b => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB";
let S = null, menu = null, toastTimer, tab = "record", gone = false;
function toast(text, long = 5000) { if (gone) return; $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { if (!gone) $("toast").hidden = true; }, long); }
async function post(path, body = {}, raw) {
  let r;
  try { r = await fetch(path, { method: "POST", headers: { "X-Capture": "1" }, body: raw || JSON.stringify(body) }); }
  catch { if (!gone) toast("Capture Studio isn't running. Start it again."); return null; }
  if (path === "/table" && r.ok) return new Uint8Array(await r.arrayBuffer());
  const x = await r.json(); if (x.error) { toast(x.error, 8000); return null; }
  return x.result ?? (raw ? x : {});
}
const set = (name, value) => { S.prefs[name] = value; return post("/set", { name, value }); };
function later(job, wait) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => job(...a), wait); }; }
function options(box, list, value) { const key = JSON.stringify(list); if (box.dataset.key !== key) { box.dataset.key = key; box.replaceChildren(...list.map(([v, t]) => new Option(t, v))); } if (document.activeElement !== box && box.value !== String(value)) box.value = value; }
function pick(box, list, value, choose) { const key = JSON.stringify(list); if (box.dataset.key !== key) { box.dataset.key = key; box.replaceChildren(...list.map(([v, t]) => make("button", { textContent: t, "data-v": v }))); } box.onclick = e => { const b = e.target.closest("button"); if (b) choose(b.dataset.v); }; all("button", box).forEach(b => b.setAttribute("aria-pressed", b.dataset.v === String(value))); }
function slide(box, id, label, low, high, step, value, change, unit = "") {
  let e = box.querySelector(`[data-s="${id}"]`);
  if (!e) { const key = "s-" + box.id + id; e = make("div", { className: "slide", "data-s": id }, make("label", { textContent: label, htmlFor: key }), make("input", { type: "range", id: key, min: low, max: high, step }), make("output")); box.append(e); e.children[1].ondblclick = () => { e.children[1].value = e.usual ?? 0; e.children[1].oninput(); }; }
  const i = e.children[1], say = () => e.children[2].textContent = (unit === " dB" && i.value > 0 ? "+" : "") + Number(i.value) + unit;
  i.oninput = () => { say(); change(Number(i.value)); }; if (document.activeElement !== i || !i.matches(":active")) i.value = value; say(); return e;
}
const SHAPES = [["wide", "Wide 16:9"], ["square", "Square 1:1"], ["tall", "Tall 9:16"], ["portrait", "4:5"], ["screen", "Same as screen"]], LAYOUTS = [["corner", "Camera in the corner"], ["screen", "Only the screen"], ["camera", "Only the camera"], ["side", "Side by side"]];
const CAMS = [["circle", "Circle"], ["square", "Square"], ["tall", "Tall"], ["wide", "Full picture"]];

// ---------------------------------------------------------------- tabs
function show(name) {
  if (tab === name) return; tab = name;
  F.stop(); for (const t of ["record", "finalize", "combine"]) { $(t).hidden = t !== name; $("t-" + t).setAttribute("aria-selected", t === name); }
  if (name !== "finalize") { P.stop(); P.flush(); if (name === "combine") { F.poll = 0; paintFilm(); } } else { if (!P.now) { const first = S.projects.find(p => p.status === "ready"); if (first) P.open(first.id); } P.dirty = true; requestAnimationFrame(drawLanes); }
}
$("t-record").onclick = () => show("record"); $("t-finalize").onclick = () => show("finalize"); $("t-combine").onclick = () => show("combine");

// ---------------------------------------------------------------- the live preview
let cam = null, opening = false, webcams = [], plan = null, planKey = "", peeking = false, looking = false, screenShape = 16 / 9, camShape = 0;
const mirror = make("video", { muted: true, playsInline: true, autoplay: true }), face = make("img", { alt: "The camera" });
async function listCams(ask) {
  try { if (ask) (await navigator.mediaDevices.getUserMedia({ video: true })).getTracks().forEach(t => t.stop()); webcams = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput" && d.deviceId); }
  catch { webcams = []; if (ask) toast("No webcam answered. Check that it's plugged in and that this window may use it."); }
}
async function useCam(id) {
  if (id === "find") { await listCams(true); id = webcams[0]?.deviceId || "off"; }
  const source = ["off", "phone"].includes(id) ? id : "pc"; opening = true;
  cam?.stop(); cam = null; mirror.srcObject = null; camShape = 0; planKey = "";
  try { localStorage.setItem("webcam", source === "pc" ? id : ""); } catch {}
  const ok = await post("/camera/use", { source: "off" }) && await post("/camera/use", { source });
  if (ok && source === "pc") {
    const devices = await navigator.mediaDevices.enumerateDevices(), d = devices.find(x => x.deviceId === id), mic = d?.groupId && devices.find(x => x.kind === "audioinput" && x.groupId === d.groupId && !["default", "communications"].includes(x.deviceId));
    cam = new LiveCamera("/camera", mirror, () => {}, true); cam.chosen = id; cam.want = { tall: S.prefs.cam_tall, fps: S.prefs.cam_fps };
    try { await cam.open({ deviceId: { exact: id } }, mic ? { deviceId: { exact: mic.deviceId } } : null); } catch { cam.stop(); cam = null; post("/camera/use", { source: "off" }); toast("That webcam wouldn't start. Close other programs that use it and try again."); }
  }
  opening = false;
}
$("camera").onchange = e => useCam(e.target.value); $("fresh").onclick = () => post("/camera/use", { source: "phone", fresh: true });
navigator.mediaDevices?.addEventListener("devicechange", () => listCams(false));
const camName = () => S.camera.source === "pc" ? cam?.chosen || "off" : S.camera.source;
function paintCamera() {
  const k = S.camera; if (opening) return;
  if (k.source === "pc" && !cam && S.phase === "idle") { post("/camera/use", { source: "off" }); return; }
  options($("camera"), [["off", "No camera"], ["phone", "My iPhone, over Wi-Fi"], ...webcams.map((w, i) => [w.deviceId, w.label || "Webcam " + (i + 1)]), ...(webcams.some(w => w.label) ? [] : [["find", "Find webcams on this computer…"]])], camName());
  $("phonebox").hidden = !k.code; if (k.code && $("camurl").textContent !== k.url) { $("qr").innerHTML = k.code; $("camurl").textContent = k.url; }
  $("camset").hidden = k.source === "off";
  $("camnote").textContent = k.source === "off" ? "" : k.note || (k.connected ? k.arriving ? "Sending the last part of the video…" : "Connected." : k.source === "phone" ? (k.reached === "opened" ? "Your phone opened the page. Tap Start the camera on it, and allow the camera and mic." : k.reached === "knocked" ? "Your phone got through but stopped at the warning. On the phone, tap Show Details, then visit this website." : "Waiting for your phone.") : "Starting…");
}
function putBox(layer, inner, box, w, h, flip) {
  layer.hidden = !box || !inner; if (layer.hidden) return;
  Object.assign(layer.style, { left: box.x / w * 100 + "%", top: box.y / h * 100 + "%", width: box.w / w * 100 + "%", height: box.h / h * 100 + "%", borderRadius: box.round ? `${box.round / box.w * 100}% / ${box.round / box.h * 100}%` : 0 });
  let [x, y, cw, ch] = box.crop; if (flip) x = 1 - x - cw;
  Object.assign(inner.style, { width: 100 / cw + "%", height: 100 / ch + "%", left: -(flip ? 1 - x - cw : x) / cw * 100 + "%", top: -y / ch * 100 + "%", transform: flip ? "scaleX(-1)" : "", objectFit: "fill" });
}
async function layLive() {
  if (!S) return;
  const e = S.prefs.edit, on = S.camera.connected && camShape, hasScreen = S.prefs.source !== "none", key = JSON.stringify([e, hasScreen && screenShape, on]);
  if (key !== planKey) { planKey = key; plan = await post("/boxes", { edit: e, screen: hasScreen ? screenShape : 0, camera: on || 0 }); }
  if (!plan) return;
  $("live").style.setProperty("--ratio", plan.w / plan.h);
  const boxes = plan.layouts[e.layout], cut = e.back.kind !== "keep", eye = S.camera.source === "pc" && !cut ? mirror : face;
  const img = $("l-screen").firstChild, layer = $("l-cam");
  putBox($("l-screen"), img, boxes.screen, plan.w, plan.h);
  if (layer.firstChild !== eye) { layer.replaceChildren(eye); if (eye === mirror) mirror.play().catch(() => {}); }
  putBox(layer, eye, boxes.camera, plan.w, plan.h, e.cam.mirror); layer.classList.toggle("cut", e.back.kind === "remove");
  layer.style.background = e.back.kind === "color" ? (menu.gradients[e.back.value] ? `linear-gradient(135deg, ${menu.gradients[e.back.value]})` : e.back.value) : e.back.kind === "blur" ? "#3b4149" : "";
  if (e.back.kind === "remove") layer.style.borderRadius = e.cam.shape === "wide" ? 0 : layer.style.borderRadius;
  $("l-back").hidden = !(boxes.screen && e.fit === "fit" && e.backdrop.kind === "blur"); grip($("l-grip"), e.layout === "corner" && boxes.camera, plan);
  $("l-empty").hidden = !!(boxes.screen || boxes.camera); $("l-empty").textContent = "Pick a screen on the right, or connect a camera.";
}
function grip(g, box, p) { g.hidden = !box; if (box) Object.assign(g.style, { left: box.x / p.w * 100 + "%", top: box.y / p.h * 100 + "%", width: box.w / p.w * 100 + "%", height: box.h / p.h * 100 + "%" }); }
function dragging(g, frame, edit, change) {      // move or resize the camera on the picture
  g.onpointerdown = e => {
    e.preventDefault(); g.setPointerCapture(e.pointerId); g.focus({ preventScroll: true }); const c = edit().cam, r = frame.getBoundingClientRect(), from = { ...c }, x0 = e.clientX, y0 = e.clientY, sizing = e.target !== g, short = Math.min(r.width, r.height); change("start");
    const b = g.getBoundingClientRect(); from.x = (b.left + b.width / 2 - r.left) / r.width; from.y = (b.top + b.height / 2 - r.top) / r.height;
    g.onpointermove = m => { const dx = m.clientX - x0, dy = m.clientY - y0; if (sizing) c.size = clamp(from.size + 2 * Math.max(dx, dy) / short, .1, 1); else { c.x = clamp(from.x + dx / r.width, 0, 1); c.y = clamp(from.y + dy / r.height, 0, 1); } change("move"); };
    g.onpointerup = g.onpointercancel = () => { g.onpointermove = null; change("end"); };
  };
  g.onkeydown = e => { const by = { ArrowLeft: ["x", -.01], ArrowRight: ["x", .01], ArrowUp: ["y", -.01], ArrowDown: ["y", .01], "+": ["size", .02], "=": ["size", .02], "-": ["size", -.02] }[e.key]; if (!by) return; e.preventDefault(); e.stopPropagation(); change("start"); const c = edit().cam; c[by[0]] = clamp(c[by[0]] + by[1], by[0] === "size" ? .1 : 0, 1); change("move"); change("end"); };
}
const keepEdit = later(() => set("edit", S.prefs.edit), 250);
let holding = false;
dragging($("l-grip"), $("live"), () => S.prefs.edit, what => { holding = what !== "end"; layLive(); if (what === "end") keepEdit(); });
const tune = job => { job(S.prefs.edit); holding = true; layLive(); keepEdit(); setTimeout(() => holding = false, 700); };
async function look() { if (gone) return;       // pictures of the screen, a few times a second, and only when they're visible
  if (S && tab === "record" && !document.hidden && !looking) {
    looking = true;
    if (S.prefs.source && S.sources.length && S.prefs.source !== "none" && (S.phase === "idle" || !S.prefs.hide)) { const i = new Image(); await new Promise(r => { i.onload = i.onerror = r; i.src = "/peek?" + Date.now(); }); if (i.naturalWidth) { $("l-screen").firstChild.src = $("l-back").src = i.src; const s = S.sources.find(x => x.id === S.prefs.source); screenShape = S.prefs.source === "area" || !s ? i.naturalWidth / i.naturalHeight : s.w / s.h; } }
    looking = false; layLive();
  }
  setTimeout(look, S && S.phase !== "idle" ? 1500 : 450);
}
async function lookCam() { if (gone) return;
  if (S && tab === "record" && !document.hidden && S.camera.connected) {
    const cut = S.prefs.edit.back.kind !== "keep" && S.phase === "idle";
    if (S.camera.source === "pc" && mirror.videoWidth) camShape = mirror.videoWidth / mirror.videoHeight;
    if (S.camera.source === "phone" || cut) { const i = new Image(); await new Promise(r => { i.onload = i.onerror = r; i.src = (cut ? "/camera/cut?" : "/camera/view?") + Date.now(); }); if (i.naturalWidth) { face.src = i.src; camShape = i.naturalWidth / i.naturalHeight; } }
    layLive();
  }
  setTimeout(lookCam, 90);
}

// ---------------------------------------------------------------- the record tab
function paintRecord() {
  const p = S.prefs, e = p.edit, busy = S.phase !== "idle", area = p.area && `Part of the screen (${p.area.w} × ${p.area.h})`;
  options($("source"), [...S.sources.map(s => [s.id, `${s.name} (${s.w} × ${s.h})`]), ...(area ? [["area", area]] : []), ["none", "No screen, only the camera"]], p.source);
  for (const s of all("[data-pref]")) { if (s.type === "checkbox") s.checked = p[s.dataset.pref]; else if (document.activeElement !== s) s.value = p[s.dataset.pref]; }
  options($("mic"), [["", "No microphone"], ...S.mics.map(m => [m.id, m.name])], p.mic);
  const m = S.mics.find(x => x.id === p.mic); $("inputrow").hidden = !m || m.channels < 2; if (m) options($("input"), Array.from({ length: m.channels }, (_, k) => [k + 1, "Input " + (k + 1)]), p.input);
  options($("computer"), [["", "Don't record it"], ["default", "Whatever is playing"], ...S.speakers.map(s => [s.id, s.name])], p.computer);
  for (const [id, x] of [["m-mic", S.mic], ["m-comp", S.computer]]) $(id).style.clipPath = `inset(0 ${100 - clamp((20 * Math.log10(Math.max(x.peak, 1e-5)) + 60) / 60 * 100, 0, 100)}% 0 0)`;
  $("micnote").textContent = S.mic.problem || (S.mic.clipped ? "Too loud. Turn the gain down a little." : ""); $("compnote").textContent = S.computer.problem;
  pick($("r-shape"), SHAPES, e.shape, v => tune(x => x.shape = v)); pick($("r-layout"), LAYOUTS, e.layout, v => tune(x => x.layout = v));
  for (const [id, a, b] of [["r-back", "back", "kind"], ["r-camshape", "cam", "shape"]]) if (document.activeElement !== $(id)) $(id).value = e[a][b]; $("r-mirror").checked = e.cam.mirror;
  $("rec").classList.toggle("on", S.phase === "recording"); $("rec").disabled = counting || !["idle", "recording"].includes(S.phase); $("rec").setAttribute("aria-label", S.phase === "recording" ? "Stop" : "Record");
  $("clock").textContent = S.phase === "live" ? mmss(S.live?.seconds || 0) : S.phase === "starting" ? "Starting" : S.phase === "stopping" ? "Saving" : mmss(S.seconds); $("clock").classList.toggle("on", S.phase === "recording" && !S.paused || onAir());
  $("pause").hidden = $("mark").hidden = S.phase !== "recording"; $("pause").textContent = S.paused ? "Carry on" : "Pause"; $("mark").textContent = S.marks ? `Mark this spot (${S.marks})` : "Mark this spot";
  $("way").textContent = p.source === "none" ? "Records only the camera." : S.way; $("recnote").textContent = S.slow ? "This computer can't keep up. Pick a lower frame rate or resolution." : S.note; $("keys").hidden = !S.windows; $("keys").textContent = "Ctrl+Shift+F9 records and stops, F10 pauses, F11 marks a spot" + (p.replay ? ", F12 saves a replay." : ".");
  for (const x of all("#record .side select, #record .side input, #choosearea, #rescan, #rewin, #fresh")) x.disabled = busy && x.id !== "g-key" && !["r-back", "r-camshape", "r-mirror"].includes(x.id);
  paintCamera(); paintLive();
}
for (const s of all("[data-pref]")) s.onchange = async () => { const v = s.type === "checkbox" ? s.checked : /^\d+$/.test(s.value) ? Number(s.value) : s.value; s.blur(); if (await set(s.dataset.pref, v) && cam && s.dataset.pref.startsWith("cam_")) cam.want = { ...cam.want }; };
$("source").onchange = e => { e.target.blur(); planKey = ""; set("source", e.target.value); }; $("mic").onchange = e => { e.target.blur(); set("mic", e.target.value); }; $("input").onchange = e => { e.target.blur(); set("input", Number(e.target.value)); }; $("computer").onchange = e => { e.target.blur(); set("computer", e.target.value); };
$("r-back").onchange = e => { e.target.blur(); tune(x => x.back.kind = e.target.value); }; $("r-camshape").onchange = e => { e.target.blur(); tune(x => x.cam.shape = e.target.value); }; $("r-mirror").onchange = e => tune(x => x.cam.mirror = e.target.checked);
$("rescan").onclick = () => post("/scan"); $("rewin").onclick = () => post("/windows"); $("pause").onclick = () => post("/pause"); $("mark").onclick = () => post("/mark");
let counting = false;
$("rec").onclick = async () => {
  if (S.phase === "recording") { const r = await post("/stop"); if (r) toast("Getting your recording ready. It'll be in Finalize in a moment."); return; }
  counting = true; $("rec").disabled = true; P.stop();
  for (let n = S.prefs.count; n > 0; n--) { $("countdown").hidden = false; $("countdown").textContent = n; await new Promise(r => setTimeout(r, 1000)); }
  $("countdown").hidden = true; await post("/start"); counting = false;
};

// ---- instant replay, and going live
const HELP = { youtube: "In YouTube Studio, press Create, then Go live, and copy the stream key from the Stream tab. The first time, YouTube asks for a phone check and can take a day to switch streaming on.", twitch: "In Twitch's Creator Dashboard, open Settings, then Stream, and copy the primary stream key.", other: "Copy the server address and stream key from the site you're streaming to." };
const onAir = () => S.phase === "live" && ["live", "reconnecting"].includes(S.live?.state);
let changing = false, airing = false;
function paintLive() {
  const g = S.prefs.live, l = S.live, busy = S.phase === "live", other = g.service === "other"; $("replaynote").textContent = S.replay.note; $("replay").disabled = !S.replay.on; $("replay2").hidden = !S.replay.on || S.phase !== "idle";
  for (const [id, k] of [["g-service", "service"], ["g-tall", "tall"], ["g-fps", "fps"], ["g-address", "address"]]) if (document.activeElement !== $(id)) $(id).value = g[k]; $("g-copy").checked = g.keep;
  const kept = S.keys[g.service] && !changing; $("g-addressrow").hidden = !other; $("g-keyrow").hidden = kept; $("g-kept").hidden = !kept; $("g-help").hidden = kept; $("g-help").textContent = HELP[g.service] + " Keep it private: anyone who has it can stream as you.";
  $("unlive").hidden = !busy; $("g-go").textContent = busy ? "End stream" : airing ? "Starting…" : "Go live"; $("g-go").className = busy ? "bad" : "go"; $("g-go").disabled = airing && !busy || !busy && (S.phase !== "idle" || !kept);
  const fresh = l && (busy || Date.now() - (paintLive.ended || 0) < 6e5 || l.state === "failed"); $("g-say").className = busy && onAir() ? "small onair" : l?.state === "failed" ? "small warn" : "small soft";
  $("g-say").textContent = busy ? (!l || ["ended", "failed", "connecting"].includes(l.state) ? "Connecting. This takes a few seconds…" : l.state === "reconnecting" ? l.note : "You're live. " + (l.slow ? "This computer can't keep up. End the stream and pick 720p at 30." : l.note)) : fresh && l.state !== "connecting" ? l.note || (l.saved ? "The stream ended. The copy is in your save folder." : "The stream ended.") : S.prefs.edit.back.kind !== "keep" && S.camera.connected ? "The camera's background stays as it is while you're live." : "";
}
const goSet = (k, v) => { S.prefs.live = { ...S.prefs.live, [k]: v }; set("live", S.prefs.live); };
$("g-service").onchange = e => { e.target.blur(); changing = false; goSet("service", e.target.value); }; for (const k of ["tall", "fps"]) $("g-" + k).onchange = e => { e.target.blur(); goSet(k, Number(e.target.value)); }; $("g-address").onchange = e => goSet("address", e.target.value.trim()); $("g-copy").onchange = e => goSet("keep", e.target.checked);
$("g-keep").onclick = async () => { const key = $("g-key").value.trim(); if (!key) return toast("Paste your stream key first."); if (await post("/live/key", { service: S.prefs.live.service, key })) { $("g-key").value = ""; changing = false; } }; $("g-key").onkeydown = e => { if (e.key === "Enter") $("g-keep").click(); };
$("g-change").onclick = () => { changing = true; paintLive(); $("g-key").focus(); };
$("unlive").onclick = () => { paintLive.ended = Date.now(); post("/live/stop"); }; $("g-go").onclick = () => { if (S.phase === "live") return $("unlive").onclick(); $("y-say").textContent = `The stream starts on ${{ youtube: "YouTube", twitch: "Twitch", other: "your site" }[S.prefs.live.service]} right away, and people may be able to watch as soon as it does. Your screen is sent just as it is, so close anything private first.`; $("airing").showModal(); };
$("y-no").onclick = () => $("airing").close(); $("y-yes").onclick = async () => { $("airing").close(); airing = true; P.stop(); if (camShape) await post("/shape", { camera: camShape }); await post("/live/start"); airing = false; };
$("replay").onclick = $("replay2").onclick = async () => { if (await post("/replay")) toast("Replay saved. It'll be in Finalize in a moment."); };

// ---- picking part of the screen
let rect = null, shotScreen = null;
async function openShot() { shotScreen = S.sources.find(s => s.id === $("a-screen").value); $("shot").firstChild.src = `/peek?big&whole=${shotScreen.id}&${Date.now()}`; rect = null; drawRect(); }
function drawRect() { const b = $("shot").lastChild; b.hidden = !rect; $("a-yes").disabled = !rect; if (!rect) { $("a-size").textContent = ""; return; } Object.assign(b.style, { left: rect.x / shotScreen.w * 100 + "%", top: rect.y / shotScreen.h * 100 + "%", width: rect.w / shotScreen.w * 100 + "%", height: rect.h / shotScreen.h * 100 + "%" }); $("a-size").textContent = `${rect.w} × ${rect.h}`; }
$("choosearea").onclick = () => { const list = S.sources.filter(s => s.kind === "monitor"); if (!list.length) return; options($("a-screen"), list.map(s => [s.id, s.name]), list[0].id); $("area").showModal(); openShot(); };
$("a-screen").onchange = openShot;
$("shot").onpointerdown = e => {
  e.preventDefault(); $("shot").setPointerCapture(e.pointerId); const r = $("shot").getBoundingClientRect(), W = shotScreen.w, H = shotScreen.h, at = m => [clamp((m.clientX - r.left) / r.width, 0, 1) * W, clamp((m.clientY - r.top) / r.height, 0, 1) * H], [x0, y0] = at(e), shape = Number($("a-shape").value);
  $("shot").onpointermove = m => { let [x, y] = at(m), w = Math.abs(x - x0), h = Math.abs(y - y0); if (shape) { w = Math.max(w, h * shape); w = Math.min(w, x < x0 ? x0 : W - x0, (y < y0 ? y0 : H - y0) * shape); h = w / shape; } rect = w > 60 && h > 60 ? { x: Math.round(x < x0 ? x0 - w : x0), y: Math.round(y < y0 ? y0 - h : y0), w: Math.floor(w / 2) * 2, h: Math.floor(h / 2) * 2 } : null; drawRect(); };
  $("shot").onpointerup = $("shot").onpointercancel = () => $("shot").onpointermove = null;
};
$("a-no").onclick = () => $("area").close(); $("a-yes").onclick = async () => { await set("area", { screen: Number(shotScreen.id.split("-")[1]), ...rect }); await set("source", "area"); planKey = ""; $("area").close(); };

// ---------------------------------------------------------------- the editor's picture
const GL = (() => {
  const c = $("gl"), g = c.getContext("webgl2", { alpha: false, preserveDrawingBuffer: true }); if (!g) return null;
  const vs = `#version 300 es
in vec2 p; out vec2 q; uniform vec4 box; void main() { q = p; vec2 s = box.xy + p * box.zw; gl_Position = vec4(s.x * 2. - 1., 1. - s.y * 2., 0, 1); }`;
  const fs = `#version 300 es
precision highp float; precision highp sampler2D; in vec2 q; out vec4 o; uniform sampler2D pic, lut, under; uniform vec4 crop; uniform vec2 px, texel; uniform float feather, corner, graded, vig, sharp, edge, flip; uniform int cut, half_; uniform float dim;
vec3 grab(vec2 t) { if (half_ == 1) t.y *= .5; return texture(pic, t).rgb; }
vec3 color(vec3 c) { float n = 33.; c = clamp(c, 0., 1.); float b = c.b * (n - 1.), z = floor(b), f = b - z; vec2 u = vec2((c.r * (n - 1.) + .5) / (n * n), (c.g * (n - 1.) + .5) / n); return mix(texture(lut, u + vec2(z / n, 0)).rgb, texture(lut, u + vec2(min(z + 1., n - 1.) / n, 0)).rgb, f); }
void main() {
  vec2 k = vec2(flip > .5 ? 1. - q.x : q.x, q.y), t = crop.xy + k * crop.zw; vec3 c = grab(t);
  if (sharp > 0.) { vec3 s = (grab(t + vec2(texel.x, 0)) + grab(t - vec2(texel.x, 0)) + grab(t + vec2(0, texel.y)) + grab(t - vec2(0, texel.y))) * .25; c += (c - s) * sharp * 2.2; }
  if (graded > .5) c = color(c); c *= dim;
  if (vig > 0.) { vec2 d = (q - .5) * px; float a = length(d) / length(px * .5) * vig; c *= pow(cos(a), 4.); }
  float alpha = 1.;
  if (cut > 0) { float m = texture(pic, vec2(t.x, .5 + clamp(t.y, .002, .998) * .5)).r; m = clamp((m - (128. + 70. * edge) / 255.) * (1.25 + abs(edge)) + .5, 0., 1.); if (cut == 1) alpha = m; else c = mix(texture(under, cut == 2 ? vec2(t.x, t.y) : q).rgb * (cut == 2 ? 1. : 1.), c, m); }
  vec2 d = abs((q - .5) * px) - px * .5 + corner; float r = length(max(d, 0.)) + min(max(d.x, d.y), 0.) - corner; alpha *= feather > 0. ? .55 * (1. - smoothstep(-2. * feather, 0., r)) : corner > 0. ? clamp(.5 - r, 0., 1.) : 1.;
  o = vec4(c, alpha);
}`;
  const prog = g.createProgram(); for (const [k, s] of [[g.VERTEX_SHADER, vs], [g.FRAGMENT_SHADER, fs]]) { const h = g.createShader(k); g.shaderSource(h, s); g.compileShader(h); if (!g.getShaderParameter(h, g.COMPILE_STATUS)) console.error(g.getShaderInfoLog(h)); g.attachShader(prog, h); } g.linkProgram(prog); g.useProgram(prog);
  g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer()); g.bufferData(g.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), g.STATIC_DRAW); g.enableVertexAttribArray(0); g.bindAttribLocation(prog, 0, "p"); const slot = g.getAttribLocation(prog, "p"); g.enableVertexAttribArray(slot); g.vertexAttribPointer(slot, 2, g.FLOAT, false, 0, 0);
  g.enable(g.BLEND); g.blendFuncSeparate(g.SRC_ALPHA, g.ONE_MINUS_SRC_ALPHA, g.ONE, g.ONE); const u = {}, at = n => u[n] ??= g.getUniformLocation(prog, n), tex = {};
  const bind = (name, unit) => { g.activeTexture(g.TEXTURE0 + unit); if (!tex[name]) { tex[name] = g.createTexture(); g.bindTexture(g.TEXTURE_2D, tex[name]); for (const [k, v] of [[g.TEXTURE_MIN_FILTER, g.LINEAR], [g.TEXTURE_MAG_FILTER, g.LINEAR], [g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE], [g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE]]) g.texParameteri(g.TEXTURE_2D, k, v); } else g.bindTexture(g.TEXTURE_2D, tex[name]); };
  g.uniform1i(at("pic"), 0); g.uniform1i(at("lut"), 1); g.uniform1i(at("under"), 2);
  bind("shade", 0); g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, 1, 1, 0, g.RGBA, g.UNSIGNED_BYTE, new Uint8Array([255, 255, 255, 255]));
  return {
    size(w, h) { if (c.width !== w || c.height !== h) { c.width = w; c.height = h; } g.viewport(0, 0, w, h); g.clearColor(.04, .045, .055, 1); g.clear(g.COLOR_BUFFER_BIT); },
    load(name, source) { bind(name, 0); g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, source); },
    table(name, data) { bind(name, 1); const n = 33, x = new Uint8Array(n * n * n * 3); for (let b = 0; b < n; b++) for (let y = 0; y < n; y++) x.set(data.subarray((b * n + y) * n * 3, (b * n + y + 1) * n * 3), (y * n + b) * n * 3); g.pixelStorei(g.UNPACK_ALIGNMENT, 1); g.texImage2D(g.TEXTURE_2D, 0, g.RGB, n * n, n, 0, g.RGB, g.UNSIGNED_BYTE, x); },
    draw(name, x) { bind(x.lut || name, 1); bind(x.under || name, 2); bind(name, 0); const w = c.width, h = c.height, b = x.box;
      g.uniform4f(at("box"), b[0], b[1], b[2], b[3]); g.uniform4f(at("crop"), ...x.crop); g.uniform2f(at("px"), b[2] * w, b[3] * h); g.uniform2f(at("texel"), x.crop[2] / (b[2] * w), x.crop[3] / (b[3] * h));
      for (const [k, v] of [["feather", (x.feather || 0) * w], ["corner", (x.corner || 0) * w], ["graded", x.lut ? 1 : 0], ["vig", x.vig || 0], ["sharp", x.sharp || 0], ["edge", x.edge || 0], ["flip", x.flip ? 1 : 0], ["dim", x.dim ?? 1]]) g.uniform1f(at(k), v); g.uniform1i(at("cut"), x.cut || 0); g.uniform1i(at("half_"), x.half ? 1 : 0); g.drawArrays(g.TRIANGLE_STRIP, 0, 4); }
  };
})();

// ---------------------------------------------------------------- smooth zooms: the same rules as zoom.py
const Z = {
  line(parts) { let at = 0; return parts.map(p => { const o = { ...p, out: at }; at += (p.b - p.a) / p.speed; o.end = at; return o; }); },
  place(parts, t) { for (const p of parts) { if (t < p.a) return p.out; if (t < p.b) return p.out + (t - p.a) / p.speed; } return parts.at(-1).end; },
  moves(zooms, parts) {
    const spots = zooms.map(z => [this.place(parts, z.a), this.place(parts, z.b), z]).filter(s => s[1] - s[0] > .4); if (!spots.length) return { steps: [], from: [.5, .5] };
    const steps = []; let { x, y } = spots[0][2], now = null; const from = [x, y];
    spots.forEach(([a, b, z], k) => { const ease = Math.min(.6, (b - a) / 2.2); if (now === null) steps.push([a, 0, 0, z.x - x, z.y - y], [a, ease, z.s - 1, 0, 0]); else steps.push([a, ease, z.s - now, z.x - x, z.y - y]); x = z.x; y = z.y; now = z.s; if (k + 1 === spots.length || spots[k + 1][0] - b > .9) { steps.push([b - ease, ease, 1 - now, 0, 0]); now = null; } });
    return { steps, from };
  },
  at(plan, t) { let z = 1, [x, y] = plan.from; for (const [a, long, dz, dx, dy] of plan.steps) { let p = long ? clamp((t - a) / long, 0, 1) : t >= a ? 1 : 0; p = p * p * (3 - 2 * p); z += dz * p; x += dx * p; y += dy * p; } const h = .5 / z; return { z, x: clamp(x, h, 1 - h), y: clamp(y, h, 1 - h) }; }
};

// ---------------------------------------------------------------- the editor
const audio = () => P.ctx ||= new AudioContext();
const P = {
  now: null, edit: null, t: 0, playing: false, dirty: true, undo: [], redo: [], media: {}, tables: {}, who: "camera", ear: "mic", picked: 0, boxes: null, loading: "",
  async open(id) {
    this.stop(); await this.flush(); this.loading = id; for (const m of Object.values(this.media)) { m.pause(); m.removeAttribute("src"); m.load(); } this.media = {}; this.gains = {};
    let p; try { p = await (await fetch("/project/" + id)).json(); } catch { return; } if (p.error || this.loading !== id) return;
    this.now = p; this.edit = p.edit; this.t = p.edit.parts[0].a; this.undo = []; this.redo = []; this.boxes = null; this.picked = 0; this.tables = {}; thumbs.clear(); this.song?.el.pause(); this.song = null; $("k-lines").dataset.key = $("z-list").dataset.key = "";
    const s = p.sources, media = (kind, name, tag) => { const m = make(tag, { preload: "auto", playsInline: true, src: `/media/${encodeURIComponent(id)}/${name}` }); if (tag === "video") m.muted = true; m.kind = kind; m.onseeked = m.onloadeddata = () => P.dirty = true; return m; };
    if (s.screen) this.media.screen = media("screen", s.screen.file, "video"); if (s.camera) this.camSource(media);
    this.makeMedia = media; this.tune(); for (const k of ["mic", "phone", "computer"]) if (p.clean[k]) this.ears(k);
    this.who = s.camera ? "camera" : "screen"; this.ear = ["mic", "phone", "computer"].find(k => s[k] && this.on(k)) || "mic"; $("v-empty").hidden = !!GL; if (!GL) $("v-empty").textContent = "This computer can't show the preview, because its graphics are switched off in the browser. Saving still works."; $("o-name").value = p.name; $("zoom").value = 0;
    this.seek(this.t); this.laid(); this.graded("screen"); this.graded("camera"); this.images(); paintInspector(); drawLanes(); paintList();
  },
  camSource(media = this.makeMedia) { const p = this.now, want = this.edit.back.kind !== "keep" && p.cut ? `look.mp4?v=${p.cut.version}` : p.sources.camera.file; if (this.media.camera?.file === want) return; this.media.camera?.pause(); const m = media("camera", want, "video"); m.file = want; m.cut = want.startsWith("look"); this.media.camera = m; if (this.playing) m.play().catch(() => {}); this.place(true); },
  ears(k) { const old = this.media[k]; if (old) { old.pause(); old.removeAttribute("src"); } const m = this.media[k] = this.makeMedia(k, `clean-${k}.flac?v=${this.now.clean[k].version}`, "audio"); this.gains[k] = null; if (this.playing) this.wire(); },
  tune() {               // the background music, which follows the finished video's clock
    const f = this.edit.music.file, about = (this.now.music || {})[f]; if (this.song?.file === (about ? f : undefined)) return; this.song?.el.pause(); this.song = null; if (!about) return;
    const el = make("audio", { preload: "auto", loop: true, src: `/media/${encodeURIComponent(this.now.id)}/${f}` }); this.song = { file: f, el, about, gain: null }; if (this.playing) this.wire();
  },
  sing() {
    const s = this.song; if (!s?.gain) return; const talk = ["mic", "phone"].some(k => this.on(k) && this.now.clean[k]), any = talk || this.on("computer") && this.now.clean.computer, m = this.edit.music, out = Z.place(this.closer() && this.line, this.t), want = out % s.about.seconds, end = this.line.at(-1).end, r = 1 + m.duck * .07;
    if (s.el.readyState > 1 && !s.el.seeking) { const off = Math.abs(s.el.currentTime - want); if (Math.min(off, s.about.seconds - off) > .3) s.el.currentTime = want; } if (s.el.paused) s.el.play().catch(() => {});
    const db = clamp((talk ? -31 : any ? -24 : -16) - s.about.loud, -40, 20) + m.gain - (this.talking ? (1 - 1 / r) * 20 : 0); s.gain.gain.setTargetAtTime(10 ** (db / 20) * clamp(out, 0, 1) * clamp((end - out) / 2.5, 0, 1), P.ctx.currentTime, this.talking ? .08 : .35);
  },
  on(k) { const s = this.edit.sounds[k] || {}; return this.now.sources[k] && !(s.off ?? (k === "phone" && !!this.now.sources.mic)); },
  wire() { const c = audio(); c.resume(); for (const k of ["mic", "phone", "computer"]) { const m = this.media[k]; if (m && !this.gains[k]) { const g = c.createGain(); c.createMediaElementSource(m).connect(g).connect(c.destination); this.gains[k] = g; } if (m && this.playing) m.play().catch(() => {}); } if (this.song && !this.song.gain) { const g = c.createGain(); g.gain.value = 0; c.createMediaElementSource(this.song.el).connect(g).connect(c.destination); this.song.gain = g; } },
  spot(k, t = this.t) { const s = this.now.sources[k]; return s.at + t * (s.pace || 1); },
  part(t = this.t) { return this.edit.parts.findIndex(p => t >= p.a - .001 && t < p.b); },
  seek(t) { this.t = clamp(t, 0, this.now.seconds); this.place(true); this.dirty = true; },
  place(hard) { if (!this.now) return; for (const [k, m] of Object.entries(this.media)) { const at = Math.max(0, this.spot(k)); if (hard || Math.abs(m.currentTime - at) > .1) { if (Math.abs(m.currentTime - at) > .015) m.currentTime = at; } } },
  play() { if (!this.now) return; let k = this.part(); if (k < 0) { k = this.edit.parts.findIndex(p => p.a >= this.t); if (k < 0) k = 0; this.seek(this.edit.parts[k].a); } if (this.t >= this.edit.parts.at(-1).b - .05) { k = 0; this.seek(this.edit.parts[0].a); } this.playing = true; this.wire(); this.mark = performance.now(); this.lead = null; for (const m of Object.values(this.media)) { m.playbackRate = this.edit.parts[k].speed; m.play().catch(() => {}); } $("go").textContent = "Pause"; },
  stop() { this.playing = false; for (const m of Object.values(this.media)) m.pause(); this.song?.el.pause(); $("go").textContent = "Play"; },
  leader() { return this.media.mic || this.media.computer || this.media.phone || this.media.screen || this.media.camera; },
  tick(now) {
    if (!this.playing) return; const k = this.part(), p = this.edit.parts[k], m = this.leader(), dt = Math.min(.1, (now - this.mark) / 1000); this.mark = now;
    if (!p) { const n = this.edit.parts.find(x => x.a >= this.t); if (n) this.seek(n.a); else { this.stop(); this.seek(this.edit.parts.at(-1).b - .02); } return; }
    if (!m.seeking && m.readyState > 2 && !m.ended) { const s = this.now.sources[m.kind], t = (m.currentTime - s.at) / (s.pace || 1); this.t = Math.abs(t - this.t - dt * p.speed) < .15 ? this.t + dt * p.speed + (t - this.t - dt * p.speed) * .2 : t; } else if (m.ended) this.t += dt * p.speed;
    if (this.t >= p.b) { const n = this.edit.parts[k + 1]; if (!n) { this.stop(); this.seek(p.b - .02); return; } if (n.a - p.b > .02) this.seek(n.a); else this.t = Math.max(this.t, n.a); return; }
    for (const [kind, v] of Object.entries(this.media)) { if (v.seeking || v.readyState < 2) continue; const off = v.currentTime - this.spot(kind); if (v !== m && Math.abs(off) > .22) v.currentTime = this.spot(kind) + .05; const rate = p.speed * (v !== m && Math.abs(off) > .025 ? 1 - clamp(off, -.12, .12) : 1); if (Math.abs(v.playbackRate - rate) > .004) v.playbackRate = rate; if (v.paused && !v.ended) v.play().catch(() => {}); }
    this.volume();
  },
  volume() {
    const x = Math.round(this.t * 20), loud = ["mic", "phone"].filter(k => this.on(k) && this.now.clean[k]).some(k => { const v = this.now.clean[k].peaks; return Math.max(v[x] || 0, v[x + 2] || 0, v[x - 4] || 0) > 130; });
    this.talking = loud; this.sing();
    for (const [k, g] of Object.entries(this.gains)) if (g) { const s = this.edit.sounds[k] || {}, down = k === "computer" && loud ? (s.duck || 0) * .16 : 0; g.gain.setTargetAtTime(this.on(k) ? 10 ** (((this.now.levels[k] || 0) + (s.gain || 0) - down) / 20) : 0, P.ctx.currentTime, .06); }
  },
  // Every change goes through here, so it can be undone and is kept on disk.
  change(job, what = "", merge = "") {
    if (!this.now) return; const top = this.undo.at(-1), t = Date.now(); if (!(merge && top?.merge === merge && t - top.t < 900)) this.undo.push({ e: JSON.stringify(this.edit), merge, t }); else top.t = t; if (this.undo.length > 200) this.undo.shift(); this.redo = [];
    job(this.edit); this.changed(what);
  },
  changed(what) { this.waiting = true; this.send(); this.dirty = true; if (!what || /layout/.test(what)) this.laid(); if (!what || /look/.test(what)) { this.graded("screen"); this.graded("camera"); } if (!what || /sound/.test(what)) sounds(); if (!what || /back/.test(what)) this.backed(); if (!what || /music/.test(what)) this.tune(); paintInspector(); drawLanes(); },
  send: later(() => P.flush(), 350), async flush() { if (this.waiting && this.now) { this.waiting = false; await post("/edit", { id: this.now.id, edit: this.edit }); } },
  step(from, to) { const x = this[from].pop(); if (!x) return; this[to].push({ e: JSON.stringify(this.edit) }); this.edit = JSON.parse(x.e); this.changed(""); },
  async laid() { const s = this.now.sources, r = await post("/boxes", { edit: this.edit, screen: s.screen ? s.screen.w / s.screen.h : 0, camera: s.camera ? s.camera.w / s.camera.h : 0 }); if (r && this.now) { this.boxes = r; $("view").style.setProperty("--ratio", r.w / r.h); this.dirty = true; } },
  graded: (() => { const wait = {}; return async function (kind) { const look = JSON.stringify(this.edit.looks[kind] || {}); if (this.tables[kind] === look) return; this.tables[kind] = look; if (wait[kind]) return; wait[kind] = true; await new Promise(r => setTimeout(r, 25)); wait[kind] = false; const d = await post("/table", this.edit.looks[kind] || {}); if (d && GL) { GL.table("lut-" + kind, d); this["has-" + kind] = true; this.dirty = true; } }; })(),
  backed() { const p = this.now; if (!p.sources.camera) return; const want = this.edit.back.kind !== "keep"; if (want && !p.cut && !S.jobs.some(j => j.id === p.id && j.kind === "matte")) this.flush().then(() => post("/matte", { id: p.id, quality: S.prefs.matte })); this.camSource(); this.images(); },
  images() {            // still backgrounds, as pictures the editor can draw
    const paint = (kind, v, name) => { const c = make("canvas", { width: 320, height: 180 }), g = c.getContext("2d"); if (kind === "image" && v) { const i = new Image(); i.onload = () => { this[name + "-shape"] = i.width / i.height; GL?.load(name, i); this.dirty = true; }; i.src = `/media/${encodeURIComponent(this.now.id)}/${v}`; return; } const two = menu.gradients[v]; if (two) { const f = g.createLinearGradient(0, 0, 320, 180); f.addColorStop(0, two[0]); f.addColorStop(1, two[1]); g.fillStyle = f; } else g.fillStyle = /^#\w{6}$/.test(v) ? v : "#101317"; g.fillRect(0, 0, 320, 180); this[name + "-shape"] = 0; GL?.load(name, c); };
    paint(this.edit.backdrop.kind, this.edit.backdrop.value, "drop"); paint(this.edit.back.kind, this.edit.back.value, "behind"); this.dirty = true;
  },
  draw() {
    if (!GL || !this.now || !this.boxes || tab !== "finalize") return; const m = this.media, e = this.edit; if (!this.playing && !this.dirty) return; this.dirty = false;
    const r = $("view").getBoundingClientRect(), wide = Math.min(1280, Math.round(r.width * Math.min(devicePixelRatio, 1.5))), b = this.boxes; GL.size(wide, Math.round(wide * b.h / b.w));
    const k = this.part(), name = this.edit.parts[k]?.layout || e.layout, boxes = b.layouts[name], fill = (x, bx) => { const a = b.w / b.h, w = Math.min(1, a / x), h = Math.min(1, x / a); return [(1 - w) / 2, (1 - h) / 2, w, h]; };
    for (const kind of ["screen", "camera"]) if (m[kind]?.readyState > 1) { try { GL.load(kind, m[kind]); m[kind].seen = true; } catch {} }
    const soft = (kind, ch) => { const c = this["soft" + kind] ||= make("canvas", { width: 40, height: 24 }); const g = c.getContext("2d"), v = m[kind]; g.filter = "blur(1.4px)"; g.drawImage(v, 0, 0, v.videoWidth, v.videoHeight * ch, -1, -1, 42, 26); GL.load("soft-" + kind, c); };
    if (e.backdrop.kind === "blur" && m.screen?.seen) { soft("screen", 1); GL.draw("soft-screen", { box: [0, 0, 1, 1], crop: fill(this.now.sources.screen.w / this.now.sources.screen.h), dim: .72 }); }
    else if (e.backdrop.kind !== "blur") GL.draw("drop", { box: [0, 0, 1, 1], crop: this["drop-shape"] ? fill(this["drop-shape"]) : [0, 0, 1, 1] });
    for (const kind of ["screen", "camera"]) {
      const x = boxes[kind]; if (!x || !m[kind]?.seen) continue; const l = e.looks[kind] || {}, f = (l.strength ?? 100) / 100, back = e.back.kind, cut = kind === "camera" && m.camera.cut && back !== "keep" ? { remove: 1, blur: 2 }[back] || 3 : 0; if (cut === 2) soft("camera", .5);
      const flip = kind === "camera" && e.cam.mirror, crop = [...x.crop]; if (flip) crop[0] = 1 - crop[0] - crop[2];
      if (kind === "screen" && e.zooms.length) { const v = this.closer(); crop[0] = v.x + (crop[0] - .5) / v.z; crop[1] = v.y + (crop[1] - .5) / v.z; crop[2] /= v.z; crop[3] /= v.z; }
      if (x.round && cut !== 1) { const room = Math.min(b.w, b.h) * .03, line = kind === "camera" ? e.cam.border / 100 * Math.min(b.w, b.h) * .02 : 0, big = v => [(x.x - v) / b.w, (x.y - v) / b.h, (x.w + 2 * v) / b.w, (x.h + 2 * v) / b.h]; GL.draw("shade", { box: big(room), crop: [0, 0, 1, 1], corner: (x.round + room) / b.w, feather: room / b.w, dim: 0 }); if (line > .5) GL.draw("shade", { box: big(line), crop: [0, 0, 1, 1], corner: (x.round + line) / b.w }); }
      GL.draw(kind, { box: [x.x / b.w, x.y / b.h, x.w / b.w, x.h / b.h], crop, corner: cut === 1 && e.cam.shape === "wide" ? 0 : x.round / b.w, lut: this["has-" + kind] ? "lut-" + kind : null, vig: (l.vignette || 0) * f * .0095, sharp: (l.sharpen || 0) * f / 100, edge: e.back.edge / 100, flip, cut, half: kind === "camera" && m.camera.cut, under: cut === 2 ? "soft-camera" : cut === 3 ? "behind" : null });
    }
    grip($("v-grip"), name === "corner" && boxes.camera, b); this.texts(); this.logo(); this.said();
  },
  closer(t = this.t) { const key = JSON.stringify([this.edit.zooms, this.edit.parts]); if (this.zoomKey !== key) { this.zoomKey = key; this.line = Z.line(this.edit.parts); this.zoomPlan = Z.moves(this.edit.zooms, this.line); } return Z.at(this.zoomPlan, Z.place(this.line, t)); },
  logo() {
    const m = S.prefs.brand.logo, i = $("v-logo"), on = m.file && this.edit.brand.logo; i.hidden = !on; if (!on) return; if (i.dataset.file !== m.file) { i.dataset.file = m.file; i.onload = () => this.dirty = true; i.src = "/brand/" + m.file; }
    const w = $("view").clientWidth, h = $("view").clientHeight, s = Math.min(w, h), f = m.size / 100 * s / Math.sqrt(Math.max(1, i.naturalWidth * i.naturalHeight)), [up, side] = m.place.split("-"); i.style.cssText = `width:${i.naturalWidth * f}px;${up}:${s * .04}px;${side}:${s * .04}px;opacity:${m.opacity / 100}`;
  },
  said() {              // the caption at the playhead
    const c = this.edit.captions, box = $("v-caps"), kept = w => { const m = (w[1] + w[2]) / 2; return this.edit.parts.some(p => m >= p.a && m < p.b); }; let now = null;
    if (c.on) for (let k = 0; k < c.lines.length; k++) { const l = c.lines[k].words; if (l[0][1] > this.t + .01) break; const next = c.lines[k + 1]?.words[0][1] ?? 1e9; if (this.t < Math.min(next, Math.max(l.at(-1)[2] + .25, l[0][1] + .6))) now = [k, l.filter(kept)]; }
    const lit = now && c.style === "pop" ? now[1].findLastIndex(w => w[1] <= this.t + .01) : -1, h = $("view").clientHeight, w = $("view").clientWidth, key = JSON.stringify([now, lit, c.style, c.size, c.place, c.caps, h]); if (key === this.saidKey) return; this.saidKey = key;
    box.hidden = !now?.[1].length; all("#k-lines .now").forEach(e => e.classList.remove("now")); if (now) $("k-lines").children[now[0]]?.classList.add("now"); if (box.hidden) return;
    const f = c.size / 100 * Math.min(w, h) * 1.25, text = make("span"); now[1].forEach((q, k) => text.append(...(k ? [" "] : []), make(k === lit ? "b" : "span", { textContent: q[0] }))); box.replaceChildren(text); const edge = h * (h > w * 1.2 ? .16 : .07);
    Object.assign(box.style, { fontSize: f + "px", textTransform: c.caps ? "uppercase" : "", top: c.place === "top" ? edge + "px" : c.place === "middle" ? "50%" : "", bottom: c.place === "bottom" ? edge + "px" : "", transform: `translateX(-50%)${c.place === "middle" ? " translateY(-50%)" : ""}` }); Object.assign(text.style, c.style === "box" ? { background: "#0e0e14d0", boxShadow: `0 0 0 ${f * .3}px #0e0e14d0` } : { textShadow: "0 0 3px #000, 0 0 3px #000, 0 1px 4px #000", webkitTextStroke: `${f * .15}px #000`, paintOrder: "stroke fill" });
  },
  texts() { const out = this.edit.texts.filter(x => this.t >= x.a && this.t < x.b), key = JSON.stringify(out) + $("view").clientWidth; if (key === this.textKey) return; this.textKey = key; const w = $("view").clientWidth, h = $("view").clientHeight, s = Math.min(w, h);
    $("v-texts").replaceChildren(...out.map(x => { const f = x.size / 100 * s * 1.25, e = make("div", { textContent: x.text }); Object.assign(e.style, { position: "absolute", whiteSpace: "pre-line", fontWeight: 600, fontSize: f + "px", lineHeight: 1.28, padding: `${f * .25}px ${f * .5}px`, maxWidth: w * .84 + f + "px", width: "max-content", textAlign: x.place === "corner" ? "left" : "center", pointerEvents: "none", background: x.style === "shadow" ? "" : "#0e1014d7", borderRadius: x.style === "box" ? f * .3 + "px" : 0, borderLeft: x.style === "bar" ? `${f * .16}px solid #ffb224` : "", textShadow: x.style === "shadow" ? "0 1px 3px #000, 0 0 2px #000" : "" }); const edge = s * .06; if (x.place === "corner") e.style.left = edge + "px"; else { e.style.left = "50%"; e.style.transform = "translateX(-50%)"; } if (x.place === "top") e.style.top = edge + "px"; else if (x.place === "middle") { e.style.top = "50%"; e.style.transform += " translateY(-50%)"; } else e.style.bottom = edge + "px"; return e; })); }
};
dragging($("v-grip"), $("view"), () => P.edit, what => { if (what === "start") P.undo.push({ e: JSON.stringify(P.edit), t: 0 }); else if (what === "move") { P.laid(); } else { P.redo = []; P.changed("layout"); } });
const chainKeys = s => { const { duck, gain, off, preset, ...x } = s || {}; return JSON.stringify(Object.entries(x).filter(([, v]) => v).sort()); };
const sounds = later(async () => { if (!P.now) return; const need = ["mic", "phone", "computer"].some(k => P.now.clean[k] && chainKeys(P.edit.sounds[k]) !== chainKeys(P.now.clean[k].key)); if (need) { await P.flush(); await post("/clean", { id: P.now.id }); } }, 500);
async function refresh() {           // the program finished something for the open recording
  if (!P.now) return; const id = P.now.id, p = await (await fetch("/project/" + id)).json(); if (p.error || P.now?.id !== id) return; const old = P.now; P.now = { ...p, edit: null };
  for (const k of ["mic", "phone", "computer"]) if (p.clean[k] && p.clean[k].version !== old.clean[k]?.version) { P.ears(k); P.place(true); } if (p.sources.camera) P.camSource(); P.dirty = true; if (p.heard && p.heard.version !== old.heard?.version) { P.change(e => Object.assign(e.captions, { on: true, lines: p.heard.lines }), "text"); return; } paintInspector(); drawLanes();
}

// ---- the timeline
const lanes = { px: 1 };
function drawLanes() {
  if (!P.now || tab !== "finalize") return; const c = $("tl"), home = $("lanes"), d = devicePixelRatio, fit = (home.clientWidth - 24) / P.now.seconds; lanes.px = fit * (Math.max(1, 90 / fit)) ** (Number($("zoom").value) / 100);
  const w = Math.max(home.clientWidth, Math.min(32000 / d, P.now.seconds * lanes.px + 24)), h = 142; if (c.width !== Math.round(w * d)) { c.width = Math.round(w * d); c.style.width = w + "px"; } c.height = h * d; const g = c.getContext("2d", { willReadFrequently: true }); g.scale(d, d); g.font = "11px Segoe UI, system-ui"; const x = t => 12 + t * lanes.px;
  const step = [.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find(s => s * lanes.px > 62) || 1200; g.fillStyle = "#8b939d"; for (let t = 0; t <= P.now.seconds; t += step) { g.fillRect(x(t), 0, 1, 5); g.fillText(mmss(t, step < 1), x(t) + 4, 11); }
  const color = { corner: "#3d5c86", screen: "#33506f", camera: "#80591a", side: "#5a4a86" }; g.fillStyle = "#1c1f23"; g.fillRect(x(0), 18, P.now.seconds * lanes.px, 34);
  P.edit.parts.forEach((p, k) => { g.fillStyle = color[p.layout || P.edit.layout]; g.beginPath(); g.roundRect(x(p.a) + .5, 18, Math.max(1, (p.b - p.a) * lanes.px - 1), 34, 4); g.fill(); if (k === P.picked) { g.strokeStyle = "#ffb224"; g.lineWidth = 2; g.stroke(); } const say = [p.layout && LAYOUTS.find(l => l[0] === p.layout)[1], p.speed !== 1 && p.speed + "x"].filter(Boolean).join(", "); if (say && (p.b - p.a) * lanes.px > 60) { g.save(); g.clip(); g.fillStyle = "#fff"; g.fillText(say, x(p.a) + 8, 39); g.restore(); } });
  let y = 58; for (const [k, col] of [["mic", "#59c98a"], ["phone", "#ffb224"], ["computer", "#a58bff"]]) { const s = P.now.clean[k]; if (!s) continue; if (k === "phone" && P.now.sources.mic && !P.on(k)) continue; const tall = 36, n = s.peaks.length, every = Math.max(1, Math.floor(1 / (lanes.px * .05))); g.fillStyle = "#1a1d20"; g.fillRect(x(0), y, P.now.seconds * lanes.px, tall); for (let i = 0; i < n; i += every) { let v = 0; for (let j = i; j < Math.min(n, i + every); j++) v = Math.max(v, s.peaks[j]); const t = i * .05, on = P.on(k) && P.edit.parts.some(p => t >= p.a - .03 && t < p.b), a = Math.max(1, ((v / 255) ** 2) * tall); g.fillStyle = on ? col : "#454b53"; g.fillRect(x(t), y + (tall - a) / 2, Math.max(1, every * .05 * lanes.px - .4), a); } y += tall + 4; }
  g.fillStyle = "#fff"; for (const m of P.edit.marks) { g.beginPath(); g.moveTo(x(m) - 5, 13); g.lineTo(x(m) + 5, 13); g.lineTo(x(m), 20); g.fill(); } for (const s of P.edit.texts) { g.fillStyle = "#ffffffb0"; g.fillRect(x(s.a), 53, (s.b - s.a) * lanes.px, 3); }
  for (const z of P.edit.zooms) { g.fillStyle = "#5fd4c4"; g.beginPath(); g.roundRect(x(z.a), 45, Math.max(3, (z.b - z.a) * lanes.px), 5, 2); g.fill(); } if (P.edit.captions.on) { g.fillStyle = "#ffffff55"; for (const l of P.edit.captions.lines) g.fillRect(x(l.words[0][1]), 55, Math.max(1, (l.words.at(-1)[2] - l.words[0][1]) * lanes.px - 1), 2); }
  lanes.base = g.getImageData(0, 0, c.width, c.height); lanes.at = -1; head();
}
function head() { if (!lanes.base || !P.now) return; const c = $("tl"), g = c.getContext("2d", { willReadFrequently: true }), d = devicePixelRatio, x = 12 + P.t * lanes.px; if (lanes.at === x) return; const strip = v => g.putImageData(lanes.base, 0, 0, Math.max(0, Math.floor((v - 4) * d)), 0, Math.ceil(9 * d), c.height); if (lanes.at >= 0) strip(lanes.at); lanes.at = x; g.fillStyle = "#ff4b4b"; g.fillRect(x - 1, 0, 2, 142); g.fillRect(x - 4, 0, 8, 6); const h = $("lanes"); if (P.playing && (x < h.scrollLeft + 10 || x > h.scrollLeft + h.clientWidth - 30)) h.scrollLeft = x - 60; }
$("zoom").oninput = () => { drawLanes(); $("lanes").scrollLeft = 12 + P.t * lanes.px - $("lanes").clientWidth / 2; };
$("lanes").addEventListener("wheel", e => { if (e.ctrlKey) { e.preventDefault(); $("zoom").value = Number($("zoom").value) - Math.sign(e.deltaY) * 6; $("zoom").oninput(); } else if (!e.shiftKey) { e.preventDefault(); $("lanes").scrollLeft += e.deltaY; } }, { passive: false });
const edgeAt = e => { const x = e.offsetX, y = e.offsetY; if (y < 16 || y > 54) return null; for (const [k, p] of P.edit.parts.entries()) for (const side of ["a", "b"]) if (Math.abs(12 + p[side] * lanes.px - x) < 6) return [k, side]; return null; };
$("tl").onpointermove = e => { if (P.now && !e.buttons) $("tl").style.cursor = edgeAt(e) ? "ew-resize" : ""; };
$("tl").onpointerdown = e => {
  if (!P.now) return; const c = $("tl"); c.setPointerCapture(e.pointerId); const edge = edgeAt(e), at = m => clamp((m.offsetX - 12) / lanes.px, 0, P.now.seconds);
  if (edge) { const [k, side] = edge, parts = P.edit.parts; P.stop(); P.undo.push({ e: JSON.stringify(P.edit), t: 0 }); P.redo = []; P.picked = k;
    c.onpointermove = m => { const p = parts[k]; let t = at(m); for (const x of P.edit.marks) if (Math.abs(x - t) * lanes.px < 6) t = x; p[side] = side === "a" ? clamp(t, k ? parts[k - 1].b : 0, p.b - .1) : clamp(t, p.a + .1, k < parts.length - 1 ? parts[k + 1].a : P.now.seconds); P.seek(side === "a" ? p.a : p.b - .02); drawLanes(); };
    c.onpointerup = () => { c.onpointermove = hover; c.onpointerup = null; P.changed("parts"); };
  } else { const go = m => { P.seek(at(m)); const k = P.part(); if (k >= 0 && k !== P.picked) { P.picked = k; drawLanes(); paintParts(); } }; const was = P.playing; P.stop(); go(e); c.onpointermove = go; c.onpointerup = () => { c.onpointermove = hover; c.onpointerup = null; if (was) P.play(); }; }
};
const hover = $("tl").onpointermove;
$("go").onclick = () => P.playing ? P.stop() : P.play();
$("split").onclick = () => { const k = P.part(); if (k < 0) return toast("Put the red line inside a part first."); const p = P.edit.parts[k]; if (P.t - p.a < .1 || p.b - P.t < .1) return; P.change(e => { e.parts.splice(k, 1, { ...p, b: P.t }, { ...p, a: P.t }); }, "parts"); P.picked = k + 1; drawLanes(); };
$("cut").onclick = () => { if (!P.now) return; if (P.edit.parts.length < 2) return toast("That's the only part left. Split it first, or drag its ends."); P.change(e => e.parts.splice(P.picked, 1), "parts"); P.picked = clamp(P.picked, 0, P.edit.parts.length - 1); drawLanes(); paintParts(); };
$("undo").onclick = () => P.step("undo", "redo"); $("redo").onclick = () => P.step("redo", "undo");
$("silence").onclick = async () => { if (!P.now) return; await P.flush(); const r = await post("/quiet", { id: P.now.id }); if (!r) return; const before = P.edit.parts.reduce((n, p) => n + p.b - p.a, 0), after = r.reduce((n, p) => n + p.b - p.a, 0); if (before - after < .1) return toast("There are no long silences to remove."); P.change(e => e.parts = r, "parts"); P.picked = 0; toast(`Removed ${mmss(before - after, true)} of silence. Undo brings it back.`); };
$("p-speed").onchange = e => { P.change(x => x.parts[P.picked].speed = Number(e.target.value), "parts"); e.target.blur(); }; $("p-layout").onchange = e => { P.change(x => x.parts[P.picked].layout = e.target.value || null, "parts"); e.target.blur(); };
function paintParts() { const p = P.edit?.parts[P.picked]; options($("p-layout"), [["", "Usual layout"], ...LAYOUTS], p?.layout || ""); if (p) $("p-speed").value = p.speed; for (const id of ["go", "split", "cut", "silence", "p-speed", "p-layout"]) $(id).disabled = !p; $("undo").disabled = !P.undo.length; $("redo").disabled = !P.redo.length; }
addEventListener("keydown", e => { if (tab !== "finalize" || !P.now || document.querySelector("dialog[open]") || e.target.matches("input:not([type=range]):not([type=checkbox]), textarea, select")) return; const ctrl = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  const act = ctrl && k === "z" ? $(e.shiftKey ? "redo" : "undo") : ctrl && k === "y" ? $("redo") : ctrl ? null : k === " " && e.target.tagName !== "BUTTON" ? $("go") : k === "s" ? $("split") : ["delete", "backspace"].includes(k) ? $("cut") : null;
  if (act) { e.preventDefault(); act.click(); } else if (!ctrl && k.startsWith("arrow") && e.target.type !== "range" && (k.endsWith("left") || k.endsWith("right"))) { e.preventDefault(); P.stop(); P.seek(P.t + (k.endsWith("left") ? -1 : 1) * (e.shiftKey ? 1 : 1 / 30)); } });

// ---- the right side
const PAGES = [["layout", "Layout"], ["color", "Color"], ["sound", "Sound"], ["zoom", "Zoom"], ["text", "Text"], ["brand", "Brand"], ["save", "Save"]]; let page = "layout";
$("itabs").replaceChildren(...PAGES.map(([id, name]) => make("button", { textContent: name, role: "tab", "data-p": id, onclick: () => { page = id; paintInspector(); } })));
const LOOK = { exposure: "Brightness", contrast: "Contrast", highlights: "Highlights", shadows: "Shadows", warmth: "Warmth", tint: "Tint", saturation: "Saturation", vibrance: "Vibrance", fade: "Faded film", split: "Color toning", mono: "Black and white", sharpen: "Sharpen", smooth: "Smooth grain", vignette: "Dark corners" };
const VOICE = { noise: ["Noise removal", "%"], gate: ["Quiet the gaps", "%"], rumble: ["Cut rumble", " Hz"], warmth: ["Warmth", " dB"], mud: ["Boxiness", " dB"], presence: ["Clarity", " dB"], air: ["Air", " dB"], deess: ["Soften S's", "%"], compress: ["Even out", "%"], even: ["Match quiet parts", "%"], duck: ["Lower when I talk", "%"] };
function tint(box, now, choose, wantImage) {        // colors, blends and your own picture
  const list = [["#101317"], ["#f2f2f0"], ["#1f3b57"], ["#00b140"], ...Object.keys(menu.gradients).map(k => [k])], key = "x" + wantImage; if (box.dataset.key !== key) { box.dataset.key = key; box.replaceChildren(...list.map(([v]) => { const b = make("button", { "data-v": v, title: v }); b.style.background = menu.gradients[v] ? `linear-gradient(135deg, ${menu.gradients[v]})` : v; return b; }), make("input", { type: "color", "aria-label": "Any color" })); }
  box.onclick = e => { const b = e.target.closest("button"); if (b) choose(b.dataset.v); }; box.lastChild.onchange = e => choose(e.target.value); all("button", box).forEach(b => b.setAttribute("aria-pressed", b.dataset.v === now));
}
async function picture(then) { const f = make("input", { type: "file", accept: "image/*" }); f.onchange = async () => { const r = f.files[0] && await post(`/upload?id=${encodeURIComponent(P.now.id)}`, null, f.files[0]); if (r?.file) then(r.file); }; f.click(); }
const thumbs = { made: {}, clear() { this.made = {}; this.key = ""; },
  async paint() {
    const kind = P.who, m = P.media[kind]; if (!m || page !== "color") return; const list = menu.looks.filter(l => P.now.imported || l.for === "any" || l.for === kind), key = P.now.id + kind; const box = $("c-looks"); const now = (P.edit.looks[kind] || {}).preset || "none";
    if (this.key !== key) { this.key = key; box.replaceChildren(...list.map(l => make("button", { "data-v": l.id }, make("canvas", { width: 96, height: 60 }), l.name))); this.drawn = false; }
    all("button", box).forEach(b => b.setAttribute("aria-pressed", b.dataset.v === now)); box.onclick = e => { const b = e.target.closest("button"); if (b) P.change(x => x.looks[kind] = { ...menu.looks.find(l => l.id === b.dataset.v).set, preset: b.dataset.v, strength: 100 }, "look"); };
    if (this.drawn || m.readyState < 2) return; this.drawn = true; const c = make("canvas", { width: 96, height: 60 }), g = c.getContext("2d", { willReadFrequently: true }), vh = m.videoHeight * (m.cut ? .5 : 1), s = Math.max(96 / m.videoWidth, 60 / vh); g.drawImage(m, 0, 0, m.videoWidth, vh, (96 - m.videoWidth * s) / 2, (60 - vh * s) / 2, m.videoWidth * s, vh * s); const src = g.getImageData(0, 0, 96, 60).data;
    for (const l of list) { const t = this.made[l.id] ||= await post("/table", l.set); if (!t || this.key !== key) return; const o = new ImageData(96, 60); for (let i = 0; i < src.length; i += 4) { const a = (Math.round(src[i + 2] / 255 * 32) * 33 + Math.round(src[i + 1] / 255 * 32)) * 33 + Math.round(src[i] / 255 * 32); for (let q = 0; q < 3; q++) o.data[i + q] = clamp(src[i + q] + t[a * 3 + q] - Math.round([a % 33, Math.floor(a / 33) % 33, Math.floor(a / 1089)][q] * 255 / 32), 0, 255); o.data[i + 3] = 255; } box.querySelector(`[data-v="${l.id}"] canvas`)?.getContext("2d").putImageData(o, 0, 0); }
  } };
function jobBox(box, job) {
  const key = JSON.stringify(job || 0);
  if (box.dataset.key !== key) { box.dataset.key = key; box.replaceChildren(...(job ? [make("div", { className: "job" }, make("p", { textContent: job.state === "working" ? `Saving: ${Math.round(job.part * 100)}%` : job.state === "done" ? "Saved: " + job.note.split(/[\\/]/).pop() : job.state === "cancelled" ? "Cancelled." : job.note }), ...(job.state === "working" ? [make("div", { className: "bar" }, Object.assign(make("i"), { style: `width:${job.part * 100}%` })), make("button", { textContent: "Cancel", onclick: () => post("/cancel", { id: job.id, kind: "export" }), style: "margin-top:9px" })] : job.state === "done" ? [make("button", { textContent: "Show in folder", onclick: () => post("/show", { id: job.id }), style: "margin-top:9px" })] : []))] : [])); }
}
function paintInspector() {
  all("#itabs button").forEach(b => b.setAttribute("aria-selected", b.dataset.p === page)); for (const [id] of PAGES) $("i-" + id).hidden = id !== page || !P.now; if (!P.now) return; const e = P.edit, s = P.now.sources, change = (job, what, m) => P.change(job, what, m); paintParts();
  if (page === "layout") {
    pick($("e-shape"), s.screen ? SHAPES : SHAPES.slice(0, 4), e.shape, v => change(x => x.shape = v, "layout")); pick($("e-layout"), s.camera && s.screen ? LAYOUTS : LAYOUTS.filter(l => l[0] === (s.camera ? "camera" : "screen")), s.camera && s.screen ? e.layout : s.camera ? "camera" : "screen", v => change(x => x.layout = v, "layout"));
    $("e-fit").parentNode.hidden = !s.screen; $("e-fit").value = e.fit; $("e-fit").onchange = v => change(x => x.fit = v.target.value, "layout"); $("e-focus").hidden = e.fit !== "fill" || !s.screen;
    slide($("e-focus"), "x", "Left or right", 0, 100, 1, e.focus[0] * 100, v => change(x => x.focus[0] = v / 100, "layout", "fx"), "%").usual = 50; slide($("e-focus"), "y", "Up or down", 0, 100, 1, e.focus[1] * 100, v => change(x => x.focus[1] = v / 100, "layout", "fy"), "%").usual = 50;
    slide($("e-frame"), "pad", "Space around", 0, 15, .5, e.pad, v => change(x => x.pad = v, "layout", "pad"), "%"); slide($("e-frame"), "round", "Round corners", 0, 100, 1, e.round, v => change(x => x.round = v, "layout", "round"), "%");
    pick($("e-drop"), [["blur", "Blurred screen"], ["color", "Color"], ["image", "My picture…"]], e.backdrop.kind === "gradient" ? "color" : e.backdrop.kind, v => v === "image" ? picture(f => change(x => x.backdrop = { kind: "image", value: f }, "back")) : change(x => x.backdrop = v === "blur" ? { kind: "blur", value: "" } : { kind: "gradient", value: "slate" }, "back")); $("e-dropset").hidden = !["color", "gradient"].includes(e.backdrop.kind); tint($("e-dropset"), e.backdrop.value, v => change(x => x.backdrop = { kind: menu.gradients[v] ? "gradient" : "color", value: v }, "back"));
    $("e-camera").hidden = $("e-backs").hidden = !s.camera;
    if (s.camera) {
      pick($("e-camshape"), CAMS, e.cam.shape, v => change(x => x.cam.shape = v, "layout")); slide($("e-cam"), "size", "Size", 10, 100, 1, Math.round(e.cam.size * 100), v => change(x => x.cam.size = v / 100, "layout", "size"), "%").usual = 34; slide($("e-cam"), "zoom", "Zoom in", 100, 400, 5, Math.round(e.cam.zoom * 100), v => change(x => x.cam.zoom = v / 100, "layout", "zoom"), "%").usual = 100;
      slide($("e-cam"), "cx", "Left or right", 0, 100, 1, Math.round(e.cam.cx * 100), v => change(x => x.cam.cx = v / 100, "layout", "cx"), "%").usual = 50; slide($("e-cam"), "cy", "Up or down", 0, 100, 1, Math.round(e.cam.cy * 100), v => change(x => x.cam.cy = v / 100, "layout", "cy"), "%").usual = 50; slide($("e-cam"), "border", "White edge", 0, 100, 5, e.cam.border, v => change(x => x.cam.border = v, "layout", "border"), "%");
      $("e-mirror").checked = e.cam.mirror; $("e-mirror").onchange = v => change(x => x.cam.mirror = v.target.checked, "layout");
      pick($("e-back"), [["keep", "Keep"], ["blur", "Blur"], ["remove", "Remove"], ["color", "Color"], ["image", "My picture…"]], e.back.kind, v => v === "image" ? picture(f => change(x => Object.assign(x.back, { kind: "image", value: f }), "back")) : change(x => Object.assign(x.back, { kind: v, value: v === "color" && !/^#|^[a-z]+$/.test(x.back.value) ? "#1f3b57" : x.back.value }), "back"));
      const cut = e.back.kind !== "keep", job = S.jobs.find(j => j.id === P.now.id && j.kind === "matte"); $("e-backset").hidden = e.back.kind !== "color"; tint($("e-backset"), e.back.value, v => change(x => x.back.value = v, "back")); $("e-edge").hidden = $("e-matte").hidden = !cut; slide($("e-edge"), "edge", "Trim the edge", -100, 100, 5, e.back.edge, v => change(x => x.back.edge = v, "layout", "edge"));
      if (document.activeElement !== $("e-quality")) $("e-quality").value = P.now.cut?.quality || S.prefs.matte; $("e-again").textContent = job?.state === "working" ? "Cancel" : job?.state === "failed" || !P.now.cut ? "Try again" : "Redo"; $("e-mattenote").textContent = !cut ? "" : job?.state === "working" ? `Finding the person: ${Math.round(job.part * 100)}%. You can keep editing.` : job?.state === "failed" ? job.note : P.now.cut ? "" : "The background hasn't been found yet.";
    }
  }
  if (page === "color") {
    const both = s.screen && s.camera; pick($("c-who"), [...(s.camera ? [["camera", "Camera"]] : []), ...(s.screen ? [["screen", "Screen"]] : [])], P.who, v => { P.who = v; paintInspector(); }); $("c-who").hidden = !both; const l = e.looks[P.who] ||= {}, on = (k, v) => change(x => { (x.looks[P.who] ||= {})[k] = v; }, "look", "look" + k);
    slide($("c-strength"), "strength", "Strength", 0, 100, 1, l.strength ?? 100, v => on("strength", v), "%").usual = 100; for (const [k, name] of Object.entries(LOOK)) slide($("c-slides"), k, name, ...menu.look[k], 1, l[k] || 0, v => on(k, v));
    $("c-auto").onclick = async () => { $("c-auto").disabled = true; const who = P.who, r = await post("/auto", { id: P.now.id, kind: who }); $("c-auto").disabled = false; if (r) change(x => x.looks[who] = { ...x.looks[who], preset: "", strength: 100, ...r }, "look"); }; $("c-reset").onclick = () => change(x => x.looks[P.who] = {}, "look"); thumbs.paint();
  }
  $("view").classList.toggle("aim", page === "zoom" && !!s.screen); if (page === "zoom") paintZooms(); if (page === "brand") paintBrand(); if (page === "text") paintCaptions();
  if (page === "sound") {
    paintMusic();
    const names = { mic: "Microphone", computer: "Computer", phone: P.now.imported ? "Clip's sound" : "Camera's mic" }, have = Object.keys(names).filter(k => P.now.clean[k]); if (!have.includes(P.ear)) P.ear = have[0]; $("i-sound").firstChild.hidden = false; const k = P.ear; if (!k) { $("s-note").textContent = "This recording has no sound."; for (const id of ["s-on", "s-gain", "s-slides", "s-looks"]) $(id).hidden = true; return; } for (const id of ["s-on", "s-gain", "s-slides", "s-looks"]) $(id).hidden = false;
    pick($("s-who"), have.map(x => [x, names[x]]), k, v => { P.ear = v; paintInspector(); }); const v = e.sounds[k] || {}, on = (n, x) => change(y => { (y.sounds[k] ||= {})[n] = x; }, "sound", "sound" + n), kind = k === "computer" ? "computer" : "voice"; $("s-on").checked = P.on(k); $("s-on").onchange = x => on("off", !x.target.checked);
    pick($("s-looks"), menu.voices.filter(x => x.for === "any" || x.for === kind).map(x => [x.id, x.name]), v.preset || "none", id => change(y => { const { off } = y.sounds[k] || {}; y.sounds[k] = { ...menu.voices.find(x => x.id === id).set, preset: id, ...(off !== undefined && { off }) }; }, "sound"));
    slide($("s-gain"), "gain", "Volume", ...menu.voice.gain, .5, v.gain || 0, x => on("gain", x), " dB"); for (const [n, [name, unit]] of Object.entries(VOICE)) slide($("s-slides"), n, name, ...menu.voice[n], n === "rumble" ? 5 : unit === " dB" ? .5 : 1, v[n] || 0, x => on(n, x), unit).hidden = n === "duck" && k !== "computer";
    const job = S.jobs.find(j => j.id === P.now.id && j.kind === "clean"); $("s-note").textContent = job?.state === "working" ? `Cleaning up: ${Math.round(job.part * 100)}%` : job?.state === "failed" ? job.note : "Voices and computer sound are set to a sensible loudness by themselves. Volume adds to that.";
  }
  if (page === "text") {
    if (!$("x-list").contains(document.activeElement) || $("x-list").children.length !== e.texts.length) $("x-list").replaceChildren(...e.texts.map((x, k) => { const area = make("textarea", { rows: 2, value: x.text, maxLength: 200 }), on = (n, v) => change(y => y.texts[k][n] = v, "text", "text" + k + n), sel = (n, list) => { const b = make("select"); options(b, list, x[n]); b.onchange = () => on(n, b.value); return b; }, box = make("div", { className: "text" }, area); area.oninput = () => on("text", area.value);
      box.append(make("div", { className: "pair" }, sel("place", [["bottom", "Bottom"], ["corner", "Lower left"], ["middle", "Middle"], ["top", "Top"]]), sel("style", [["box", "Dark box"], ["shadow", "Outline"], ["bar", "Amber bar"]]))); const r = make("div", { id: "x" + k }); box.append(r); slide(r, "size", "Size", 2, 14, .5, x.size, v => on("size", v), "%"); slide(r, "long", "Stays for", .5, 20, .5, Math.round((x.b - x.a) * 2) / 2, v => on("b", x.a + v), " s");
      box.append(make("div", { className: "row" }, make("button", { textContent: "Go to it", onclick: () => P.seek(x.a) }), make("button", { textContent: "Start here", onclick: () => change(y => { const q = y.texts[k], long = q.b - q.a; q.a = P.t; q.b = P.t + long; }, "text") }), make("button", { className: "bare", textContent: "Remove", onclick: () => { document.activeElement.blur(); change(y => y.texts.splice(k, 1), "text"); } }))); return box; }));
    $("x-fade").checked = e.fade; $("x-fade").onchange = v => change(x => x.fade = v.target.checked, "text");
  }
  if (page === "save") {
    const o = S.prefs.export, long = e.parts.reduce((n, p) => n + (p.b - p.a) / p.speed, 0); for (const k of ["tall", "fps", "quality"]) if (document.activeElement !== $("o-" + k)) $("o-" + k).value = $("o-" + k).dataset.mine || o[k]; const t = Number($("o-tall").value), b = P.boxes, dims = b ? [b.w, b.h].map(v => Math.round(v * t / Math.min(b.w, b.h) / 2) * 2) : [0, 0];
    $("o-size").textContent = `${mmss(long, true)} long` + ($("o-kind").value === "mp4" ? `, ${dims[0]} × ${dims[1]}` : ""); $("o-go").textContent = { mp4: "Save video", srt: "Save subtitles" }[$("o-kind").value] || "Save sound"; for (const k of ["tall", "fps", "quality"]) $("o-" + k).disabled = $("o-kind").value !== "mp4"; $("o-where").textContent = S.prefs.save; const p = S.projects.find(x => x.id === P.now.id); $("o-keep").checked = !!p?.saved;
    $("o-sync").textContent = s.camera ? (s.camera.by === "sound" ? "The camera was lined up by comparing its sound with the recording." : "The camera was lined up by the clock, because there was no matching sound to compare.") : ""; const job = S.jobs.find(j => j.id === P.now.id && j.kind === "export"); $("o-go").disabled = job?.state === "working"; jobBox($("o-jobs"), job);
  }
}
// ---- zooms
const reach = z => `${mmss(z.a, true)} to ${mmss(z.b, true)}`;
function paintZooms() {
  const e = P.edit, has = !!P.now.sources.screen, n = (P.now.spots || []).length; $("z-note").textContent = !has ? "This recording has no screen to zoom in on." : e.zooms.length ? "Put the red line in a zoom and click the picture to aim it. Zooms show as teal bars on the timeline." : n ? `You clicked ${n} time${n > 1 ? "s" : ""} in this recording. The picture can move in smoothly at each one.` : "There were no clicks in this recording, but you can add zooms by hand."; $("z-auto").disabled = !n || !has; $("z-add").disabled = !has; $("z-clear").hidden = !e.zooms.length;
  const list = $("z-list"), key = P.now.id + e.zooms.length; if (list.dataset.key === key && list.contains(document.activeElement)) return; list.dataset.key = key;
  list.replaceChildren(...e.zooms.map((z, k) => { const on = (job, m) => P.change(y => job(y.zooms[k]), "zoom", "zoom" + k + m), box = make("div", { className: "text" }, make("p", { textContent: reach(z) })), r = make("div", { id: "z" + k }), said = box.firstChild, low = () => P.edit.zooms[k - 1]?.b ?? 0, high = () => P.edit.zooms[k + 1]?.a ?? P.now.seconds; box.append(r);
    slide(r, "s", "Closeness", 1.1, 4, .1, z.s, v => on(q => q.s = v, "s"), "x"); slide(r, "a", "Starts", 0, Math.floor(P.now.seconds * 10) / 10, .1, z.a, v => { on(q => { const long = q.b - q.a; q.a = clamp(v, low(), high() - .5); q.b = Math.min(high(), q.a + long); said.textContent = reach(q); }, "a"); }, " s"); slide(r, "long", "Stays for", .5, 30, .1, Math.round((z.b - z.a) * 10) / 10, v => on(q => { q.b = Math.min(high(), q.a + v); said.textContent = reach(q); }, "b"), " s");
    box.append(make("div", { className: "row" }, make("button", { textContent: "Go to it", onclick: () => P.seek(Math.min(z.b - .1, (P.edit.zooms[k].a + P.edit.zooms[k].b) / 2)) }), make("button", { className: "bare", textContent: "Remove", onclick: () => { document.activeElement.blur(); P.change(y => y.zooms.splice(k, 1), "zoom"); } }))); return box; }));
}
$("z-auto").onclick = async () => { await P.flush(); const r = await post("/zooms", { id: P.now.id }); if (r) { P.change(e => e.zooms = r, "zoom"); toast(`Added ${r.length} zoom${r.length > 1 ? "s" : ""}.`); } };
$("z-add").onclick = () => { const next = P.edit.zooms.find(z => z.a > P.t), room = Math.min(P.now.seconds, next ? next.a : 1e9); if (P.edit.zooms.some(z => P.t >= z.a && P.t < z.b)) return toast("There's already a zoom here."); if (room - P.t < .6) return toast("There isn't enough room here. Move the red line back a little."); P.change(e => { e.zooms.push({ a: P.t, b: Math.min(room, P.t + 4), x: .5, y: .5, s: 1.8 }); e.zooms.sort((a, b) => a.a - b.a); }, "zoom"); P.seek(Math.min(room - .1, P.t + 1)); toast("Now click the picture where you want to look."); };
$("z-clear").onclick = () => P.change(e => e.zooms = [], "zoom");
$("gl").onclick = m => {
  if (page !== "zoom" || !P.now || !P.boxes) return; const k = P.edit.zooms.findIndex(z => P.t >= z.a && P.t < z.b); if (k < 0) return toast("Put the red line inside a zoom first, or press Add a zoom here.");
  const b = P.boxes, r = $("gl").getBoundingClientRect(), x = b.layouts[P.edit.parts[P.part()]?.layout || P.edit.layout].screen; if (!x) return; const u = ((m.clientX - r.left) / r.width * b.w - x.x) / x.w, v = ((m.clientY - r.top) / r.height * b.h - x.y) / x.h; if (u < 0 || u > 1 || v < 0 || v > 1) return;
  const c = P.closer(), px = c.x + (x.crop[0] + u * x.crop[2] - .5) / c.z, py = c.y + (x.crop[1] + v * x.crop[3] - .5) / c.z; P.change(e => Object.assign(e.zooms[k], { x: clamp(px, 0, 1), y: clamp(py, 0, 1) }), "zoom");
};

// ---- background music
function paintMusic() {
  const m = P.edit.music, about = (P.now.music || {})[m.file]; $("u-none").hidden = !!about; $("u-have").hidden = !about; $("u-pick").textContent = about ? "Pick another song…" : "Pick a song…"; if (!about) return; $("u-name").textContent = `${about.name || "Your song"} (${mmss(about.seconds)})`; const on = (k, v) => P.change(e => e.music[k] = v, "music", "music" + k);
  slide($("u-slides"), "gain", "Volume", -30, 20, .5, m.gain, v => on("gain", v), " dB"); slide($("u-slides"), "duck", "Dip when I talk", 0, 100, 5, m.duck, v => on("duck", v), "%").usual = 60;
}
const choose = (accept, then) => { const f = make("input", { type: "file", accept }); f.onchange = () => f.files[0] && then(f.files[0]); f.click(); };
$("u-pick").onclick = () => choose("audio/*,video/mp4,.flac,.m4a", async file => { $("u-pick").disabled = true; const id = P.now.id, r = await post(`/upload?what=music&id=${encodeURIComponent(id)}&name=${encodeURIComponent(file.name.replace(/\.\w+$/, ""))}`, null, file); $("u-pick").disabled = false; if (r?.file && P.now?.id === id) { const { file: f, ...about } = r; (P.now.music ||= {})[f] = about; P.change(e => e.music.file = f, "music"); } });
$("u-off").onclick = () => P.change(e => e.music.file = "", "music");

// ---- captions
function retime(text, old) {         // new words over the time of the old ones, as in captions.py
  const words = text.trim().split(/\s+/); if (words.length === old.length) return words.map((w, k) => [w, old[k][1], old[k][2]]); const a = old[0][1], b = old.at(-1)[2], total = words.reduce((n, w) => n + w.length + 1, 0); let at = 0; return words.map(w => { const s = a + (b - a) * at / total; at += w.length + 1; return [w, s, a + (b - a) * at / total]; });
}
function paintCaptions() {
  const c = P.edit.captions, job = S.jobs.find(j => j.id === P.now.id && j.kind === "captions"), busy = job?.state === "working", sound = ["mic", "phone", "computer"].some(k => P.now.clean[k]), have = c.lines.length; $("k-set").hidden = !have || busy; $("k-make").textContent = busy ? "Cancel" : have ? "Write them again" : "Write captions"; $("k-make").className = have || busy ? "" : "go"; $("k-make").disabled = !sound;
  $("k-note").textContent = busy ? (job.part < .5 ? `Getting ready: ${Math.round(job.part * 200)}%` : `Listening: ${Math.round((job.part - .5) * 200)}%`) + ". You can keep editing." : job?.state === "failed" ? job.note : !sound ? "This recording has no sound." : have ? "" : "Writes down what you say, on this computer. English only. The first time, it downloads a 104 MB speech file."; $("k-note").className = job?.state === "failed" ? "small warn" : "small soft"; if (!have || busy) return;
  const on = (k, v) => P.change(e => e.captions[k] = v, "text", "captions" + k); $("k-on").checked = c.on; $("k-on").onchange = e => on("on", e.target.checked); $("k-caps").checked = c.caps; $("k-caps").onchange = e => on("caps", e.target.checked);
  pick($("k-style"), [["box", "Dark box"], ["outline", "Outline"], ["pop", "Word by word"]], c.style, v => on("style", v)); pick($("k-place"), [["bottom", "Bottom"], ["middle", "Middle"], ["top", "Top"]], c.place, v => on("place", v)); slide($("k-size"), "size", "Size", 2, 14, .5, c.size, v => on("size", v), "%").usual = 5;
  const list = $("k-lines"), key = P.now.id + JSON.stringify(c.lines.map(l => l.words.map(w => w[0]).join(" "))); if (list.dataset.key === key || list.contains(document.activeElement) && document.activeElement.value !== document.activeElement.defaultValue) return; list.dataset.key = key; P.saidKey = "";
  list.replaceChildren(...c.lines.map((l, k) => { const text = l.words.map(w => w[0]).join(" "), box = make("input", { type: "text", value: text, defaultValue: text, maxLength: 200, "aria-label": "Caption at " + mmss(l.words[0][1]), onchange: () => { const v = box.value.trim(); box.defaultValue = box.value; P.change(e => { if (v) e.captions.lines[k].words = retime(v, e.captions.lines[k].words); else e.captions.lines.splice(k, 1); }, "text"); } }); return make("div", {}, make("button", { textContent: mmss(l.words[0][1], true), title: "Go to it", onclick: () => P.seek(l.words[0][1] + .05) }), box); }));
}
$("k-make").onclick = async () => { const job = S.jobs.find(j => j.id === P.now.id && j.kind === "captions"); if (job?.state === "working") return post("/cancel", { id: P.now.id, kind: "captions" }); await P.flush(); await post("/captions", { id: P.now.id }); };

// ---- logo, intro and outro
let marking = false, stamp = 0;
const keepBrand = later(async () => { await set("brand", S.prefs.brand); marking = false; stamp++; P.dirty = true; if (page === "brand" && P.now) paintBrand(); }, 350);
const mark = job => { job(S.prefs.brand); marking = true; P.dirty = true; keepBrand(); paintBrand(); };
const bring = (what, accept, then) => choose(accept, async file => { const r = await post("/upload?what=" + what, null, file); if (r?.file) mark(b => then(b, r.file)); });
function paintBrand() {
  const b = S.prefs.brand, e = P.edit, l = b.logo, use = (k, v) => P.change(x => x.brand[k] = v, "brand"); $("b-have").hidden = $("b-set").hidden = !l.file; $("b-pick").parentNode.hidden = !!l.file; $("b-logo").parentNode.hidden = !l.file; $("b-logo").checked = e.brand.logo; $("b-logo").onchange = v => use("logo", v.target.checked);
  if (l.file) { if (!$("b-pic").src.endsWith(l.file)) $("b-pic").src = "/brand/" + l.file; pick($("b-place"), [["top-left", "Top left"], ["top-right", "Top right"], ["bottom-left", "Lower left"], ["bottom-right", "Lower right"]], l.place, v => mark(x => x.logo.place = v)); slide($("b-slides"), "size", "Size", 3, 40, 1, l.size, v => mark(x => x.logo.size = v), "%").usual = 12; slide($("b-slides"), "opacity", "Visible", 10, 100, 5, l.opacity, v => mark(x => x.logo.opacity = v), "%").usual = 90; }
  for (const [end, name] of [["intro", "Intro"], ["outro", "Outro"]]) {
    const box = $("b-" + end), c = b[end];
    if (!box.firstChild) { const q = (tag, id, p = {}) => make(tag, { id: `b-${end}-${id}`, ...p }), tick = q("input", "on", { type: "checkbox" }); box.append(make("h2", { textContent: name }), q("div", "kind", { className: "pick" }), make("label", { className: "tick" }, tick, `Use the ${end} in this video`), q("div", "card", {}), q("video", "video", { className: "card", controls: true, preload: "metadata" }), q("button", "swap", { textContent: "Pick another video…", style: "margin-top:9px" }));
      $(`b-${end}-card`).append(q("input", "title", { type: "text", placeholder: "Title", maxLength: 80, style: "margin-top:10px", "aria-label": name + " title" }), q("input", "sub", { type: "text", placeholder: "Smaller words below", maxLength: 120, style: "margin-top:8px", "aria-label": name + " second line" }), q("div", "colors", { className: "swatches" }), q("div", "slides"), q("img", "shot", { className: "card", alt: `How the ${end} looks` })); for (const k of ["title", "sub"]) $(`b-${end}-${k}`).oninput = v => mark(x => x[end][k] = v.target.value); }
    const g = id => $(`b-${end}-${id}`), film = () => bring(end, "video/*", (x, f) => { x[end].kind = "video"; x[end].file = f; }); pick(g("kind"), [["none", "None"], ["card", "Title card"], ["video", "My video…"]], c.kind, v => v === "video" && !c.file ? film() : mark(x => x[end].kind = v)); g("on").parentNode.hidden = c.kind === "none"; g("on").checked = e.brand[end]; g("on").onchange = v => use(end, v.target.checked);
    g("card").hidden = c.kind !== "card"; g("video").hidden = g("swap").hidden = c.kind !== "video"; g("swap").onclick = film;
    if (c.kind === "card") { for (const k of ["title", "sub"]) if (document.activeElement !== g(k)) g(k).value = c[k]; tint(g("colors"), c.colors, v => mark(x => x[end].colors = v)); slide(g("slides"), "seconds", "Length", 1.5, 12, .5, c.seconds, v => mark(x => x[end].seconds = v), " s").usual = 3.5; const src = `/brand/card-${end}.jpg?${JSON.stringify([c, l]).length}.${stamp}`; if (!marking && g("shot").getAttribute("src") !== src) g("shot").src = src; }
    if (c.kind === "video" && !g("video").src.endsWith(c.file)) g("video").src = "/brand/" + c.file;
  }
}
$("b-pick").onclick = $("b-swap").onclick = () => bring("logo", "image/*", (x, f) => x.logo.file = f); $("b-off").onclick = () => mark(x => x.logo.file = "");

$("x-add").onclick = () => { if (P.now) { P.change(e => e.texts.push({ text: "Your title", a: P.t, b: Math.min(P.now.seconds, P.t + 4), place: "bottom", size: 5, style: "box" }), "text"); $("x-list").lastChild?.querySelector("textarea").select(); } };
$("e-again").onclick = async () => { const job = S.jobs.find(j => j.id === P.now.id && j.kind === "matte"); if (job?.state === "working") return post("/cancel", { id: P.now.id, kind: "matte" }); set("matte", $("e-quality").value); await post("/matte", { id: P.now.id, quality: $("e-quality").value }); }; $("e-quality").onchange = e => { e.target.blur(); set("matte", e.target.value); if (P.now.cut?.quality !== e.target.value) post("/matte", { id: P.now.id, quality: e.target.value }); };
for (const k of ["tall", "fps", "quality", "kind"]) $("o-" + k).onchange = e => { e.target.dataset.mine = e.target.value; e.target.blur(); paintInspector(); };
$("o-go").onclick = async () => { P.stop(); await P.flush(); post("/export", { id: P.now.id, name: $("o-name").value, tall: Number($("o-tall").value), fps: Number($("o-fps").value), quality: $("o-quality").value, kind: $("o-kind").value }); };
$("o-name").onchange = e => post("/rename", { id: P.now.id, name: e.target.value }); $("o-keep").onchange = e => post("/keep", { id: P.now.id, on: e.target.checked });
$("o-delete").onclick = async () => { const b = $("o-delete"); if (b.textContent.startsWith("Delete this")) { b.textContent = "Really delete it? This can't be undone"; setTimeout(() => b.textContent = "Delete this recording", 5000); return; } b.textContent = "Delete this recording"; const id = P.now.id; P.stop(); for (const m of Object.values(P.media)) { m.removeAttribute("src"); m.load(); } P.waiting = false; P.now = null; P.media = {}; $("v-empty").hidden = false; $("v-texts").replaceChildren(); $("v-grip").hidden = true; paintInspector(); await new Promise(r => setTimeout(r, 200)); await post("/remove", { id }); };

// ---- the list of recordings
function paintList() {
  const key = JSON.stringify([S.projects, P.now?.id]); if ($("list").dataset.key === key) return; $("list").dataset.key = key;
  $("list").replaceChildren(make("h2", { textContent: "Recordings" }), ...(S.projects.length ? S.projects.map(p => { const b = make("button", { className: "item", "aria-current": p.id === P.now?.id, disabled: p.status !== "ready", onclick: () => P.open(p.id) }); if (p.status === "ready") b.append(make("img", { src: `/media/${encodeURIComponent(p.id)}/thumb.jpg`, alt: "" })); b.append(make("span", { textContent: p.name }), make("span", { className: "small " + (p.status === "broken" ? "warn" : "soft"), textContent: p.status === "ready" ? mmss(p.seconds) + (p.saved ? " · Saved" : "") : p.status === "broken" ? p.problem : p.status === "recording" ? "Recording" : (p.step?.[0] || "Waiting") + "…", title: p.problem || "" }));
    if (p.status === "preparing") b.append(make("div", { className: "bar" }, Object.assign(make("i"), { style: `width:${(p.step?.[1] || 0) * 100}%` }))); if (p.status !== "broken") return b; return make("div", {}, b, make("button", { className: "bare small", textContent: "Delete it", onclick: () => post("/remove", { id: p.id }) })); }) : [make("p", { className: "soft", textContent: "Nothing yet. Record something, or bring in a video file.", style: "padding:6px" })]));
}

// ---- where finished videos go, and quitting
const folder = () => { $("f-path").value = S.prefs.save; $("folder").showModal(); }; $("savebtn").onclick = $("o-change").onclick = folder; $("f-look").onclick = $("o-open").onclick = () => post("/show", { what: "save" });
$("f-pick").onclick = async () => { $("f-pick").disabled = true; const r = await post("/pick"); $("f-pick").disabled = false; if (r) { S.prefs.save = $("f-path").value = r.save; } }; $("f-ok").onclick = async () => { if ($("f-path").value !== S.prefs.save && !await post("/set", { name: "save", value: $("f-path").value })) return; $("folder").close(); };
$("quit").onclick = async () => {
  await P.flush(); await F.flush(); const d = await (await fetch("/disk")).json(), n = d.unsaved.length; if (!n) return leave([]);
  $("q-title").textContent = n > 1 ? `${n} recordings aren't saved` : "1 recording isn't saved"; $("q-say").textContent = `Delete the old files to free up ${giga(d.unsaved.reduce((a, x) => a + x.size, 0))}, or keep them for next time? Deleting can't be undone.`;
  $("q-list").replaceChildren(...d.unsaved.map(x => make("li", {}, make("label", {}, make("input", { type: "checkbox", checked: !x.used, value: x.id }), make("span", { textContent: x.name + (x.used ? ` (used in ${x.used})` : "") }), make("span", { textContent: `${mmss(x.seconds)}, ${giga(x.size)}` }))))); $("leave").showModal();
};
async function leave(names) { P.stop(); F.stop(); if (names.length) { for (const m of Object.values(P.media)) { m.removeAttribute("src"); m.load(); } P.media = {}; await new Promise(r => setTimeout(r, 200)); } if (await post("/quit", { delete: names })) { gone = true; $("leave").close(); document.body.innerHTML = "<p style='margin:auto;font-size:17px'>Capture Studio has closed. You can close this window.</p>"; setTimeout(() => close(), 300); } else P.now = null; }
$("q-stay").onclick = () => $("leave").close(); $("q-keep").onclick = () => leave([]); $("q-delete").onclick = () => leave(all("#q-list input:checked").map(x => x.value));

// ---------------------------------------------------------------- keeping up with the program
let before = null, diskAt = 0;
async function poll() {
  if (gone) return;
  try {
    const s = await (await fetch("/state")).json(); if (holding && S) s.prefs.edit = S.prefs.edit; if (marking && S) s.prefs.brand = S.prefs.brand; before = S; S = s;
    if (tab === "record") paintRecord(); else if (tab === "combine") pollFilm(); else { paintList(); if (P.now && page !== "color" && page !== "text" && page !== "zoom") paintInspector(); else if (P.now && page === "text") paintCaptions(); }
    for (const p of s.projects) { const old = before?.projects.find(x => x.id === p.id); if (tab === "combine") continue; if (old && old.status === "preparing" && p.status === "ready") { P.now = null; if (tab === "record") { if (s.phase === "idle") show("finalize"); } P.open(p.id); } if (old && old.status !== "broken" && p.status === "broken") toast(p.problem, 9000); }
    for (const j of before?.jobs || []) if (P.now?.id === j.id && j.state === "working" && ["clean", "matte", "captions"].includes(j.kind) && s.jobs.find(x => x.id === j.id && x.kind === j.kind)?.state !== "working") refresh();
    if (Date.now() - diskAt > 15000) { diskAt = Date.now(); const d = await (await fetch("/disk")).json(); $("disk").textContent = `${giga(d.free)} free`; $("disk").className = d.free < 5e9 ? "small warn" : "soft small"; }
  } catch (e) { if (S && !gone && e instanceof TypeError && /fetch/i.test(e.message)) toast("Capture Studio isn't running. Start it again."); else if (!(e instanceof TypeError && /fetch/i.test(e.message))) console.error(e); }
  setTimeout(poll, document.hidden ? 1000 : tab === "record" ? 160 : 300);
}
function frame(now) { if (gone) return; requestAnimationFrame(frame); if (tab === "combine") F.tick(now); if (tab !== "finalize" || !P.now) return; P.tick(now); P.draw(); head(); const out = P.edit.parts.reduce((n, p) => n + (P.t >= p.b ? p.b - p.a : P.t > p.a ? P.t - p.a : 0) / p.speed, 0), total = P.edit.parts.reduce((n, p) => n + (p.b - p.a) / p.speed, 0), say = `${mmss(out, true)} / ${mmss(total, true)}`; if ($("at").textContent !== say) $("at").textContent = say; }
addEventListener("resize", () => { P.dirty = true; drawLanes(); if (tab === "combine") paintTrack(); }); addEventListener("beforeunload", e => { if (!gone && S?.phase === "recording") e.preventDefault(); });
addEventListener("load", async () => {
  (async () => { while (!gone) { try { const r = (await fetch("/alive")).body.getReader(); while (!(await r.read()).done); } catch {} await new Promise(r => setTimeout(r, 700)); } })();
  menu = await (await fetch("/menu")).json(); await listCams(false); await poll(); look(); lookCam(); requestAnimationFrame(frame);
  let was = ""; try { was = localStorage.getItem("webcam"); } catch {} if (was && S.camera.source !== "phone" && webcams.some(w => w.deviceId === was)) useCam(was);
});
