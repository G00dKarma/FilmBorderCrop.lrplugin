"""One-step environment setup for Film Border & B&W Lab Lightroom plugin."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

MODEL_URL = (
    "https://huggingface.co/DuarteBarbosa/deep-image-orientation-detection"
    "/resolve/main/orientation_model_v2_0.9882.onnx"
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Set up .venv and ONNX model for FilmBorderCrop.lrplugin")
    parser.add_argument("--no-model", action="store_true", help="Skip downloading the 80 MB ONNX orientation model")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    venv_dir = root / ".venv"

    if not venv_dir.exists():
        print("[1/3] Creating virtual environment (.venv)...")
        subprocess.check_call([sys.executable, "-m", "venv", str(venv_dir)])
    else:
        print("[1/3] .venv already exists, reusing.")

    if os.name == "nt":
        pip_exe = venv_dir / "Scripts" / "pip.exe"
    else:
        pip_exe = venv_dir / "bin" / "pip"

    print("[2/3] Installing Python dependencies (pillow, numpy, onnxruntime)...")
    subprocess.check_call([str(pip_exe), "install", "-r", str(root / "requirements.txt")])

    if not args.no_model:
        model_path = root / "models" / "orientation_model_v2_0.9882.onnx"
        model_path.parent.mkdir(parents=True, exist_ok=True)
        if not model_path.is_file():
            print("[3/3] Downloading ONNX orientation model (~80 MB)...")
            urllib.request.urlretrieve(MODEL_URL, model_path)
            print(f"Saved model to {model_path}")
        else:
            print("[3/3] ONNX orientation model already present.")
    else:
        print("[3/3] Skipped ONNX orientation model download (--no-model).")

    print("\nDone! Now add this folder in Lightroom Classic: File -> Plug-in Manager -> Add.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
