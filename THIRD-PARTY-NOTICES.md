# Third-party components

Flicker is distributed under the GNU GPL v3 (see [LICENSE](LICENSE)). Release builds
bundle the components below; their licenses apply to them.

| Component | Used for | License | Source |
|---|---|---|---|
| **FFmpeg** (GPL build incl. x264, x265, libvpx, libopus, libmp3lame, libvorbis, SVT-AV1, ...) | Conversion, probing, thumbnails | GPL v3 (this build) | https://ffmpeg.org · build: https://github.com/BtbN/FFmpeg-Builds |
| **mpv / libmpv** | Playback | GPL v2+ (this build; mpv's core is LGPL v2.1+) | https://mpv.io · build: https://github.com/zhongfly/mpv-winbuild |
| **Qt 6** via **PySide6** | User interface | LGPL v3 | https://www.qt.io · https://pypi.org/project/PySide6/ |
| **Python** | Runtime | PSF License | https://www.python.org |
| **python-mpv** | libmpv binding | GPL v2+ or LGPL v2.1+ | https://github.com/jaseg/python-mpv |
| **Pillow** | Images | MIT-CMU (HPND) | https://python-pillow.org |
| **pillow-heif** (libheif, libde265, x265) | HEIC/HEIF images | BSD-3 (binding); LGPL/GPL (libraries) | https://github.com/bigcat88/pillow_heif |
| **mutagen** | Tags | GPL v2+ | https://github.com/quodlibet/mutagen |
| **Send2Trash** | Recycle Bin | BSD-3 | https://github.com/arsenetar/send2trash |
| **pywinrt** (winrt-*) | Windows media controls | MIT | https://github.com/pywinrt/pywinrt |
| **Real-ESRGAN ncnn Vulkan** (incl. its models) | AI upscaling | BSD-3-Clause | https://github.com/xinntao/Real-ESRGAN |
| **RIFE ncnn Vulkan** (model rife-v4.6) | AI frame interpolation (motion blur) | MIT | https://github.com/nihui/rife-ncnn-vulkan · RIFE: https://github.com/hzwer/Practical-RIFE |
| **Real-CUGAN ncnn Vulkan** (models-se, models-pro) | Anime upscaling | MIT | https://github.com/nihui/realcugan-ncnn-vulkan · Real-CUGAN: https://github.com/bilibili/ailab |
| **Anime4K** v4.0.1 (GLSL shaders) | Fast anime upscaling (FFmpeg libplacebo) | MIT | https://github.com/bloc97/Anime4K |
| **whisper.cpp** (b5907, CPU/OpenBLAS build) | AI subtitles | MIT | https://github.com/ggml-org/whisper.cpp |
| **Whisper models** (ggml base, large-v3-turbo; downloaded when first used) | AI subtitles | MIT (OpenAI Whisper) | https://huggingface.co/ggerganov/whisper.cpp |
| **ONNX Runtime** (DirectML on Windows) | Shutter AI photo tools | MIT | https://github.com/microsoft/onnxruntime |
| **OpenCV** (opencv-python-headless) | Photo restore (faces) | Apache-2.0 | https://github.com/opencv/opencv-python |
| **IS-Net** model `isnet-general-use` (downloaded when first used) | Remove background | Apache-2.0 | https://github.com/xuebinqin/DIS · file from https://github.com/danielgatis/rembg |
| **GFPGAN 1.4** (ONNX, downloaded when first used) | Photo restore | Apache-2.0 (code; model per Tencent ARC's terms) | https://github.com/TencentARC/GFPGAN · ONNX: https://github.com/facefusion/facefusion-assets |
| **YuNet** face detector (downloaded when first used) | Photo restore | MIT | https://github.com/opencv/opencv_zoo |
| **NumPy** | Subtitle sync, duplicates | BSD-3-Clause | https://numpy.org |
| **PyChromecast** (+ zeroconf, protobuf, casttube) | Cast to TV | MIT (zeroconf: LGPL-2.1+; protobuf: BSD-3) | https://github.com/home-assistant-libs/pychromecast |
| **ncnn** (inside the three ncnn tools above) | Neural network runtime (Vulkan) | BSD-3-Clause | https://github.com/Tencent/ncnn |

On Linux the .deb uses the distribution's libmpv and FFmpeg, and the AppImage carries
Ubuntu 24.04's (same licenses, sources from Ubuntu).

Flicker's choice of anime engines follows [Video2X](https://github.com/k4yt3x/video2x)
(AGPL-3.0). No Video2X code or files are included: the engines come from their own projects
listed above.

Where to get the source code: Flicker's own source is in this repository. The bundled
FFmpeg and libmpv builds come from the projects linked above, which publish their exact
sources and build scripts; `scripts/setup_deps.py` records which release was used in
`vendor/mpv/VERSION.txt` and `vendor/ai/*/VERSION.txt`, and includes FFmpeg's `LICENSE.txt` in
`vendor/ffmpeg/`.
