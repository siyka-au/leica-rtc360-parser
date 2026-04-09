"""Decode Leica RTC360 .cubemap files (format IDs 12/15/16/17/22).

File layout
-----------
  Bytes  0- 3  uint32 LE  0x00000516 (constant)
  Bytes  4- 5  zeros
  Bytes  6- 9  ASCII face label (b'PosY' in all observed files)
  Byte  10     format byte (16 → fmt15/16, 15 → fmt22/12, 20 → fmt17)
  Bytes 11+    payload:
                 JXRC container (II 0x01BC) for formats 12/15/16/22
                 OpenEXR file   (0x762F3101) for format 17

Format-ID semantics
-------------------
  15  JXRC float32 – range in millimetres
  16  JXRC float32 – reflectance 0.0–1.0
  22  JXRC float32 – secondary range or all-NaN (purpose unclear)
  12  unknown encoding (JXRC parse fails)
  17  raw OpenEXR – full-quality HDR multi-channel panorama (~11 MB)
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import imagecodecs
import numpy as np


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def decode_cubemap(path, fmt_id: Optional[int] = None) -> dict:
    """Decode a .cubemap file.

    Parameters
    ----------
    path   : path-like
    fmt_id : int or None
        Format ID from the XML LwpoSlice/@format attribute.  Purely
        informational — used to populate 'fmt_id' in the return dict and
        guides save helpers.  Pass None to auto-detect from file contents.

    Returns
    -------
    dict with keys:
        'fmt_id'       – int or None
        'format_byte'  – byte at file offset 10
        'face_label'   – 4-char ASCII string at offsets 6–9
        'mode'         – 'jxrc' | 'openexr' | 'unknown'
        'array'        – np.ndarray float32, shape (H, W); None for OpenEXR
        'exr_bytes'    – raw OpenEXR bytes; None for JXRC
        'shape'        – (H, W) or None
    """
    data  = Path(path).read_bytes()
    label = data[6:10].decode('latin1', errors='replace')
    b10   = data[10]

    result: dict = {
        'fmt_id':      fmt_id,
        'face_label':  label,
        'format_byte': b10,
        'mode':        'unknown',
        'array':       None,
        'exr_bytes':   None,
        'shape':       None,
    }

    # OpenEXR magic: 0x762F3101
    if data[11:15] == b'\x76\x2f\x31\x01':
        result['mode']      = 'openexr'
        result['exr_bytes'] = bytes(data[11:])
        return result

    # JXRC
    try:
        arr = imagecodecs.jpegxr_decode(bytes(data[11:])).astype(np.float32)
        result['mode']  = 'jxrc'
        result['array'] = arr
        result['shape'] = arr.shape[:2]
    except Exception:
        pass

    return result
