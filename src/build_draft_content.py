#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_draft_content.py - Utility module for media duration probing and draft content generation.
"""

import os
import re
import subprocess
import sys
import uuid

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def new_id() -> str:
    return str(uuid.uuid4()).upper()


def us(seconds: float) -> int:
    return int(round(seconds * 1_000_000))


def probe_duration_seconds(path: str) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            stderr=subprocess.STDOUT,
        )
        return float(out.decode().strip())
    except (FileNotFoundError, subprocess.CalledProcessError, ValueError):
        raise RuntimeError(
            f"Không thể đo duration của '{path}' bằng ffprobe. Hãy cài đặt ffmpeg/ffprobe."
        )


def probe_resolution(path: str):
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=s=x:p=0",
                path,
            ],
            stderr=subprocess.STDOUT,
        ).decode().strip()
        w, h = out.split("x")
        return int(w), int(h)
    except Exception:
        return 1280, 720
