#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
uniq_photo.py — Міні-скрипт для унікалізації фото, повного видалення та заміни метаданих (EXIF/GPS/XMP/IPTC/ICC).
Підтримує:
  - власну модель телефону (з автовизначенням виробника та реалістичними тегами камери);
  - автоматичну зміну дати метаданих раз на N хвилин (за замовчуванням 10 хв), а не на кожному фото;
  - інтерактивний режим (запуск без аргументів) та CLI-режим.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import datetime as dt
import hashlib
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import ExifTags, Image, ImageEnhance, ImageOps
from PIL.TiffImagePlugin import IFDRational

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"}
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = BASE_DIR / "Photo"
DEFAULT_OUTPUT_DIR = BASE_DIR / "Ready Photo"
STATE_FILE = BASE_DIR / ".uniq_state.json"
DEFAULT_DATE_INTERVAL_MIN = 10.0
DEFAULT_STEP_SECONDS = (2, 7)

PHONE_MENU_PRESETS = [
    "iPhone 16 Pro",
    "iPhone 15 Pro Max",
    "iPhone 14 Pro",
    "Samsung Galaxy S24 Ultra",
    "Samsung Galaxy S25 Ultra",
    "Google Pixel 9 Pro",
    "Xiaomi 14 Pro",
]

# Реалістичні профілі камер/смартфонів для режиму випадкової камери
CAMERA_PROFILES = [
    {
        "make": "Apple",
        "model": "iPhone 15 Pro",
        "software": "17.6.1",
        "lens": "iPhone 15 Pro back triple camera 6.765mm f/1.78",
        "focal": (6765, 1000),
        "fnumber": (178, 100),
        "isos": [50, 64, 80, 100, 125, 160, 200, 320, 400],
    },
    {
        "make": "Apple",
        "model": "iPhone 16 Pro",
        "software": "18.1.1",
        "lens": "iPhone 16 Pro back triple camera 6.765mm f/1.78",
        "focal": (6765, 1000),
        "fnumber": (178, 100),
        "isos": [50, 64, 80, 100, 125, 200, 250, 400],
    },
    {
        "make": "samsung",
        "model": "SM-S928B",
        "software": "S928BXXU3AXH7",
        "lens": "Samsung Galaxy S24 Ultra Wide 6.3mm f/1.7",
        "focal": (63, 10),
        "fnumber": (17, 10),
        "isos": [50, 80, 100, 160, 200, 320, 400, 500],
    },
    {
        "make": "Google",
        "model": "Pixel 9 Pro",
        "software": "HDR+ 1.0.678912345zd",
        "lens": "Pixel 9 Pro back camera 6.9mm f/1.68",
        "focal": (69, 10),
        "fnumber": (168, 100),
        "isos": [45, 60, 100, 125, 200, 320, 400],
    },
    {
        "make": "Canon",
        "model": "Canon EOS R6 Mark II",
        "software": "Firmware Version 1.4.0",
        "lens": "RF24-70mm F2.8 L IS USM",
        "focal": (50, 1),
        "fnumber": (28, 10),
        "isos": [100, 200, 400, 640, 800, 1600],
    },
    {
        "make": "SONY",
        "model": "ILCE-7M4",
        "software": "ILCE-7M4 v3.01",
        "lens": "FE 35mm F1.4 GM",
        "focal": (35, 1),
        "fnumber": (18, 10),
        "isos": [100, 125, 200, 400, 800, 1250],
    },
]

# Випадкові координати (міста) для опціонального GPS
RANDOM_LOCATIONS = [
    (50.4501, 30.5234),  # Kyiv
    (49.8397, 24.0297),  # Lviv
    (46.4825, 30.7233),  # Odesa
    (52.2297, 21.0122),  # Warsaw
    (50.0755, 14.4378),  # Prague
    (48.2082, 16.3738),  # Vienna
    (52.5200, 13.4050),  # Berlin
    (48.8566, 2.3522),   # Paris
]

STRENGTH_PRESETS = {
    "none": None,
    "light": {
        "crop_min": 0.003,
        "crop_max": 0.010,
        "rotate_max": 0.0,
        "darken_range": (0.015, 0.035),
        "gamma_range": (1.01, 1.03),
        "channel_shift": 0.015,
        "contrast": 0.015,
        "color": 0.020,
        "sharpness": 0.025,
        "noise_sigma": 0.9,
        "quality_range": (92, 96),
    },
    "medium": {
        "crop_min": 0.008,
        "crop_max": 0.020,
        "rotate_max": 0.65,
        "darken_range": (0.030, 0.055),
        "gamma_range": (1.02, 1.05),
        "channel_shift": 0.025,
        "contrast": 0.028,
        "color": 0.035,
        "sharpness": 0.045,
        "noise_sigma": 1.6,
        "quality_range": (89, 95),
    },
    "strong": {
        "crop_min": 0.015,
        "crop_max": 0.035,
        "rotate_max": 1.4,
        "darken_range": (0.050, 0.085),
        "gamma_range": (1.04, 1.08),
        "channel_shift": 0.040,
        "contrast": 0.045,
        "color": 0.055,
        "sharpness": 0.075,
        "noise_sigma": 2.6,
        "quality_range": (85, 93),
    },
}


# ---------------------------------------------------------------------------
# Стан таймера дати (зберігається між запусками скрипту)
# ---------------------------------------------------------------------------

def load_state(state_path: Path = STATE_FILE) -> dict[str, Any]:
    if not state_path.is_file():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict[str, Any], state_path: Path = STATE_FILE) -> None:
    try:
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def set_file_timestamps(path: Path, dt_str: str) -> None:
    """
    Встановлює системні дати файлу (у Windows — і дату СТВОРЕННЯ, і дату ЗМІНЕННЯ)
    відповідно до EXIF-дати `YYYY:MM:DD HH:MM:SS`.
    """
    parsed_dt = dt.datetime.strptime(dt_str, "%Y:%m:%d %H:%M:%S")
    ts = parsed_dt.timestamp()
    os.utime(path, (ts, ts))
    if os.name != "nt":
        return
    try:
        ft_val = int((ts + 11644473600) * 10000000)
        ft = wintypes.FILETIME(ft_val & 0xFFFFFFFF, ft_val >> 32)
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.SetFileTime.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.SetFileTime.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        handle = k32.CreateFileW(
            str(path), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
            None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None,
        )
        if handle and handle != INVALID_HANDLE_VALUE:
            try:
                k32.SetFileTime(handle, ctypes.byref(ft), ctypes.byref(ft), ctypes.byref(ft))
            finally:
                k32.CloseHandle(handle)
    except Exception:
        pass


def get_interval_datetime(
    interval_minutes: float = DEFAULT_DATE_INTERVAL_MIN,
    source: str = "random",
    force_reset: bool = False,
    step_seconds: tuple[int, int] = DEFAULT_STEP_SECONDS,
    state_path: Path = STATE_FILE,
) -> tuple[str, int]:
    """
    Повертає (exif_datetime_str, seconds_left_until_next_change).
    - Базова дата змінюється автоматично кожні `interval_minutes` хвилин (за замовчуванням 10 хв).
    - У межах цього вікна кожне наступне фото зсувається вперед на випадкові `step_seconds` (2–7 сек),
      щоб дати створення сусідніх фото природно відрізнялись на пару секунд одна від одної.
    """
    if interval_minutes <= 0:
        dt_str = (
            dt.datetime.now().strftime("%Y:%m:%d %H:%M:%S")
            if source == "now"
            else random_datetime_str()
        )
        return dt_str, 0

    now_ts = time.time()
    interval_sec = interval_minutes * 60.0
    state = load_state(state_path)

    cached_dt = state.get("datetime")
    cached_src = state.get("date_source")
    updated_at = float(state.get("updated_at", 0.0))
    elapsed = now_ts - updated_at

    if (
        not force_reset
        and cached_dt
        and cached_src == source
        and 0 <= elapsed < interval_sec
    ):
        # Додаємо пару секунд для наступного фото, щоб не було однакових секунд на всіх фото
        min_s, max_s = step_seconds
        if max_s > 0:
            parsed = dt.datetime.strptime(str(cached_dt), "%Y:%m:%d %H:%M:%S")
            delta_s = random.randint(max(0, min_s), max(min_s, max_s))
            next_dt = (parsed + dt.timedelta(seconds=delta_s)).strftime("%Y:%m:%d %H:%M:%S")
            state["datetime"] = next_dt
            save_state(state, state_path)
            return next_dt, int(math.ceil(interval_sec - elapsed))
        return str(cached_dt), int(math.ceil(interval_sec - elapsed))

    new_dt = (
        dt.datetime.now().strftime("%Y:%m:%d %H:%M:%S")
        if source == "now"
        else random_datetime_str()
    )
    state["datetime"] = new_dt
    state["date_source"] = source
    state["updated_at"] = now_ts
    state["interval_minutes"] = interval_minutes
    save_state(state, state_path)
    return new_dt, int(round(interval_sec))


def format_remaining(seconds: int) -> str:
    if seconds <= 0:
        return "0 сек"
    mins, secs = divmod(seconds, 60)
    if mins > 0:
        return f"{mins} хв {secs:02d} сек"
    return f"{secs} сек"


# ---------------------------------------------------------------------------
# Автовизначення профілю телефону за моделлю користувача
# ---------------------------------------------------------------------------

def infer_phone_profile(model: str, make_override: str | None = None) -> dict[str, Any]:
    """
    Створює реалістичний профіль EXIF для будь-якої моделі телефону, яку ввів користувач.
    """
    clean_model = model.strip()
    low = clean_model.lower()

    if any(k in low for k in ("iphone", "ipad", "apple")):
        make = "Apple"
        software = "18.1.1"
        focal = (6765, 1000)
        fnumber = (178, 100)
        lens = f"{clean_model} back triple camera 6.765mm f/1.78"
    elif any(k in low for k in ("samsung", "galaxy", "sm-")):
        make = "samsung"
        software = "One UI 6.1"
        focal = (63, 10)
        fnumber = (17, 10)
        lens = f"{clean_model} Wide 6.3mm f/1.7"
    elif any(k in low for k in ("pixel", "google")):
        make = "Google"
        software = "HDR+ 1.0"
        focal = (69, 10)
        fnumber = (168, 100)
        lens = f"{clean_model} back camera 6.9mm f/1.68"
    elif any(k in low for k in ("xiaomi", "redmi", "poco")):
        make = "Xiaomi"
        software = "HyperOS 2.0"
        focal = (60, 10)
        fnumber = (16, 10)
        lens = f"{clean_model} main camera 6.0mm f/1.6"
    elif any(k in low for k in ("huawei", "mate", "pura")):
        make = "HUAWEI"
        software = "HarmonyOS 4.2"
        focal = (60, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"
    elif "honor" in low:
        make = "HONOR"
        software = "MagicOS 8.0"
        focal = (60, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"
    elif "oneplus" in low:
        make = "OnePlus"
        software = "OxygenOS 14.0"
        focal = (60, 10)
        fnumber = (16, 10)
        lens = f"{clean_model} main camera"
    elif "oppo" in low:
        make = "OPPO"
        software = "ColorOS 14.0"
        focal = (56, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"
    elif "realme" in low:
        make = "realme"
        software = "realme UI 5.0"
        focal = (56, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"
    elif any(k in low for k in ("vivo", "iqoo")):
        make = "vivo"
        software = "Funtouch OS 14"
        focal = (58, 10)
        fnumber = (175, 100)
        lens = f"{clean_model} main camera"
    elif any(k in low for k in ("moto", "motorola")):
        make = "motorola"
        software = "Android 14"
        focal = (55, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"
    elif "nothing" in low:
        make = "Nothing"
        software = "Nothing OS 2.6"
        focal = (55, 10)
        fnumber = (188, 100)
        lens = f"{clean_model} main camera"
    elif any(k in low for k in ("sony", "xperia", "ilce")):
        make = "Sony"
        software = "Android 14"
        focal = (60, 10)
        fnumber = (19, 10)
        lens = f"{clean_model} camera"
    elif "canon" in low:
        make = "Canon"
        software = "Firmware Version 1.4.0"
        focal = (50, 1)
        fnumber = (28, 10)
        lens = "RF24-70mm F2.8 L IS USM"
    elif "nikon" in low:
        make = "NIKON CORPORATION"
        software = "Ver.2.00"
        focal = (50, 1)
        fnumber = (18, 10)
        lens = "NIKKOR Z 50mm f/1.8 S"
    else:
        parts = clean_model.split()
        make = parts[0] if parts else "Smartphone"
        software = "Android 14"
        focal = (56, 10)
        fnumber = (18, 10)
        lens = f"{clean_model} main camera"

    if make_override:
        make = make_override.strip()

    return {
        "make": make,
        "model": clean_model,
        "software": software,
        "lens": lens,
        "focal": focal,
        "fnumber": fnumber,
        "isos": [50, 64, 80, 100, 125, 160, 200, 320, 400],
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _deg_to_dms_rational(decimal_deg: float) -> tuple[IFDRational, IFDRational, IFDRational]:
    val = abs(decimal_deg)
    deg = int(val)
    min_float = (val - deg) * 60.0
    minute = int(min_float)
    sec = round((min_float - minute) * 60.0, 2)
    return (
        IFDRational(deg, 1),
        IFDRational(minute, 1),
        IFDRational(int(round(sec * 100)), 100),
    )


def parse_gps(gps_str: str) -> tuple[float, float]:
    parts = [p.strip() for p in gps_str.replace(";", ",").split(",")]
    if len(parts) != 2:
        raise ValueError("GPS має бути у форматі 'lat,lon', наприклад: 50.4501,30.5234")
    lat, lon = float(parts[0]), float(parts[1])
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("Координати GPS виходять за допустимі межі.")
    return lat, lon


def random_datetime_str(days_back: int = 365) -> str:
    now = dt.datetime.now()
    delta = dt.timedelta(
        days=random.randint(1, max(1, days_back)),
        hours=random.randint(0, 23),
        minutes=random.randint(0, 59),
        seconds=random.randint(0, 59),
    )
    return (now - delta).strftime("%Y:%m:%d %H:%M:%S")


def normalize_datetime_str(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if v == "now":
        return dt.datetime.now().strftime("%Y:%m:%d %H:%M:%S")
    if v == "random":
        return random_datetime_str()
    cleaned = value.strip().replace("-", ":").replace("/", ":")
    if len(cleaned) == 10:
        cleaned += " 12:00:00"
    dt.datetime.strptime(cleaned, "%Y:%m:%d %H:%M:%S")
    return cleaned


def _write_gps_ifd(exif: Image.Exif, lat: float, lon: float) -> None:
    gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps_ifd[ExifTags.GPS.GPSLatitudeRef] = "N" if lat >= 0 else "S"
    gps_ifd[ExifTags.GPS.GPSLatitude] = _deg_to_dms_rational(lat)
    gps_ifd[ExifTags.GPS.GPSLongitudeRef] = "E" if lon >= 0 else "W"
    gps_ifd[ExifTags.GPS.GPSLongitude] = _deg_to_dms_rational(lon)


def _apply_profile_to_exif(
    exif: Image.Exif,
    prof: dict[str, Any],
    dt_str: str,
    custom_overrides: dict[str, Any] | None = None,
    add_random_gps: bool = False,
) -> None:
    overrides = custom_overrides or {}
    exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)

    exp_den = random.choice([60, 100, 125, 250, 500, 1000, 2000])
    iso_val = int(overrides["iso"]) if overrides.get("iso") is not None else random.choice(prof["isos"])

    exif[ExifTags.Base.Make] = str(overrides.get("make") or prof["make"])
    exif[ExifTags.Base.Model] = str(overrides.get("model") or prof["model"])
    exif[ExifTags.Base.Software] = str(overrides.get("software") or prof["software"])
    exif[ExifTags.Base.Orientation] = 1
    exif[ExifTags.Base.DateTime] = dt_str

    if overrides.get("artist"):
        exif[ExifTags.Base.Artist] = str(overrides["artist"])
    if overrides.get("copyright"):
        exif[ExifTags.Base.Copyright] = str(overrides["copyright"])
    if overrides.get("description"):
        exif[ExifTags.Base.ImageDescription] = str(overrides["description"])

    exif_ifd[ExifTags.Base.DateTimeOriginal] = dt_str
    exif_ifd[ExifTags.Base.DateTimeDigitized] = dt_str
    exif_ifd[ExifTags.Base.LensModel] = str(overrides.get("lens") or prof["lens"])
    exif_ifd[ExifTags.Base.ExposureTime] = IFDRational(1, exp_den)

    if overrides.get("fnumber") is not None:
        fnum = float(overrides["fnumber"])
        exif_ifd[ExifTags.Base.FNumber] = IFDRational(int(round(fnum * 100)), 100)
    else:
        exif_ifd[ExifTags.Base.FNumber] = IFDRational(*prof["fnumber"])

    if overrides.get("focal") is not None:
        foc = float(overrides["focal"])
        exif_ifd[ExifTags.Base.FocalLength] = IFDRational(int(round(foc * 100)), 100)
    else:
        exif_ifd[ExifTags.Base.FocalLength] = IFDRational(*prof["focal"])

    exif_ifd[ExifTags.Base.ISOSpeedRatings] = iso_val
    exif_ifd[ExifTags.Base.ColorSpace] = 1

    if overrides.get("gps"):
        gps_val = overrides["gps"]
        lat, lon = parse_gps(gps_val) if isinstance(gps_val, str) else (float(gps_val[0]), float(gps_val[1]))
        _write_gps_ifd(exif, lat, lon)
    elif add_random_gps:
        base_lat, base_lon = random.choice(RANDOM_LOCATIONS)
        lat = base_lat + random.uniform(-0.04, 0.04)
        lon = base_lon + random.uniform(-0.04, 0.04)
        _write_gps_ifd(exif, lat, lon)


def build_exif_bytes(
    mode: str,
    custom_meta: dict[str, Any] | None = None,
    phone_model: str | None = None,
    add_random_gps: bool = False,
    date_interval: float = DEFAULT_DATE_INTERVAL_MIN,
    date_source: str = "random",
    fixed_datetime: str | None = None,
    state_path: Path = STATE_FILE,
) -> tuple[bytes | None, str | None, int]:
    """
    Повертає (exif_bytes, datetime_str, seconds_remaining_for_date).
    Для mode == 'strip' повертає (None, None, 0).
    """
    if mode == "strip":
        return None, None, 0

    exif = Image.Exif()
    meta = custom_meta or {}
    remaining = 0

    if mode == "phone":
        model_name = phone_model or meta.get("model") or "iPhone 16 Pro"
        prof = infer_phone_profile(str(model_name), make_override=meta.get("make"))
        if fixed_datetime:
            dt_str = fixed_datetime
        elif meta.get("datetime"):
            dt_str = normalize_datetime_str(meta.get("datetime")) or random_datetime_str()
        else:
            dt_str, remaining = get_interval_datetime(
                interval_minutes=date_interval,
                source=date_source,
                state_path=state_path,
            )
        _apply_profile_to_exif(exif, prof, dt_str, custom_overrides=meta, add_random_gps=add_random_gps)
        return exif.tobytes(), dt_str, remaining

    if mode == "random":
        prof = random.choice(CAMERA_PROFILES)
        if fixed_datetime:
            dt_str = fixed_datetime
        else:
            dt_str, remaining = get_interval_datetime(
                interval_minutes=date_interval,
                source=date_source,
                state_path=state_path,
            )
        _apply_profile_to_exif(exif, prof, dt_str, custom_overrides=meta, add_random_gps=add_random_gps)
        return exif.tobytes(), dt_str, remaining

    if mode == "custom":
        exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
        exif[ExifTags.Base.Orientation] = 1

        if meta.get("make"):
            exif[ExifTags.Base.Make] = str(meta["make"])
        if meta.get("model"):
            exif[ExifTags.Base.Model] = str(meta["model"])
            if not meta.get("make"):
                exif[ExifTags.Base.Make] = infer_phone_profile(str(meta["model"]))["make"]
        if meta.get("software"):
            exif[ExifTags.Base.Software] = str(meta["software"])
        if meta.get("artist"):
            exif[ExifTags.Base.Artist] = str(meta["artist"])
        if meta.get("copyright"):
            exif[ExifTags.Base.Copyright] = str(meta["copyright"])
        if meta.get("description"):
            exif[ExifTags.Base.ImageDescription] = str(meta["description"])

        if fixed_datetime:
            dt_str = fixed_datetime
        elif meta.get("datetime") and str(meta.get("datetime")).strip().lower() != "auto":
            dt_str = normalize_datetime_str(meta.get("datetime"))
        else:
            dt_str, remaining = get_interval_datetime(
                interval_minutes=date_interval,
                source=date_source,
                state_path=state_path,
            )

        if dt_str:
            exif[ExifTags.Base.DateTime] = dt_str
            exif_ifd[ExifTags.Base.DateTimeOriginal] = dt_str
            exif_ifd[ExifTags.Base.DateTimeDigitized] = dt_str

        if meta.get("lens"):
            exif_ifd[ExifTags.Base.LensModel] = str(meta["lens"])
        if meta.get("iso") is not None:
            exif_ifd[ExifTags.Base.ISOSpeedRatings] = int(meta["iso"])
        if meta.get("fnumber") is not None:
            fnum = float(meta["fnumber"])
            exif_ifd[ExifTags.Base.FNumber] = IFDRational(int(round(fnum * 100)), 100)
        if meta.get("focal") is not None:
            foc = float(meta["focal"])
            exif_ifd[ExifTags.Base.FocalLength] = IFDRational(int(round(foc * 100)), 100)

        gps_val = meta.get("gps")
        if gps_val:
            lat, lon = parse_gps(gps_val) if isinstance(gps_val, str) else (float(gps_val[0]), float(gps_val[1]))
            _write_gps_ifd(exif, lat, lon)
        elif add_random_gps:
            base_lat, base_lon = random.choice(RANDOM_LOCATIONS)
            _write_gps_ifd(
                exif,
                base_lat + random.uniform(-0.04, 0.04),
                base_lon + random.uniform(-0.04, 0.04),
            )

        return exif.tobytes(), dt_str, remaining

    raise ValueError(f"Невідомий режим метаданих: {mode}")


def _rotate_and_crop_safe(img: Image.Image, angle_deg: float) -> Image.Image:
    """Повертає зображення на малий кут і обрізає кути, щоб не було чорних рамок."""
    if abs(angle_deg) < 1e-4:
        return img
    w, h = img.size
    rad = math.radians(abs(angle_deg))
    sin_a = math.sin(rad)
    new_w = int(w - h * sin_a - 2)
    new_h = int(h - w * sin_a - 2)
    if new_w < 16 or new_h < 16:
        return img
    rotated = img.rotate(angle_deg, resample=Image.Resampling.BICUBIC, expand=False)
    left = (w - new_w) // 2
    top = (h - new_h) // 2
    return rotated.crop((left, top, left + new_w, top + new_h))


def uniquify_pixels(
    img: Image.Image,
    strength: str = "medium",
    flip: bool = False,
    keep_size: bool = False,
    darken: float | None = None,
) -> Image.Image:
    """
    Виконує візуально природну унікалізацію пікселів:
    мікро-поворот, мікро-кроп, легке затемнення + гамма + мікро-зсув RGB-каналів (щоб не трекалось по кольорам),
    непомітний шум та повне відсікання старого контейнера/метаданих.
    """
    orig_size = img.size
    has_alpha = img.mode in ("RGBA", "LA")

    alpha = img.getchannel("A") if has_alpha else None
    work = img.convert("RGB")

    preset = STRENGTH_PRESETS.get(strength)
    if preset is not None:
        if flip:
            work = ImageOps.mirror(work)
            if alpha is not None:
                alpha = ImageOps.mirror(alpha)

        if preset["rotate_max"] > 0:
            angle = random.uniform(-preset["rotate_max"], preset["rotate_max"])
            if abs(angle) >= 0.08:
                work = _rotate_and_crop_safe(work, angle)
                if alpha is not None:
                    alpha = _rotate_and_crop_safe(alpha, angle)

        w, h = work.size
        left = max(1, int(w * random.uniform(preset["crop_min"], preset["crop_max"])))
        right = max(1, int(w * random.uniform(preset["crop_min"], preset["crop_max"])))
        top = max(1, int(h * random.uniform(preset["crop_min"], preset["crop_max"])))
        bottom = max(1, int(h * random.uniform(preset["crop_min"], preset["crop_max"])))
        if w - left - right > 16 and h - top - bottom > 16:
            box = (left, top, w - right, h - bottom)
            work = work.crop(box)
            if alpha is not None:
                alpha = alpha.crop(box)

        if keep_size:
            work = work.resize(orig_size, resample=Image.Resampling.LANCZOS)
            if alpha is not None:
                alpha = alpha.resize(orig_size, resample=Image.Resampling.LANCZOS)

        # Легке затемнення, щоб зсунути яскравість і гістограму кольорів
        if darken is not None:
            darken_amt = max(0.0, min(0.5, float(darken)))
        else:
            darken_amt = random.uniform(*preset["darken_range"])
        work = ImageEnhance.Brightness(work).enhance(1.0 - darken_amt)

        work = ImageEnhance.Contrast(work).enhance(
            1.0 + random.uniform(-preset["contrast"], preset["contrast"])
        )
        work = ImageEnhance.Color(work).enhance(
            1.0 + random.uniform(-preset["color"], preset["color"])
        )
        work = ImageEnhance.Sharpness(work).enhance(
            1.0 + random.uniform(-preset["sharpness"], preset["sharpness"])
        )

        # Нелінійна гамма + мікро-зсув балансу R/G/B каналів (ламає колірні гістограми) + легкий шум
        arr_f = np.asarray(work, dtype=np.float32) / 255.0
        if darken is None:
            gamma = random.uniform(*preset["gamma_range"])
            arr_f = np.power(np.clip(arr_f, 0.0, 1.0), gamma)
        elif darken > 0:
            gamma = 1.0 + min(0.12, darken_amt * 0.25)
            arr_f = np.power(np.clip(arr_f, 0.0, 1.0), gamma)

        ch_shift = preset["channel_shift"]
        rgb_mult = np.array(
            [
                1.0 + random.uniform(-ch_shift, ch_shift),
                1.0 + random.uniform(-ch_shift, ch_shift),
                1.0 + random.uniform(-ch_shift, ch_shift),
            ],
            dtype=np.float32,
        )
        arr_f = arr_f * rgb_mult * 255.0

        rng = np.random.default_rng()
        noise = rng.normal(0.0, preset["noise_sigma"], size=arr_f.shape).astype(np.float32)
        arr = np.clip(np.rint(arr_f + noise), 0, 255).astype(np.uint8)
        clean = Image.fromarray(arr, mode="RGB")
    else:
        arr = np.asarray(work, dtype=np.uint8).copy()
        clean = Image.fromarray(arr, mode="RGB")

    if alpha is not None:
        clean_alpha = Image.fromarray(np.asarray(alpha, dtype=np.uint8).copy(), mode="L")
        clean.putalpha(clean_alpha)

    return clean


def resolve_output_format(src_path: Path, fmt: str) -> tuple[str, str]:
    """
    Повертає (PIL_FORMAT, extension).
    auto (за замовчуванням): автоматично конвертує .webp -> .jpg одразу після чистки метаданих,
    інші формати зберігає без змін.
    """
    f = fmt.lower().strip()
    ext = src_path.suffix.lower()
    if f == "auto":
        if ext == ".webp":
            return "JPEG", ".jpg"
        mapping = {
            ".jpg": ("JPEG", ".jpg"),
            ".jpeg": ("JPEG", ".jpg"),
            ".png": ("PNG", ".png"),
            ".bmp": ("BMP", ".bmp"),
            ".tif": ("TIFF", ".tiff"),
            ".tiff": ("TIFF", ".tiff"),
        }
        return mapping.get(ext, ("JPEG", ".jpg"))
    if f == "keep":
        mapping = {
            ".jpg": ("JPEG", ".jpg"),
            ".jpeg": ("JPEG", ".jpg"),
            ".png": ("PNG", ".png"),
            ".webp": ("WEBP", ".webp"),
            ".bmp": ("BMP", ".bmp"),
            ".tif": ("TIFF", ".tiff"),
            ".tiff": ("TIFF", ".tiff"),
        }
        return mapping.get(ext, ("JPEG", ".jpg"))
    if f in ("jpg", "jpeg"):
        return "JPEG", ".jpg"
    if f == "png":
        return "PNG", ".png"
    if f == "webp":
        return "WEBP", ".webp"
    raise ValueError(f"Непідтримуваний формат виводу: {fmt}")


def process_one_image(
    src_path: Path,
    dst_path: Path,
    strength: str = "medium",
    meta_mode: str = "strip",
    custom_meta: dict[str, Any] | None = None,
    phone_model: str | None = None,
    add_random_gps: bool = False,
    date_interval: float = DEFAULT_DATE_INTERVAL_MIN,
    date_source: str = "random",
    fixed_datetime: str | None = None,
    flip: bool = False,
    keep_size: bool = False,
    darken: float | None = None,
    out_format: str = "auto",
    quality: int | None = None,
    sync_mtime: bool = False,
    state_path: Path = STATE_FILE,
) -> dict[str, Any]:
    pil_fmt, _ = resolve_output_format(src_path, out_format)
    converted_webp = src_path.suffix.lower() == ".webp" and pil_fmt == "JPEG"

    with Image.open(src_path) as raw:
        oriented = ImageOps.exif_transpose(raw)
        result_img = uniquify_pixels(
            oriented,
            strength=strength,
            flip=flip,
            keep_size=keep_size,
            darken=darken,
        )

    if pil_fmt == "JPEG" and result_img.mode != "RGB":
        bg = Image.new("RGB", result_img.size, (255, 255, 255))
        if result_img.mode == "RGBA":
            bg.paste(result_img, mask=result_img.getchannel("A"))
        else:
            bg.paste(result_img.convert("RGB"))
        result_img = bg

    exif_bytes, dt_str, remaining = build_exif_bytes(
        mode=meta_mode,
        custom_meta=custom_meta,
        phone_model=phone_model,
        add_random_gps=add_random_gps,
        date_interval=date_interval,
        date_source=date_source,
        fixed_datetime=fixed_datetime,
        state_path=state_path,
    )

    save_kwargs: dict[str, Any] = {}
    preset = STRENGTH_PRESETS.get(strength)
    if pil_fmt in ("JPEG", "WEBP"):
        if quality is not None:
            q = quality
        elif preset is not None:
            q = random.randint(*preset["quality_range"])
        else:
            q = 95
        save_kwargs["quality"] = q
        if pil_fmt == "JPEG":
            save_kwargs["optimize"] = True
            save_kwargs["subsampling"] = random.choice([0, 1]) if preset else 0
    elif pil_fmt == "PNG":
        save_kwargs["optimize"] = True

    if exif_bytes is not None and pil_fmt in ("JPEG", "PNG", "WEBP", "TIFF"):
        save_kwargs["exif"] = exif_bytes

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    result_img.save(dst_path, format=pil_fmt, **save_kwargs)

    # Синхронізуємо дату створення і змінення файлу Windows (якщо sync_mtime увімкнено)
    if sync_mtime:
        file_dt = dt_str
        if not file_dt:
            file_dt, remaining = get_interval_datetime(
                interval_minutes=date_interval,
                source=date_source,
                state_path=state_path,
            )
            dt_str = file_dt
        if file_dt:
            set_file_timestamps(dst_path, file_dt)

    return {
        "src": src_path,
        "dst": dst_path,
        "size": result_img.size,
        "format": pil_fmt,
        "converted_webp": converted_webp,
        "sha256_before": sha256_file(src_path),
        "sha256_after": sha256_file(dst_path),
        "meta_mode": meta_mode,
        "datetime": dt_str,
        "date_remaining_sec": remaining,
    }


def inspect_image(path: Path) -> None:
    if not path.is_file():
        print(f"[Помилка] Файл не знайдено: {path}")
        return
    with Image.open(path) as img:
        print("=" * 60)
        print(f"Файл:       {path}")
        print(f"Формат:     {img.format} | Розмір: {img.size[0]}x{img.size[1]} | Режим: {img.mode}")
        print(f"Розмір (Б): {path.stat().st_size:,}")
        print(f"SHA-256:    {sha256_file(path)}")

        meta_keys = [
            k for k in img.info.keys()
            if k not in ("jfif", "jfif_version", "jfif_unit", "jfif_density", "dpi", "exif", "loop", "background")
        ]
        print(f"Інші мета-ключі контейнера: {meta_keys if meta_keys else 'НЕМАЄ (чисто)'}")

        exif = img.getexif()
        if not exif:
            print("EXIF:       НЕМАЄ (повністю очищено)")
        else:
            print("EXIF (Основні теги):")
            for tag_id, val in exif.items():
                name = ExifTags.TAGS.get(tag_id, f"Tag_{tag_id}")
                if name in ("ExifOffset", "GPSInfo"):
                    continue
                print(f"  - {name}: {val}")

            exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
            if exif_ifd:
                print("EXIF (Деталі камери):")
                for tag_id, val in exif_ifd.items():
                    name = ExifTags.TAGS.get(tag_id, f"Tag_{tag_id}")
                    print(f"  - {name}: {val}")

            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            if gps_ifd:
                print("EXIF (GPS):")
                for tag_id, val in gps_ifd.items():
                    name = ExifTags.GPSTAGS.get(tag_id, f"GPS_{tag_id}")
                    print(f"  - {name}: {val}")
        print("=" * 60)


def collect_images(target: Path, recursive: bool = False) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        it = target.rglob("*") if recursive else target.glob("*")
        return sorted(p for p in it if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
    raise FileNotFoundError(f"Шлях не знайдено: {target}")


def ensure_default_dirs() -> None:
    DEFAULT_INPUT_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def unique_available_path(dst: Path) -> Path:
    """Якщо файл з таким ім'ям вже існує, додає _2, _3, ... щоб не перезаписувати готові фото."""
    if not dst.exists():
        return dst
    stem = dst.stem
    suffix = dst.suffix
    parent = dst.parent
    idx = 2
    while True:
        candidate = parent / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def build_dst_path(
    src_file: Path,
    base_input: Path,
    out_dir: Path | None,
    copy_idx: int,
    total_copies: int,
    out_format: str,
    in_place: bool,
) -> Path:
    _, ext = resolve_output_format(src_file, out_format)
    if in_place and total_copies == 1:
        return src_file.with_suffix(ext)

    base_out = out_dir if out_dir is not None else DEFAULT_OUTPUT_DIR

    if base_input.is_dir():
        rel_parent = src_file.parent.relative_to(base_input)
        target_dir = base_out / rel_parent
    else:
        target_dir = base_out

    if total_copies > 1:
        candidate = target_dir / f"{src_file.stem}_u{copy_idx}{ext}"
    else:
        candidate = target_dir / f"{src_file.stem}{ext}"
    return unique_available_path(candidate)


def wait_until_file_ready(path: Path, timeout_sec: float = 10.0) -> bool:
    """Чекає, поки файл повністю скопіюється у папку (розмір перестав змінюватись)."""
    deadline = time.time() + timeout_sec
    last_size = -1
    stable_ticks = 0
    while time.time() < deadline:
        if not path.is_file():
            return False
        try:
            size = path.stat().st_size
            if size > 0 and size == last_size:
                stable_ticks += 1
                if stable_ticks >= 2:
                    with path.open("rb"):
                        return True
            else:
                stable_ticks = 0
                last_size = size
        except OSError:
            stable_ticks = 0
        time.sleep(0.25)
    return path.is_file()


def watch_folder(
    input_dir: Path,
    output_dir: Path,
    strength: str = "medium",
    meta_mode: str = "strip",
    custom_meta: dict[str, Any] | None = None,
    phone_model: str | None = None,
    add_random_gps: bool = False,
    date_interval: float = DEFAULT_DATE_INTERVAL_MIN,
    date_source: str = "random",
    flip: bool = False,
    keep_size: bool = False,
    darken: float | None = None,
    out_format: str = "auto",
    quality: int | None = None,
    sync_mtime: bool = False,
    copies: int = 1,
    delete_source: bool = False,
    recursive: bool = False,
    poll_interval: float = 1.0,
) -> None:
    """
    Постійно стежить за папкою `input_dir` (Photo) і автоматично обробляє кожне нове фото
    у папку `output_dir` (Ready Photo).
    """
    input_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 64)
    print("   АВТО-РЕЖИМ СТЕЖЕННЯ ЗА ПАПКОЮ")
    print("=" * 64)
    print(f"  Вхідна папка (кидайте сюди):  {input_dir}")
    print(f"  Готові фото зберігаються у:   {output_dir}")
    print(f"  Метадані: {meta_mode}" + (f" ({phone_model})" if meta_mode == "phone" and phone_model else ""))
    print(f"  Унікалізація: {strength} | Формат: {out_format} (WebP -> JPG)")
    print(f"  Видаляти оригінал з Photo після обробки: {'ТАК' if delete_source else 'НІ'}")
    print("-" * 64)
    print("  Очікую фото... Натисніть Ctrl+C для зупинки.\n")

    seen: dict[Path, tuple[int, int]] = {}
    copies = max(1, copies)

    # При старті пропускаємо файли, які вже мають готову версію у Ready Photo (щоб не плодити _2 при перезапуску)
    if not delete_source and copies == 1:
        for existing in collect_images(input_dir, recursive=recursive):
            try:
                _, ext = resolve_output_format(existing, out_format)
                rel_parent = existing.parent.relative_to(input_dir)
                expected_out = output_dir / rel_parent / f"{existing.stem}{ext}"
                if expected_out.is_file() and expected_out.stat().st_mtime >= existing.stat().st_mtime:
                    st_ex = existing.stat()
                    seen[existing] = (st_ex.st_size, st_ex.st_mtime_ns)
            except OSError:
                pass
        if seen:
            print(f"  [Інфо] Вже оброблено раніше (пропущено при старті): {len(seen)} файл(ів).")

    try:
        while True:
            files = collect_images(input_dir, recursive=recursive)
            for f in files:
                try:
                    st = f.stat()
                except OSError:
                    continue
                sig = (st.st_size, st.st_mtime_ns)
                if seen.get(f) == sig:
                    continue

                if not wait_until_file_ready(f):
                    continue

                try:
                    st_after = f.stat()
                    sig = (st_after.st_size, st_after.st_mtime_ns)
                    for i in range(1, copies + 1):
                        dst = build_dst_path(
                            src_file=f,
                            base_input=input_dir,
                            out_dir=output_dir,
                            copy_idx=i,
                            total_copies=copies,
                            out_format=out_format,
                            in_place=False,
                        )
                        info = process_one_image(
                            src_path=f,
                            dst_path=dst,
                            strength=strength,
                            meta_mode=meta_mode,
                            custom_meta=custom_meta,
                            phone_model=phone_model,
                            add_random_gps=add_random_gps,
                            date_interval=date_interval,
                            date_source=date_source,
                            flip=flip,
                            keep_size=keep_size,
                            darken=darken,
                            out_format=out_format,
                            quality=quality,
                            sync_mtime=sync_mtime,
                        )
                        conv_part = " [WEBP -> JPG]" if info.get("converted_webp") else ""
                        dt_part = f" | дата={info['datetime']}" if info.get("datetime") else ""
                        print(
                            f"[ГОТОВО]{conv_part} {f.name} -> {dst.name} | "
                            f"{info['size'][0]}x{info['size'][1]} | meta={meta_mode}{dt_part}"
                        )
                    if delete_source:
                        f.unlink(missing_ok=True)
                    else:
                        seen[f] = sig
                except Exception as exc:
                    print(f"[Помилка] Не вдалося обробити {f.name}: {exc}")
                    seen[f] = sig

            # Прибираємо зі списку вже видалені файли
            for old_path in list(seen.keys()):
                if not old_path.exists():
                    seen.pop(old_path, None)

            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("\n[Зупинено] Стеження завершено.")


def prompt_custom_meta() -> dict[str, Any]:
    print("\nВведіть нові метадані (залиште порожнім, щоб пропустити поле):")
    meta: dict[str, Any] = {}
    fields = [
        ("make", "Виробник (Make, напр. Apple — або порожньо для автовизначення)"),
        ("model", "Модель телефону/камери (Model, напр. iPhone 16 Pro)"),
        ("software", "ПЗ (Software, напр. 18.1.1)"),
        ("lens", "Об'єктив (LensModel)"),
        ("artist", "Автор (Artist)"),
        ("copyright", "Копірайт (Copyright)"),
        ("description", "Опис (ImageDescription)"),
        ("datetime", "Дата (YYYY:MM:DD HH:MM:SS, 'now' або Enter = авто-зміна раз на 10 хв)"),
        ("gps", "GPS координати (lat,lon, напр. 50.4501,30.5234)"),
        ("iso", "ISO (ціле число, напр. 100)"),
        ("fnumber", "Діафрагма FNumber (напр. 1.8)"),
        ("focal", "Фокусна відстань мм (напр. 24)"),
    ]
    for key, label in fields:
        val = input(f"  {label}: ").strip()
        if val:
            meta[key] = val
    return meta


def print_timer_banner() -> None:
    state = load_state()
    cached_dt = state.get("datetime")
    updated_at = float(state.get("updated_at", 0.0))
    interval_min = float(state.get("interval_minutes", DEFAULT_DATE_INTERVAL_MIN))
    last_phone = state.get("last_phone_model")
    if last_phone:
        label = "Без метаданих" if last_phone == "__STRIP__" else last_phone
        print(f"  Останній вибір: {label}")
    if cached_dt:
        remaining = int(math.ceil(interval_min * 60.0 - (time.time() - updated_at)))
        if remaining > 0:
            print(f"Активна дата EXIF: {cached_dt} (зміниться через {format_remaining(remaining)})")
        else:
            print("Активна дата EXIF: термін 10 хв вийшов — при наступній обробці згенерується нова дата.")


def _parse_darken_input(raw: str, default_pct: float = 6.0) -> float:
    """
    Приймає відсотки ('6', '6%', '10', '0') або дріб ('0.06') і повертає частку 0.0..0.5.
    """
    cleaned = raw.strip().replace("%", "").replace(",", ".")
    if not cleaned:
        return max(0.0, min(0.5, default_pct / 100.0))
    val = float(cleaned)
    if val < 0:
        val = 0.0
    if val >= 1.0:
        return min(0.5, val / 100.0)
    # Якщо користувач ввів, напр. 0.5 -> трактуємо як 0.5% або 50%?
    # Для зручності: значення <= 0.5 сприймаємо як частку (0.06 = 6%), > 0.5 як відсотки (1 = 1%)
    if val <= 0.5 and "." in cleaned:
        return val
    return min(0.5, val / 100.0)


def interactive_mode() -> None:
    ensure_default_dirs()
    state = load_state()
    last_phone = str(state.get("last_phone_model") or PHONE_MENU_PRESETS[0])
    last_darken_pct = float(state.get("last_darken_pct", 6.0))

    print("=" * 64)
    print("   UNIQ-PHOTO — Photo -> Ready Photo (WebP -> JPG)")
    print("=" * 64)
    print(f"  Вхідна папка:  {DEFAULT_INPUT_DIR}")
    print(f"  Готові фото:   {DEFAULT_OUTPUT_DIR}")
    print_timer_banner()
    print("-" * 64)

    # КРОК 1: Вибір телефону
    print("1) Оберіть телефон (введіть номер або свою модель вручну):")
    for idx, name in enumerate(PHONE_MENU_PRESETS, start=1):
        print(f"     {idx}. {name}")
    print("     8. Повністю БЕЗ метаданих (чисті фото)")
    print("     9. Сервіс (перевірити метадані / скинути таймер дати)")
    print("     0. Вихід")

    phone_in = input(f"\n   Телефон або номер [{last_phone}]: ").strip()
    if phone_in == "0":
        return

    if phone_in == "9":
        print("\nСервісні дії:")
        print("  1. Перевірити метадані та дати фото (inspect)")
        print("  2. Примусово змінити базову дату зараз (скинути 10-хв таймер)")
        svc = input("  Оберіть [1]: ").strip() or "1"
        if svc == "2":
            src_choice = input("  Тип нової дати [random / now] (Enter = random): ").strip().lower()
            src = "now" if src_choice == "now" else "random"
            new_dt, rem = get_interval_datetime(DEFAULT_DATE_INTERVAL_MIN, source=src, force_reset=True)
            print(f"[OK] Нова базова дата: {new_dt} (діятиме {format_remaining(rem)})")
        else:
            raw_p = input(f"  Шлях до фото або папки (Enter = '{DEFAULT_OUTPUT_DIR}'): ").strip().strip('"').strip("'")
            t_path = Path(raw_p) if raw_p else DEFAULT_OUTPUT_DIR
            for img_path in collect_images(t_path):
                inspect_image(img_path)
        return

    meta_mode = "phone"
    phone_model: str | None = None
    if not phone_in:
        if last_phone == "__STRIP__":
            meta_mode = "strip"
        else:
            phone_model = last_phone
    elif phone_in == "8":
        meta_mode = "strip"
        state["last_phone_model"] = "__STRIP__"
        save_state(state)
    elif phone_in.isdigit() and 1 <= int(phone_in) <= len(PHONE_MENU_PRESETS):
        phone_model = PHONE_MENU_PRESETS[int(phone_in) - 1]
    else:
        phone_model = phone_in

    if meta_mode == "phone" and phone_model:
        state["last_phone_model"] = phone_model
        save_state(state)
        prof = infer_phone_profile(phone_model)
        print(f"   -> Обрано: {prof['make']} | {prof['model']}")
    else:
        print("   -> Обрано: Повністю БЕЗ метаданих (чисті фото)")

    # КРОК 2: Вибір сили затемнення
    print("\n2) Скільки затемнення (у %, щоб не трекалось по кольорам):")
    print("     0 — без затемнення | 3 — легке | 6 — середнє | 10 — помітне | 15 — сильне")
    darken_raw = input(f"   Введіть відсоток [{last_darken_pct:g}%]: ").strip()
    try:
        darken_frac = _parse_darken_input(darken_raw, default_pct=last_darken_pct)
    except ValueError:
        darken_frac = last_darken_pct / 100.0
    darken_pct = round(darken_frac * 100.0, 1)
    state["last_darken_pct"] = darken_pct
    save_state(state)
    print(f"   -> Затемнення: {darken_pct:g}%")

    # КРОК 3: Разова обробка або авто-стеження
    print("\n3) Як запустити (Photo -> Ready Photo, WebP -> JPG, дата +2..7 сек на фото):")
    print("     1. Обробити всі фото з папки Photo зараз")
    print("     2. Авто-стеження (обробляти нові фото автоматично при додаванні в Photo)")
    run_mode = input("   Ваш вибір [1]: ").strip() or "1"

    del_src = input("   Видаляти оригінали з Photo після обробки? [y/N]: ").strip().lower() in ("y", "yes", "т", "так")

    if run_mode == "2":
        watch_folder(
            input_dir=DEFAULT_INPUT_DIR,
            output_dir=DEFAULT_OUTPUT_DIR,
            strength="medium",
            meta_mode=meta_mode,
            phone_model=phone_model,
            darken=darken_frac,
            out_format="auto",
            sync_mtime=True,
            delete_source=del_src,
        )
        return

    files = collect_images(DEFAULT_INPUT_DIR)
    if not files:
        print(f"\n[Інфо] У папці '{DEFAULT_INPUT_DIR}' немає фото. Додайте файли в Photo і запустіть знову.")
        return

    print(f"\nЗнайдено фото: {len(files)}. Обробка -> '{DEFAULT_OUTPUT_DIR}'...\n")
    done = 0
    last_info: dict[str, Any] | None = None
    for f in files:
        dst = build_dst_path(f, DEFAULT_INPUT_DIR, DEFAULT_OUTPUT_DIR, 1, 1, "auto", in_place=False)
        info = process_one_image(
            src_path=f,
            dst_path=dst,
            strength="medium",
            meta_mode=meta_mode,
            phone_model=phone_model,
            darken=darken_frac,
            out_format="auto",
            sync_mtime=True,
        )
        if del_src:
            f.unlink(missing_ok=True)
        last_info = info
        done += 1
        conv_note = " [WEBP -> JPG]" if info.get("converted_webp") else ""
        date_note = f" | дата створення: {info['datetime']}" if info.get("datetime") else ""
        print(
            f"[OK]{conv_note} {f.name} -> {dst.name}\n"
            f"     {info['size'][0]}x{info['size'][1]} | затемнення={darken_pct:g}%{date_note}"
        )

    print(f"\nГотово! Оброблено фото: {done}. Результати у папці: {DEFAULT_OUTPUT_DIR}")
    if last_info and last_info.get("date_remaining_sec", 0) > 0:
        print(
            f"Базова дата зміниться на нову через {format_remaining(last_info['date_remaining_sec'])} "
            "(а кожне окреме фото відрізняється на 2–7 сек)."
        )


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Унікалізація фото + повне видалення або заміна метаданих (власна модель телефону + дата міняється раз на 10 хв).",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("input", nargs="?", help=f"Шлях до фото або папки (за замовчуванням: {DEFAULT_INPUT_DIR})")
    p.add_argument("-o", "--out", help=f"Папка для збереження результатів (за замовчуванням: {DEFAULT_OUTPUT_DIR})")
    p.add_argument("-w", "--watch", action="store_true", help="Авто-режим: постійно стежити за папкою Photo і зберігати готові у Ready Photo")
    p.add_argument("--delete-source", action="store_true", help="Видаляти оригінал із папки входу після успішної обробки")
    p.add_argument("-r", "--recursive", action="store_true", help="Шукати фото у підпапках")
    p.add_argument("--in-place", action="store_true", help="Перезаписати оригінальні файли (лише коли --copies 1)")
    p.add_argument("--inspect", action="store_true", help="Лише показати метадані та SHA-256 без змін")

    # Унікалізація
    p.add_argument(
        "-s", "--strength",
        choices=["none", "light", "medium", "strong"],
        default="medium",
        help="Сила унікалізації пікселів (none = тільки робота з метаданими). За замовчуванням: medium",
    )
    p.add_argument("-c", "--copies", type=int, default=1, help="Кількість унікальних копій на кожне фото")
    p.add_argument("--flip", action="store_true", help="Віддзеркалити фото по горизонталі")
    p.add_argument("--keep-size", action="store_true", help="Зберегти точну початкову роздільну здатність")
    p.add_argument(
        "--darken",
        type=float,
        help="Сила затемнення вручну від 0.0 до 0.5 (напр. 0.08 = -8%%, 0 = вимкнути; за замовчуванням авто за пресетом)",
    )
    p.add_argument(
        "--format",
        dest="out_format",
        choices=["auto", "jpg", "png", "webp", "keep"],
        default="auto",
        help="Формат збереження: auto (за замовчуванням: WebP -> JPG одразу після чистки метаданих), jpg, png, webp, keep",
    )
    p.add_argument("--quality", type=int, help="Фіксована якість JPEG/WEBP (1-100)")

    # Метадані + телефон + інтервал дати
    p.add_argument(
        "-m", "--meta",
        choices=["strip", "phone", "random", "custom"],
        default="strip",
        help=(
            "Режим метаданих:\n"
            "  strip  — повністю видалити всі метадані (за замовчуванням)\n"
            "  phone  — ваша модель телефону (--phone) + реалістичні теги + дата раз на 10 хв\n"
            "  random — випадкова камера + дата раз на 10 хв\n"
            "  custom — власні EXIF-поля"
        ),
    )
    p.add_argument(
        "-p", "--phone",
        help="Модель телефону (напр. 'iPhone 15 Pro', 'Samsung Galaxy S24 Ultra', 'Xiaomi 14'). Автоматично вмикає --meta phone.",
    )
    p.add_argument(
        "--date-interval",
        type=float,
        default=DEFAULT_DATE_INTERVAL_MIN,
        help="Інтервал зміни дати EXIF у хвилинах (за замовчуванням: 10; 0 = міняти на кожному фото).",
    )
    p.add_argument(
        "--date-source",
        choices=["random", "now"],
        default="random",
        help="Звідки брати нову дату кожні N хвилин: random (випадкова) або now (поточний час). За замовчуванням: random.",
    )
    p.add_argument(
        "--reset-date",
        action="store_true",
        help="Примусово згенерувати нову дату зараз (скинути 10-хвилинний таймер).",
    )
    p.add_argument("--random-gps", action="store_true", help="Додати випадкові GPS-координати")
    p.add_argument("--sync-mtime", action="store_true", help="Синхронізувати дату модифікації файлу з EXIF DateTime")
    p.add_argument("--meta-json", help="Шлях до JSON-файлу з кастомними метаданими (автоматично вмикає --meta custom)")

    # Поля для --meta custom / перевизначення у --meta phone
    p.add_argument("--make", help="EXIF Make (напр. Apple)")
    p.add_argument("--model", help="EXIF Model (напр. 'iPhone 16 Pro')")
    p.add_argument("--software", help="EXIF Software (напр. '18.1.1')")
    p.add_argument("--lens", help="EXIF LensModel")
    p.add_argument("--artist", help="EXIF Artist")
    p.add_argument("--copyright", help="EXIF Copyright")
    p.add_argument("--description", help="EXIF ImageDescription")
    p.add_argument("--datetime", help="Фіксована EXIF DateTime ('YYYY:MM:DD HH:MM:SS', 'now' або 'random')")
    p.add_argument("--gps", help="EXIF GPS у форматі 'lat,lon' (напр. '50.4501,30.5234')")
    p.add_argument("--iso", type=int, help="EXIF ISO")
    p.add_argument("--fnumber", type=float, help="EXIF FNumber (напр. 1.8)")
    p.add_argument("--focal", type=float, help="EXIF FocalLength в мм (напр. 24)")
    return p


def main() -> None:
    ensure_default_dirs()
    if len(sys.argv) == 1:
        interactive_mode()
        return

    parser = build_arg_parser()
    args = parser.parse_args()

    if args.reset_date:
        new_dt, rem = get_interval_datetime(
            interval_minutes=args.date_interval,
            source=args.date_source,
            force_reset=True,
        )
        print(f"[OK] Дата оновлена: {new_dt} (наступна зміна через {format_remaining(rem)})")
        if not args.input and not args.watch:
            return

    target = Path(args.input) if args.input else DEFAULT_INPUT_DIR
    out_dir = Path(args.out) if args.out else DEFAULT_OUTPUT_DIR

    if args.inspect:
        for img_path in collect_images(target, recursive=args.recursive):
            inspect_image(img_path)
        return

    custom_meta: dict[str, Any] = {}
    if args.meta_json:
        with Path(args.meta_json).open("r", encoding="utf-8") as f:
            custom_meta.update(json.load(f))
        args.meta = "custom"

    for key in ("make", "model", "software", "lens", "artist", "copyright", "description", "datetime", "gps", "iso", "fnumber", "focal"):
        val = getattr(args, key, None)
        if val is not None:
            custom_meta[key] = val

    if args.phone:
        args.meta = "phone"
        state = load_state()
        state["last_phone_model"] = args.phone
        save_state(state)
    elif custom_meta and args.meta == "strip":
        args.meta = "custom"

    if args.watch:
        watch_folder(
            input_dir=target,
            output_dir=out_dir,
            strength=args.strength,
            meta_mode=args.meta,
            custom_meta=custom_meta,
            phone_model=args.phone,
            add_random_gps=args.random_gps,
            date_interval=args.date_interval,
            date_source=args.date_source,
            flip=args.flip,
            keep_size=args.keep_size,
            darken=args.darken,
            out_format=args.out_format,
            quality=args.quality,
            sync_mtime=args.sync_mtime,
            copies=args.copies,
            delete_source=args.delete_source,
            recursive=args.recursive,
        )
        return

    files = collect_images(target, recursive=args.recursive)
    if not files:
        print(f"[Інфо] У '{target}' зображень не знайдено.")
        return

    copies = max(1, args.copies)
    last_info: dict[str, Any] | None = None
    for f in files:
        for i in range(1, copies + 1):
            dst = build_dst_path(
                src_file=f,
                base_input=target,
                out_dir=out_dir,
                copy_idx=i,
                total_copies=copies,
                out_format=args.out_format,
                in_place=args.in_place,
            )
            info = process_one_image(
                src_path=f,
                dst_path=dst,
                strength=args.strength,
                meta_mode=args.meta,
                custom_meta=custom_meta,
                phone_model=args.phone,
                add_random_gps=args.random_gps,
                date_interval=args.date_interval,
                date_source=args.date_source,
                flip=args.flip,
                keep_size=args.keep_size,
                darken=args.darken,
                out_format=args.out_format,
                quality=args.quality,
                sync_mtime=args.sync_mtime,
            )
            last_info = info
            if args.in_place and copies == 1 and dst != f and dst.is_file():
                f.unlink(missing_ok=True)
            dt_part = f" | date={info['datetime']}" if info.get("datetime") else ""
            conv_part = " [WEBP -> JPG]" if info.get("converted_webp") else ""
            print(
                f"[OK]{conv_part} {f.name} -> {dst} | "
                f"SHA256: {info['sha256_before'][:10]}->{info['sha256_after'][:10]} | "
                f"{info['size'][0]}x{info['size'][1]} | meta={args.meta}{dt_part}"
            )
        if args.delete_source and not args.in_place:
            f.unlink(missing_ok=True)

    if last_info and last_info.get("datetime") and last_info.get("date_remaining_sec", 0) > 0:
        print(
            f"[Інфо] Активна дата {last_info['datetime']} діятиме ще "
            f"{format_remaining(last_info['date_remaining_sec'])}."
        )


if __name__ == "__main__":
    main()
