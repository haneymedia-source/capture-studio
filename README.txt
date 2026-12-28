CAPTURE STUDIO
Records your screen, iPhone or webcam, M-Track and computer sound, then finishes them into one video.

STARTING
1. Unzip the whole folder, then double-click "Start Capture Studio.bat".
   The first time takes a few minutes and needs the internet. After that it works offline.
   Any Python version is fine. If yours doesn't fit, it gets its own copy in this folder.
2. Keep the black window open. It closes by itself when you quit.
Close Cover Studio and FL Studio first. Only one program can use the M-Track at a time.

RECORDING
- Screen: record a whole screen, one window, or a part you draw (it can be locked to a square).
- Camera: pick "My iPhone, over Wi-Fi", scan the code, open it in Safari, accept the warning about
  the connection, and tap Start the camera. Same Wi-Fi, VPN off.
- Sound: pick the M-Track's own driver, and "Whatever is playing" for the computer.
  Sound you play through the M-Track's own driver, for example from FL Studio, can't be captured this way.
- Shortcuts anywhere in Windows: Ctrl+Shift+F9 records and stops, F10 pauses, F11 marks a spot,
  F12 saves an instant replay.
- Under the picture it says which part of the computer does the work. Your graphics chip is lightest.
  If it says the processor, choose 1080p or 720p at 30 frames.

INSTANT REPLAY
- Turn it on under Record. It keeps recording quietly and holds only the last moments, until you press
  Save replay. The replay then opens in Finalize. It has the screen and sound, not the camera.
- It uses about as much power as recording does, so leave it off when you don't need it.

GOING LIVE
- Paste your stream key once. It's locked to your Windows account and never shown again.
- Trying it out: on YouTube, set the stream to Private or Unlisted first.
- 720p at 30 frames is the lightest. You need about 6 Mbps of upload speed.
- Color, layout and logo go out live. Background removal, zooms, captions and music don't.
- If the internet drops, it reconnects by itself, and the saved copy is then in more than one part.

FINALIZE
- Screen, camera and each sound are separate recordings, so layout, color and cleanup can differ for each.
- Space plays, S splits, Delete removes a part, Ctrl+Z undoes. Drag the ends of a part to trim.
- Finding the person for background removal runs once per recording, while you keep editing.
- Zoom: "Zoom where I clicked" moves in at each mouse click. Click the picture to aim a zoom.
- Text: captions are written on this computer, in English. The first time, a 104 MB speech file is downloaded.
- Sound: background music loops, fades at the ends and dips when you talk. Use songs you have the rights to.
- Brand: your logo, intro and outro are kept for every video. The intro and outro are added when you save.
- Save makes an MP4, MP3 or WAV, or an SRT subtitle file for YouTube. "Save folder" at the top changes where those go.

COMBINE (several clips in one video)
- Add video files, drop them onto the window, or add recordings you already have. iPhone videos work.
- Drag clips to change their order, drag their ends to trim, press S to split one at the red line.
- The small button between two clips changes how they join: a cut, a crossfade, or through black.
- "Edit in Finalize" opens a clip's color, sound, captions, zooms and titles. Changes show up here too.
- The preview is a small copy of each clip, made in the background. The saved video is full quality.
- "Bring in a video file" in Finalize lets you edit one file by itself, without combining.
- Files are copied in, so the originals are never changed.

FILES
- Recordings you're working on stay in Videos > Capture Studio > Recordings.
- When you quit, it asks whether to delete the ones you haven't saved. Nothing is deleted without asking.
  Saving a video, or ticking "Keep it", counts as saved. Saved recordings keep their raw files too;
  delete them under Save when you're done.
- Everything stays on this computer, unless you go live.

PARTS MADE BY OTHERS
- models/person.onnx: Robust Video Matting by Peter Lin and others, GPL-3.0 (see models/person-license.txt).
- models/voice.rnnn: a noise removal model from Gregor Richards's rnnoise-models collection.
- Captions use NVIDIA's Parakeet speech model (CC BY 4.0), packaged by the sherpa-onnx project.
- FFmpeg is downloaded with the program and does the video work.
