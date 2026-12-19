<p align="center">
  <img src="assets/reel/reel.svg" width="96" alt="Reel logo: an amber film reel">
</p>

<h1 align="center">Reel</h1>

<p align="center">Flicker's sister app for editing: a multi-track timeline video editor.<br>
Everything runs on your computer; nothing is ever uploaded.</p>

---

Flicker plays, Shutter does photos, Reel edits. Reel is a non-linear editor: bring in
clips, cut them together on several video and audio tracks, add titles, transitions and
colour, and export one video. It shares Flicker's playback engine (libmpv), FFmpeg,
GPU encoders, job queue and theme, and installs with it.

Flicker's own **Video editor** (Tools menu) is still there for quick single-clip jobs
(trim, colour, motion blur, AI upscaling). Reel is for edits made of many clips.

## Starting Reel

| | |
|---|---|
| Installed | Start menu → **Reel**, or `Reel.exe [project.reel | files...]` (also `Flicker.exe --reel ...`) |
| From source | `python -m reel [project.reel | files...]` |

## The window

```
┌──────────────┬───────────────────┬───────────────────┬──────────────┐
│ Media Pool   │ Source viewer     │ Timeline viewer   │ Inspector    │
│ (thumbnails) │ (In/Out marks,    │ (the edit, as it  │ (selected    │
│              │  Insert/Overwrite)│  will export)     │  clip)       │
├──────────────┴───────────────────┴───────────────────┴──────────────┤
│ Select  Blade  Trim │ Split  Ripple delete │ Snap  Linked  Link │ ... zoom │
│ ruler with timecode, In/Out range, playhead                          │
│ V2  ▒▒▒ title ▒▒▒                                                    │
│ V1  [clip ▣▣▣▣]⧓[clip ▣▣▣▣▣▣]                                        │
│ A1  [~~~~wave~~~]⧓[~~~~~~~~~]                                        │
│ A2  [~~~~~~~~ music ~~~~~~~~~~~~~~~~~~~]                             │
└──────────────────────────────────────────────────────────────────────┘
```

All panels are resizable (drag the dividers).

- **Media Pool**: *Import...* (Ctrl+I) or drop files/folders. Video, audio and photos.
  Double-click opens a file in the source viewer; drag files onto the timeline.
- **Source viewer**: plays one file. Mark **In** (I) and **Out** (O), then **Insert**
  (F9), **Overwrite** (F10) or **Append** (F12) that range at the playhead, on the
  target tracks (the tracks with a coloured bar in their header; click a header to pick).
- **Timeline viewer**: the edit itself, exactly as it exports (see *Preview* below).
- **Inspector**: settings of the selected clip, transition or the project.
- **Timeline**: video tracks above, audio tracks below.

## Editing

| | |
|---|---|
| **Add clips** | Drag from the pool (Ctrl while dropping = insert, pushing later clips along). A file with picture and sound becomes a *linked* video clip and audio clip |
| **Move** | Drag clips (also to another track of the same kind). What they land on is overwritten |
| **Trim** | Select tool: drag a clip edge. Trim tool (T): drag an edge to *ripple*-trim (later clips follow); drag a clip body to *slip* (show another part of the source) |
| **Cut** | Blade tool (B): click a clip. Or Ctrl+B splits at the playhead (the selected clips, or every unlocked track) |
| **Delete** | Delete = ripple delete (closes the gap). Backspace = delete and leave the gap. Right-click a gap → *Close gap* |
| **Snapping** | N toggles. Edges snap to other clip edges, the playhead and the In/Out marks |
| **Linked clips** | With *Linked selection* on (Ctrl+Shift+L), clicking selects video and audio together. Link/unlink with Ctrl+Alt+L |
| **Tracks** | +V / +A, or right-click a track header (add, rename, delete). Header buttons: hide (◉) or mute (M), solo (S), lock (L) |
| **Undo** | Ctrl+Z / Ctrl+Shift+Z (or Ctrl+Y), unlimited within a session |
| **Disable** | D turns selected clips off without deleting them |
| **Remove silence** | Edit → Remove silence: finds the quiet parts of the selected clips (or the whole timeline) and cuts them out of every unlocked track, closing the gaps so picture and sound stay in sync. Cuts only where all chosen clips are quiet, and leaves 0.15 s at each end so words aren't clipped. Four levels, from long pauses only to aggressive |

### Transitions

Two clips must touch on a track. Ctrl+T (or the *Transition* button, or right-click a
clip) adds a cross dissolve at the selected clip's start, or at the cut nearest the
playhead. Linked audio gets a crossfade at the same time. Click the orange box on the
cut to select it; the inspector changes its type and length:

Cross dissolve · Dip to black · Wipe left/right · Slide in from the right/left.
Audio tracks only crossfade.

Transitions are centred on the cut, so each clip needs half the transition's length of
extra source past the cut (handles). When there isn't any, the first/last frame is held.

### Titles

Ctrl+Shift+T (or right-click empty timeline → *Add title here*) adds a 5-second title on
a free video track above the picture. The inspector sets the text (several lines are
fine), font, size, bold, colour, outline, a box behind the text, a solid background
(for title cards), position (or *Place at…* centre/lower third/top/bottom), opacity and
fades.

### Clip settings (Inspector)

- **Transform**: zoom, position, rotation, flips; **Crop** in source pixels.
  Clips are scaled to fit the project frame (letterboxed/pillarboxed) by default.
- **Composite**: opacity, fade in/out (to/from transparent, so lower tracks show).
- **Speed**: 10 %–1600 %. Changing it keeps the same source range, so the clip gets
  shorter or longer (and pushes later clips on its track).
- **Colour**: brightness, contrast, highlights, shadows, gamma, saturation, vibrance,
  warmth, tint, hue, sharpen, denoise (the same controls as Flicker's video editor).
- **Audio**: volume in dB, fade in/out.

### Playback and navigation

| | |
|---|---|
| Space | Play / pause the active viewer (click a viewer or Shift+1 / Shift+2) |
| J / K / L | Play backwards / stop / play forwards; press J or L again for 2x, 4x, 8x |
| ← / → | One frame (Shift: one second) |
| ↑ / ↓ | Previous / next edit point |
| Home / End | Start / end |
| I / O, Alt+X | Mark In / Out, clear (source viewer: the source range; timeline: the export range) |
| Ctrl+wheel, + / −, Shift+Z | Zoom the timeline, zoom to fit |
| Wheel / Shift+wheel | Scroll sideways / up and down |

F1 shows every shortcut.

## Preview

The timeline viewer plays the timeline rendered by the same FFmpeg filtergraph the
export uses, so transitions, titles, colour, opacity and the audio mix are all exactly
what you'll get. It renders in the background in 4-second chunks at 360p, and after an
edit only the chunks that changed are rendered again (undo brings old ones back
instantly). The status bar shows "Preview: rendering 3/12"; chunks not ready yet play as
black. The cache lives in your temp folder while Reel runs and is deleted when it closes.

## Projects

Projects are JSON files (`.reel`): File → Save (Ctrl+S), Open (Ctrl+O), Open recent.
Media is referenced, not copied. Paths are stored both absolute and relative to the
project, so a folder with the project and its media can be moved or copied to another
drive or PC. Missing media shows red (*OFFLINE*) and export refuses until it's back.

The first video you add to a new, empty project sets its resolution and frame rate.
Change them any time in **File → Project settings** (presets for 1080p, 4K, 720p,
vertical and square). Changing the frame rate keeps clips at the same times.

## Export

File → **Export video** (Ctrl+E): MP4, MKV, MOV or WebM; H.264, H.265, AV1 or VP9;
three quality levels; project size or 2160p/1440p/1080p/720p/480p; the whole timeline
or In to Out. The graphics card's encoder (NVENC, Quick Sync, AMF) is used when it
works, with automatic fallback to software. Exports run in the shared **job window**
(progress, speed, time left, pause, cancel, notification when done), so you can keep
editing.

## How rendering works

`reel/render.py` turns a time range of the timeline into one FFmpeg command:

- every clip is its own input, opened with `-ss`/`-t` at its source in-point (fast
  seeking), retimed (`setpts`, `atempo`), conformed to the project frame rate (`fps`),
  padded if the source runs short (`tpad`, `apad`), transformed (`crop`, `hflip`,
  `scale`, `rotate`), colour-corrected (the shared `flicker.tools.edit` colour filters)
  and given its opacity, fades and transition (`fade`/`geq` on the alpha channel);
- video clips are overlaid on a black canvas, bottom track first, each shifted to its
  place on the timeline (`setpts` + `overlay=eof_action=pass`, slides move the overlay);
- titles are `drawtext` layers (the text is read from a file, so no escaping problems);
- audio clips are faded, delayed to their position (`adelay`) and mixed without
  normalisation (`amix`) over silence of exactly the right length;
- the graph is passed as a file (`-/filter_complex`), so long timelines don't hit the
  Windows command-line limit.

Exports and preview chunks use the same function, which is what keeps the preview honest.

## Code

```
reel/
  model.py      Project, Media, Track, Clip, Title, Transition; JSON load/save
  ops.py        edit operations (place, insert, overwrite, move, trim, ripple, slip,
                split, delete, link, transitions, snapping, speed, fps) + undo history
  render.py     timeline -> FFmpeg filtergraph, export plan/job
  preview.py    chunked background preview renderer + mpv EDL
  media.py      probing, waveforms (cached), thumbnail strips, pool posters
  settings.py   %APPDATA%\Reel\settings.json (recent projects, export choices, layout)
  ui/           window, timeline, viewers, media pool, inspector, dialogs
tests/test_reel_model.py    model and edit operations
tests/test_reel_render.py   filtergraphs, real exports, preview chunks, window smoke test
```

Settings: `%APPDATA%\Reel\settings.json`; waveform/thumbnail cache: `%APPDATA%\Reel\cache`.
The theme follows Flicker's (Flicker → Settings → Appearance).

## Limits (for now)

- No keyframes (transform, opacity and colour are per clip), no nested timelines or
  multicam, no effects plugins.
- Audio is stereo 48 kHz; tracks have no pan or level of their own (clips have volume).
- Reverse playback (J) steps through frames rather than playing sound backwards.
