# Flicker Tools: converter, editor and command line

Flicker Tools converts, compresses, trims, tags and cleans media files **without opening
the player**. Everything runs on your computer; no file is ever uploaded.

You can reach the same tools four ways:

| Where | How |
|---|---|
| **Right-click menu** | Right-click files in File Explorer → **Flicker** |
| **Player** | **Tools** menu (works on the file that's playing) |
| **Flicker Tools window** | Start menu → *Flicker Tools*, or **More tools…**; drop files or folders onto it |
| **Command line** | `Flicker.exe convert …` (or `flicker convert …` from source) |

## Safety first

- **Originals are never overwritten** unless you ask. Output goes next to the original as
  `name (converted).ext`, `name (compressed).mp4`, `name (trimmed).mkv`… Existing files are
  never replaced: you get `name (converted 2).ext` instead.
- **"Replace original"** (dialog option, or `--replace`) moves the original to the
  **Recycle Bin**, never deletes it.
- Work happens in a hidden temporary file that's renamed at the end, so a crash or cancel
  never leaves a half-written file under the real name.
- Tag edits are **lossless** and can be **undone**.

## Converting

**Convert to** (right-click) offers one-click presets for the file type; **Convert with
options…** opens a dialog.

| Source | Targets |
|---|---|
| Video | MP4, MOV, MKV, WebM, AVI, M4V, FLV, WMV, animated GIF, **Extract audio** (MP3, M4A, FLAC, WAV, Opus) |
| Audio | MP3, FLAC, WAV, M4A (AAC), OGG (Vorbis), Opus, ALAC, AIFF, WMA |
| Images | PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, GIF, ICO (multi-size, 16–256 px) |
| Video ↔ images | Extract frames (image sequence), make a slideshow from images |

**Remux first.** When the target container can hold the existing streams (say, H.264/AAC
from MP4 to MOV or MKV), Flicker copies them without re-encoding: it takes seconds and
loses nothing. The result says **"Remuxed (no re-encoding, no quality loss)"** or
**"Re-encoded"**, so you always know which happened.

**GPU encoding.** When re-encoding is needed, Flicker uses NVIDIA NVENC, Intel Quick Sync
or AMD AMF if they work on your PC (each is test-encoded once and remembered), and falls
back to the software encoder automatically if the GPU fails. `flicker encoders` shows
what was found.

**Keeps what it can:** tags, cover art, chapters and subtitles are carried over whenever
the target format supports them. Text subtitles are converted for MP4/WebM; picture
subtitles (PGS) can't go into MP4, and the result tells you when something was left out.

**The options dialog:** format; quality slider (*Smallest / Balanced / Best*); and an
*Advanced* section with codec (H.264, H.265, AV1, VP9), CRF, bitrate, resolution, frame
rate, audio bitrate, sample rate, image quality, GPU on/off and "always re-encode".
Choose the output folder or "replace original". Your last settings are remembered.
**Save as preset…** adds them to the right-click **Convert to** menu.

## Other tools

| Tool | What it does |
|---|---|
| **Compress…** | Fits a video under a size (8, 10, 25, 50 MB or custom) with a two-pass encode. Lowers the resolution if the bitrate gets too low to look good; skips files already small enough. |
| **Trim / Cut…** | Preview window with start/end markers (I / O keys, frame stepping). *Lossless* cuts at the nearest keyframe in seconds; *Precise* is frame-accurate (re-encodes). |
| **Merge…** | Joins files in the order you choose. Lossless when the files match; otherwise re-encoded to match the first one (silence is added for clips without audio). |
| **Rotate / flip** | Lossless for MP4/MOV rotations (rotation flag) and JPG (orientation tag); otherwise re-encoded/re-saved. |
| **Normalize volume** | Two-pass EBU R128 loudness normalization to -16 LUFS; video is copied untouched. |
| **Thumbnail sheet** | One JPG with a grid of evenly spaced frames. |
| **Extract frames…** | Saves a frame every N seconds into a folder. |
| **Make slideshow…** *(Shutter)* | Photos → MP4, fitted and letterboxed, N seconds each. |
| **Resize…** *(Shutter)* | By percent, longest side or "fit inside"; never enlarges; keeps EXIF. |
| **Remove location** *(Shutter)* | Strips GPS from photos, keeps everything else. Lossless for JPG/PNG. |
| **Privacy clean** *(Shutter)* | Removes GPS **and** camera, lens and serial-number info. |
| **Remove metadata** | Strips all tags/metadata (lossless copy for audio/video; JPG/PNG losslessly). |
| **Rename by metadata…** | e.g. `{track:02} {artist} - {title}`, with a live preview; invalid characters are replaced and nothing is overwritten. |
| **Media info** | Codec, resolution, frame rate, bitrate, channels, size, all metadata (EXIF/GPS for photos). |

## Editors and AI tools

Right-click a video → **Flicker → Edit…** (or **Tools → Open in Editor…** in the
player, or the Flicker Tools window). Photos: right-click → **Shutter → Edit photo…**, or
press E in Shutter's viewer. Everything runs on your PC; nothing is uploaded.
Your original is never changed: results are saved as new files.

### Photo editor (in Shutter)

- **Filters:** Vivid, Warm, Cool, Black & white, Noir, Sepia, Fade, Matte, Punch (they set
  the sliders, so you can fine-tune them).
- **Light:** exposure, contrast, highlights, shadows, whites, blacks.
  **Color:** temperature, tint, vibrance, saturation, hue.
  **Effects:** sharpen, blur, vignette, grain.
- **Crop and rotate:** drag the crop box (free or 1:1, 4:3, 3:2, 16:9, 4:5, 9:16), straighten
  by ±45°, rotate, mirror, flip.
- **Size:** AI upscale 2x–16x and/or a longest-side resize.
- Hold **Compare** (or the `\` key) to see the original; double-click a slider to reset it;
  Ctrl+Z / Ctrl+Y undo and redo; Ctrl+S saves a copy (keeps EXIF unless you untick it).

### Video editor (one clip)

- **Cut:** split at the playhead (`S`), remove or bring back a part (`Delete` or
  double-click), cut everything before/after the playhead (`I` / `O`). Ctrl+wheel zooms the
  timeline. Playback skips removed parts, so you watch what you'll export.
- **Color:** brightness, contrast, highlights, shadows, gamma, saturation, vibrance, warmth,
  tint, hue, sharpen, denoise, and `.cube` LUTs; shown live in the preview.
- **Transform:** rotate, mirror, crop to 16:9 / 9:16 / 1:1 / 4:3 / 4:5 / 21:9 with zoom and
  position, resize.
- **Speed and audio:** 0.25x–4x (audio keeps its pitch), fades to/from black, volume
  0–300 %, audio fades.
- **Motion blur** and **Upscale (AI)** (below), with **Render preview** to see two seconds
  exactly as they'll export.
- **Export:** MP4, MKV, MOV or WebM; H.264, HEVC, AV1 or VP9; GPU encoder when available.
  Undo/redo covers everything.

### Upscale (AI), 2x to 16x

Makes images and videos bigger **and sharper**: the AI rebuilds detail and removes blur,
noise and compression blocks, rather than stretching pixels. The heavy work runs on your
GPU (any Vulkan GPU: NVIDIA, AMD, Intel):
- **The AI models:** they keep the GPU about 95 % busy while they run.
- **Anime4K's shaders.**
- **Decoding:** videos are decoded on the GPU.
- **Encoding:** also on the GPU, with the GPU encoder on (the default).

The main CPU work left is passing frames between FFmpeg and the AI tools as image files.
The AI works on the next few seconds of video while the previous ones are being encoded, so
the GPU rarely waits; a whole Real-CUGAN render keeps it about 80 % busy. Anime4K is so
fast that decoding and encoding become the limit.

| Model | Engine | Best for |
|---|---|---|
| **Photos and real video** | [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) x4plus | Photos and camera footage. Best quality; the slowest. |
| **Anime and drawings (best)** | [Real-CUGAN](https://github.com/nihui/realcugan-ncnn-vulkan) | Anime, cartoons and art: clean flat colors, crisp lines, no halos. Has a **Clean-up** choice (below). |
| **Anime, Real-ESRGAN look** | Real-ESRGAN x4plus-anime | Very smooth, slightly thinner lines; can leave a faint halo along outlines at 2x and 3x. |
| **Animation video (fast)** | Real-ESRGAN animevideov3 | Long cartoons; faster than Real-CUGAN. |
| **Anime video (fastest)** | [Anime4K](https://github.com/bloc97/Anime4K) v4 shaders | Whole episodes from clean sources, 5–10× faster than the AI models. Video only, up to 4x. |

The anime engines are the ones [Video2X](https://github.com/k4yt3x/video2x) uses. Flicker takes
them straight from their own (MIT-licensed) projects and runs them in its own pipeline, so
they work with the editor's cuts, color and motion blur.

Why Real-CUGAN is the anime default: on cel-shaded test art, it and the Real-ESRGAN anime
model scored almost the same (Real-ESRGAN slightly higher on a similarity measure). But
Real-CUGAN left no halos along outlines, didn't invent shapes in tiny text, and is about
four times faster at 2x and 3x. Real-ESRGAN's anime model is still there if you prefer its
smoother look.

**Clean-up** (Real-CUGAN): *Conservative* (default) keeps detail and removes a little noise;
*None* keeps everything; *Light* and *Medium* clean more (Light only exists for 2x; at 3x/4x
it uses Conservative, and Medium uses Strong); *Strong* is for blocky, noisy sources.

**Anime4K** picks its mode from the source, as Anime4K recommends: A for 1080p-class
sources, B for 720p, C for 480p and below.

How the factors are made:
- **Real-ESRGAN** works at 4x: 2x and 3x are rendered at 4x and scaled down (which also cleans
  up the result), and 6x–16x use two AI passes.
- **Real-CUGAN** has exact 2x, 3x and 4x models: 6x is 2x then 3x, 8x is 2x then 4x, 12x is
  3x then 4x, 16x is 4x twice. Only the first pass cleans up.

How fast it is on an RTX 5080, 540p → 1080p anime:

| Engine | Speed |
|---|---|
| Anime4K | about 110 fps |
| Animation video (fast) | about 24 fps |
| Real-CUGAN | about 15 fps |
| Real-ESRGAN anime | about 4 fps |

Limits: images up to 400 megapixels (65,000 px a side); videos up to 8K, since bigger files
don't play. Sizes that are too big for the file or model are greyed out, with the reason.
Video upscaling processes every frame, so expect minutes for an episode with the fast
engines, and hours for a film with the Photos model. Upscaled videos are saved as HEVC with
the original audio. For ordinary (SDR) video, colors stay as you saw them in a player
(within a few levels): Flicker reads untagged videos the way players do (BT.709 for HD,
BT.601 for SD) and writes full color tags into the result. HDR video is converted to SDR
by the AI models and can look washed out.

### Motion blur (rendered)

Real motion blur, not a filter: [RIFE](https://github.com/nihui/rife-ncnn-vulkan) makes AI
in-between frames, and Flicker blends them over the time a camera shutter would be open.
Moving things get smooth, correctly placed trails, and still things stay sharp.

- **Shutter:** 180° is the classic film look; 360° is the most blur.
- **Smoothness:** in-between frames per frame (4 = fast … 32 = extreme). More frames give
  smoother trails for fast motion.
- **Output frame rate:** e.g. record gameplay at 60–240 fps and export at 30 or 24 fps with
  a 360° shutter for a cinematic look.
- **Soft trails** fade the ends of each trail (a Gaussian blend) instead of an even one.

## Edit info (metadata editor)

| Kind | Fields |
|---|---|
| **Audio** | Title, artist, album, album artist, year, genre, track, disc, composer, comment, lyrics, **cover art** (add, replace, remove, extract) |
| **Video** | Title, description, artist, year, genre, comment, cover/thumbnail (MKV), **chapters** (names and start times) |
| **Photos** | All EXIF / GPS / IPTC / XMP (read-only view); edit date taken, title, description, author, copyright; remove location |

- **Lossless:** MP3, FLAC, OGG, Opus, M4A/MP4/MOV, WAV, AIFF and WMA are edited in place
  (mutagen); MKV, WebM and other containers are stream-copied by FFmpeg. JPG and PNG photo
  metadata is rewritten without touching the image data.
- **Batch editing:** select several files; fields that differ show "multiple values" and
  only the fields you actually change are written.
- **Undo last edit** restores the previous tags, cover and chapters; *Keep a backup copy*
  also saves the whole original file first.
- Technical details (codec, duration, resolution) are shown greyed out.

## The job queue

Every conversion goes to the **Flicker Tools** window: progress, speed, time left, pause,
cancel, **Details** (FFmpeg's full output) and **Show in Explorer**. Selecting many files
(even mixed types) queues them all; several run in parallel (based on your CPU). Closing
the window keeps jobs running in the notification area, and a notification tells you when
everything is done. Failures show a plain reason ("The file is damaged", "The disk is full",
"The chosen format can't hold one of the streams…").

## Command line reference

```text
Flicker convert FILES --to FORMAT [--quality smallest|balanced|best] [--crf N]
                [--vbitrate 4M] [--abitrate 192k] [--height 720] [--fps 30]
                [--sample-rate 48000] [--vcodec h264|hevc|av1|vp9] [--acodec aac|opus|...]
                [--image-quality 1-100] [--reencode] [--no-hw] [--replace]
                [--out DIR] [--jobs N]
Flicker compress FILES --size 25MB [--out DIR]
Flicker trim FILE --start 1:05 --end 2:30 [--precise]
Flicker merge FILES...                              (in the given order)
Flicker rotate FILES --op rotate-right|rotate-left|rotate-180|flip-h|flip-v
Flicker normalize FILES
Flicker thumbs FILES [--grid 4x4]
Flicker frames FILES [--every SECONDS] [--format png|jpg]
Flicker strip-metadata FILES
Flicker tag FILES [--title T --artist A --album ... --cover IMG | --remove-cover]
                  [--extract-cover OUT] [--backup] [--undo]       (no options: show tags)
Flicker rename FILES --pattern "{artist} - {title}" [--yes]      (preview unless --yes)
Flicker upscale VIDEOS [--scale 2|3|4|6|8|12|16] [--model photo|cugan|anime|fast|anime4k]
                [--denoise conservative|none|light|medium|strong]       (cugan only)

Photo commands moved to Shutter (see SHUTTER.md):
shutter-cli resize PHOTOS (--percent 50 | --max 1920x1080)
shutter-cli remove-location PHOTOS [--camera]
shutter-cli slideshow PHOTOS [--seconds 3]
shutter-cli tag PHOTOS [--title T --author A --date-taken D --remove-location]
shutter-cli upscale PHOTOS [--scale 2..16] [--model photo|anime|fast] [--format png|jpg|...]
Flicker motion-blur VIDEOS [--shutter 45-360] [--quality 4|8|16|32] [--fps 30]
Flicker info FILE [--json]
Flicker formats            Flicker encoders [--retest]
```

Wildcards work in any shell (`Flicker convert *.flac --to mp3`). Exit code 0 means every
file succeeded. `Ctrl+C` cancels cleanly.

## For plugin authors

Plugins can add **conversion presets** (shown under *Convert to*) and **right-click tools**
(under *More tools* and in the Flicker Tools window). See `api.tools` in
[PLUGINS.md](PLUGINS.md).
