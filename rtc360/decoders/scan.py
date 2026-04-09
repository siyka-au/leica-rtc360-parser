"""Decode Leica RTC360 .scan files (format=21, SCV6 container).

Each .scan file is one horizontal stripe of a full spherical scan.  A complete
scan station has 6 (coarse) or 41 (fine) slices that together cover ~400°
azimuth × full elevation at 0.096°/pixel.

File layout
-----------
  Bytes  0- 3  'SCV6' magic
  Bytes  4-27  6 × uint32 LE:
                 [0] num_slices    – total .scan files in this Setup
                 [1] rows          – pixel rows in this slice
                 [2] jxrc_size     – byte length of Block A from offset 28
                 [3] cols          – pixel columns in this slice
                 [4] rows          – duplicate
                 [5] reserved
  Bytes 28+    Block A – JXRC container (II 0x01BC)
               → float32 (rows × cols), range in METRES; negative = no-return
  28+jxrc_size Block B header (16 bytes): [cols][rows][0][jpeg_size]
  +16          Block B data – JPEG greyscale intensity (same grid)

JXRC IFD tags (Leica namespace)
--------------------------------
  0xBC80 uint32   width  (cols)
  0xBC81 uint32   height (rows)
  0xBC82 float32  step_x – angular resolution in milli-degrees per column
  0xBC83 float32  step_y – angular resolution in milli-degrees per row
"""

from __future__ import annotations

import io
import struct
from pathlib import Path
from typing import Optional

import imagecodecs
import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def decode_scan(path) -> tuple[np.ndarray, Image.Image, dict]:
    """Decode a .scan file.

    Parameters
    ----------
    path : path-like
        Path to the .scan file.

    Returns
    -------
    range_arr : np.ndarray, shape (rows, cols), dtype float32
        Range in metres.  np.nan for no-return pixels.
    intensity_img : PIL.Image (mode L)
        Greyscale intensity / reflectance image, same spatial grid.
    meta : dict
        'rows', 'cols', 'step_x_mdeg', 'step_y_mdeg',
        'num_slices', 'jxrc_size'.
    """
    data = Path(path).read_bytes()

    if data[:4] != b'SCV6':
        raise ValueError(f"Not an SCV6 scan file: {path}")

    num_slices, rows, jxrc_size, cols, _, _ = struct.unpack_from('<6I', data, 4)

    # Block A – JXRC float32 range image
    range_arr = imagecodecs.jpegxr_decode(bytes(data[28:])).astype(np.float32)
    range_arr[range_arr < 0] = np.nan          # mask no-return

    # IFD metadata (angular resolution)
    ifd = _read_jxrc_ifd(data, tiff_abs=28)

    # Block B – JPEG greyscale intensity
    off_b     = 28 + jxrc_size
    jpeg_size = struct.unpack_from('<I', data, off_b + 12)[0]
    jpeg_raw  = data[off_b + 16 : off_b + 16 + jpeg_size]
    intensity = Image.open(io.BytesIO(jpeg_raw))

    meta = {
        'rows':        rows,
        'cols':        cols,
        'step_x_mdeg': ifd.get('step_x'),
        'step_y_mdeg': ifd.get('step_y'),
        'num_slices':  num_slices,
        'jxrc_size':   jxrc_size,
    }
    return range_arr, intensity, meta


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_jxrc_ifd(data: bytes, tiff_abs: int) -> dict:
    """Read Leica-namespace IFD tags from a JXRC container."""
    ifd_rel = struct.unpack_from('<I', data, tiff_abs + 4)[0]
    ifd_abs = tiff_abs + ifd_rel
    n       = struct.unpack_from('<H', data, ifd_abs)[0]
    out: dict = {}
    for i in range(min(n, 64)):
        ep = ifd_abs + 2 + i * 12
        if ep + 12 > len(data):
            break
        tag = struct.unpack_from('<H', data, ep)[0]
        raw = data[ep + 8 : ep + 12]
        if   tag == 0xBC80: out['width']  = struct.unpack_from('<I', raw)[0]
        elif tag == 0xBC81: out['height'] = struct.unpack_from('<I', raw)[0]
        elif tag == 0xBC82: out['step_x'] = struct.unpack_from('<f', raw)[0]
        elif tag == 0xBC83: out['step_y'] = struct.unpack_from('<f', raw)[0]
    return out
