"""Decode Leica RTC360 .thumbnail files (format=18).

File layout
-----------
  Bytes  0- 3  uint32 LE  width  (pixels)
  Bytes  4- 7  uint32 LE  height (pixels)
  Bytes  8-11  uint32 LE  format flag (always 18)
  Bytes 12+    raw RGB bytes, no compression, no row padding
               total = width × height × 3 bytes
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def decode_thumbnail(path) -> tuple[Image.Image, dict]:
    """Decode a .thumbnail file.

    Returns
    -------
    img  : PIL.Image  (mode RGB)
    meta : dict with 'width', 'height', 'format'
    """
    data = Path(path).read_bytes()
    width, height, fmt = struct.unpack_from('<III', data, 0)
    expected = 12 + width * height * 3
    if len(data) < expected:
        raise ValueError(
            f"Truncated thumbnail: expected {expected} bytes, got {len(data)}"
        )
    img  = Image.frombytes('RGB', (width, height), data[12:12 + width * height * 3])
    meta = {'width': width, 'height': height, 'format': fmt}
    return img, meta
