<div align="right">
  <a href="README.md">🇷🇺 Русский</a> | <strong>🇬🇧 English</strong>
</div>

# Film Border & B&W Lab (`FilmBorderCrop.lrplugin`)

An **Adobe Lightroom Classic** plugin that inverts raw B&W negatives, straightens scan tilt from the clearest border edge, auto-rotates upright via an offline ONNX model, and crops with perfectly even black film borders in one click.

🌐 **[Open Interactive Project Page (GitHub Pages) →](https://g00dkarma.github.io/FilmBorderCrop.lrplugin/?lang=en)**

---

## Examples

### 120 (6×6) Raw Negative → Inverted 1:1 Positive + Auto-Rotate `+90°` + Even Border
| Before (sideways raw negative, `-1.8°`, film holder) | After (inverted, `+90° CW`, `1:1`, clean `14 px` border) |
| :---: | :---: |
| <img src="docs/assets/120_before.jpg" width="420" alt="120 negative before"> | <img src="docs/assets/120_after.jpg" width="340" alt="120 positive after"> |

### 35mm Scan: Tilt Correction (`-2.08°`) & Uniform Borders
| Before (uneven borders, `-2.08°` tilt) | After (straightened, uniform `14 px` border) |
| :---: | :---: |
| <img src="docs/assets/35mm_before.jpg" width="400" alt="35mm before"> | <img src="docs/assets/35mm_after.jpg" width="400" alt="35mm after"> |

---

## Features

1. **B&W Negative Inversion with Normal Sliders** (`.CR3`, `.DNG`, `.NEF`, `.ARW`, `TIFF`, `JPG`) — by default automatically exports a cropped, straightened, upright **100% JPEG positive copy** (or **16-bit TIFF**) next to the RAW and stacks it in the catalog so Exposure, Contrast, Highlights, and Shadows all work in their normal direction (in-place `ToneCurvePV2012` without a file copy is also selectable).
2. **Uniform Film Borders (Hybrid AI + Sub-Pixel RANSAC)** — a built-in lightweight ONNX model (`film_border_v1.onnx`, 8.3 MB) segments the photographic frame from the film rebate and rejects dark-shadow false cuts, while sub-pixel RANSAC snaps precisely to the physical border edge with zero white bleed.
3. **Auto Negative Format Detection**:
   - **35mm** — free aspect ratio (`CropConstrainAspectRatio = false`), stepping outward independently from each edge;
   - **120 (6×6)** — always outputs a strict `1:1` square (even if one edge has bright highlights touching the border).
4. **Best-Edge Straightening** (`CropAngle`) using the single clearest film border edge (or a manually selected edge).
5. **Offline ONNX Auto-Rotation & Emulsion Mirror Flip** (`0° / 90° / 180° / 270°`) using `orientation_model_v2_0.9882.onnx` when confidence `>= 0.72`, plus optional horizontal mirror flip for scans taken emulsion-side down.

---

## Quick Installation (No Python Required!)

### Requirements
- **Adobe Lightroom Classic** (Windows or macOS).
- Everything else (**standalone processing binary**, **ONNX border model `film_border_v1.onnx`** (~8 MB), and **ONNX auto-rotation model**) is **automatically downloaded by the plugin** on installation in **Plug-in Manager** or on first run.

### Steps
1. Download **`FilmBorderCrop.lrplugin.zip`** from [GitHub Releases](https://github.com/G00dKarma/FilmBorderCrop.lrplugin/releases/latest) (or download this repository as `FilmBorderCrop.lrplugin`).
2. Extract the `FilmBorderCrop.lrplugin` folder.
3. In **Lightroom Classic**, open **File → Plug-in Manager... → Add** and select the `FilmBorderCrop.lrplugin` folder.
4. The plugin automatically fetches the standalone binary for your OS (you can also view status or update anytime in **Plug-in Manager**). The ~80 MB ONNX orientation model downloads automatically on first run when auto-rotate is enabled.

<details>
<summary>Developer mode (optional Python / .venv setup)</summary>

If you modify `film_crop_detector.py` locally, you can still create a `.venv`:
- **Windows**: double-click `install.bat`
- **macOS / Linux**: `python3 setup_env.py`

</details>

---

## Usage in Lightroom Classic

Select one or more photos and open **Library → Plug-in Extras** or **File → Plug-in Extras**:
- **Ч/Б инверсия + рамка плёнки (настройки)...** — opens the settings dialog;
- **Быстро: Ч/Б инверсия + рамка плёнки** — runs batch processing with the last saved settings.

## License

[MIT](LICENSE)
