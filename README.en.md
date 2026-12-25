<div align="right">
  <a href="README.md">🇷🇺 Русский</a> | <strong>🇬🇧 English</strong>
</div>

# Film Border & B&W Lab (`FilmBorderCrop.lrplugin`)

An **Adobe Lightroom Classic** plugin that inverts raw B&W negatives, straightens scan tilt from the clearest border edge, auto-rotates upright via an offline ONNX model, and crops with perfectly even black film borders in one click.

🌐 **[Open Interactive Project Page (GitHub Pages) →](https://g00dkarma.github.io/FilmBorderCrop.lrplugin/?lang=en)**

---

## Examples

### 120 (6×6) Raw Negative → Inverted 1:1 Positive + Auto-Rotate `+90°` + Even Border
| Before (sideways raw negative, `+1.8°`, film holder) | After (inverted, `+90° CW`, `1:1`, clean `3.5 px` border) |
| :---: | :---: |
| <img src="docs/assets/120_before.jpg" width="420" alt="120 negative before"> | <img src="docs/assets/120_after.jpg" width="340" alt="120 positive after"> |

### 35mm Scan: Tilt Correction (`-2.08°`) & Uniform Borders
| Before (uneven borders, `-2.08°` tilt) | After (straightened by top edge, `11.1 px` border) |
| :---: | :---: |
| <img src="docs/assets/35mm_before.jpg" width="400" alt="35mm before"> | <img src="docs/assets/35mm_after.jpg" width="400" alt="35mm after"> |

---

## Features

1. **B&W Negative Inversion** (`.CR3`, `.DNG`, `.NEF`, `.ARW`, `TIFF`, `JPG`) via `ToneCurvePV2012` and `ConvertToGrayscale = true`, sampling film base and exposure strictly inside the image frame (ignoring film holders).
2. **Uniform Film Borders** — detects inner frame edges via RANSAC + gradient peak refinement, leaving equal-width black borders on all 4 sides.
3. **Auto Negative Format Detection**:
   - **35mm** — free aspect ratio (`CropConstrainAspectRatio = false`), stepping outward independently from each edge;
   - **120 (6×6)** — always outputs a strict `1:1` square (even if one edge has bright highlights touching the border).
4. **Best-Edge Straightening** (`CropAngle`) using the single clearest film border edge (or a manually selected edge).
5. **Offline ONNX Auto-Rotation** (`0° / 90° / 180° / 270°`) using `orientation_model_v2_0.9882.onnx` when confidence `>= 0.72`.

---

## Quick Installation

### Requirements
- **Adobe Lightroom Classic** (Windows or macOS).
- **Python 3.10+** available in `PATH`.

### Steps
1. Clone or download this repository as `FilmBorderCrop.lrplugin`:
   ```bash
   git clone https://github.com/G00dKarma/FilmBorderCrop.lrplugin.git
   ```
2. Run the environment installer inside the plugin folder:
   - **Windows**: double-click `install.bat` (creates `.venv`, installs `pillow`, `numpy`, `onnxruntime`, and downloads the ~80 MB ONNX orientation model).
   - **macOS / Linux**:
     ```bash
     python3 setup_env.py
     ```
     *(To skip the ONNX orientation model, pass `--no-model`: `python setup_env.py --no-model`.)*
3. In **Lightroom Classic**, open **File → Plug-in Manager... → Add** and select the `FilmBorderCrop.lrplugin` folder.

---

## Usage in Lightroom Classic

Select one or more photos and open **Library → Plug-in Extras** or **File → Plug-in Extras**:
- **Ч/Б инверсия + рамка плёнки (настройки)...** — opens the settings dialog;
- **Быстро: Ч/Б инверсия + рамка плёнки** — runs batch processing with the last saved settings.

## License

[MIT](LICENSE)
