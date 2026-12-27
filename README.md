# uniq-photo — Image Metadata & Batch Processing CLI

> **English overview:** Python (`Pillow`, `NumPy`) command-line and folder-watcher utility for stripping or customizing image metadata (EXIF, GPS, XMP, IPTC, ICC), inspecting file hashes/EXIF (`--inspect`), applying configurable subtle image transformations, converting formats (`WebP`/`PNG` → `JPG`), synchronizing filesystem timestamps, and running continuously in `--watch` mode.
>
> *Коротка інструкція українською нижче.*

---

## Features / Можливості

* **Metadata control (`-m` / `--meta`):**
  * `strip` — complete removal of EXIF, GPS, XMP, IPTC, and ICC metadata.
  * `phone` / `random` / `custom` — inject realistic camera/device EXIF tags or load custom tags from JSON (`meta_example.json`).
* **Image processing presets (`-s` / `--strength`):** `none`, `light`, `medium`, `strong` (configurable crop, gamma/color/contrast adjustments, subtle noise, JPEG/WebP quality).
* **Inspection mode (`--inspect`):** Displays existing EXIF tags and SHA-256 hash without modifying files.
* **Watch daemon mode (`--watch`):** Continuously monitors the `Photo/` folder and outputs processed images to `Ready Photo/`.
* **Cross-platform Python CLI** with optional Windows `.bat` wrappers (`run.bat`, `watch_photo.bat`).

## Installation / Встановлення

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

## Usage Examples / Приклади запуску

```bash
# Interactive menu
python uniq_photo.py

# Strip all metadata + light processing
python uniq_photo.py ./Photo -o "./Ready Photo" -m strip -s light

# Inspect metadata & SHA-256 without modifying files
python uniq_photo.py ./Photo --inspect

# Watch folder automatically
python uniq_photo.py --watch -m strip -s medium --sync-mtime

# Apply custom metadata from JSON
python uniq_photo.py ./Photo --meta-json meta_example.json -s none
```
