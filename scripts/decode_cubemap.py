#!/usr/bin/env python3
"""Decode a Leica RTC360 .cubemap file to an image.

.cubemap file structure
=======================
Bytes 0- 3  : uint32 LE  – format class ID  (always 0x00000516 in observed data)
Bytes 4- 5  : zeros
Bytes 6- 9  : 4-byte ASCII label  (always b'PosY' in observed data)
Byte  10    : format byte  (16=format 15/16, 15=format 22/12, 20=format 17)
Bytes 11-   : payload, one of:
                JXRC container (magic II 0x01BC)  – see below
                OpenEXR file   (magic 0x762F3101) – for format 17

Format IDs (from Setup XML LwpoSlice/@format attribute)
---------------------------------------------------------
  15  JXRC float32  –  range image in millimetres  (NaN = no-return / sky)
  16  JXRC float32  –  reflectance image  (0.0–1.0 typical range)
  22  JXRC float32  –  secondary range or all-NaN  (exact semantics TBD)
  12  unknown encoding (JXRC parse fails; contents TBD)
  17  OpenEXR       –  full-quality multi-channel panorama

All decoded images are 512 × 512 pixels (for the 5-LOD preview cubemap set).

Usage
-----
  decode_cubemap.py <cubemap_file> [output_dir]

Outputs (in output_dir, default = cubemap's parent):
  <uuid>_range.png          – for format 15 (range normalised 0-200 m → 8-bit)
  <uuid>_reflectance.png    – for format 16 (reflectance 0-1 → 8-bit)
  <uuid>_cubemap.png        – other JXRC formats
  <uuid>.exr                – for format 17 (raw OpenEXR copy)
"""

import sys, struct, pathlib, imagecodecs, numpy as np
from PIL import Image


def decode_cubemap(path, fmt_id=None):
    """Decode a .cubemap file.

    Parameters
    ----------
    path   : path-like  – the .cubemap file
    fmt_id : int or None – format ID from XML (15/16/17/22/12); if None, auto-detect

    Returns
    -------
    result : dict with keys:
        'format_byte'  – byte at offset 10
        'face_label'   – 4-char string at offsets 6-9
        'mode'         – 'jxrc' | 'openexr' | 'unknown'
        'array'        – np.ndarray float32 for JXRC; None for OpenEXR
        'exr_bytes'    – bytes of OpenEXR payload; None for JXRC
        'shape'        – (H, W) or None
    """
    data  = pathlib.Path(path).read_bytes()
    label = data[6:10].decode('latin1', errors='replace')
    b10   = data[10]

    result = {'face_label': label, 'format_byte': b10, 'array': None,
              'exr_bytes': None, 'shape': None, 'mode': 'unknown'}

    # OpenEXR?
    if data[11:15] == b'\x76\x2f\x31\x01':
        result['mode']      = 'openexr'
        result['exr_bytes'] = bytes(data[11:])
        return result

    # JXRC?
    try:
        arr = imagecodecs.jpegxr_decode(bytes(data[11:]))
        result['mode']  = 'jxrc'
        result['array'] = arr
        result['shape'] = arr.shape[:2]
        return result
    except Exception:
        result['mode'] = 'unknown'
        return result


def _save_jxrc(arr, fmt_id, stem, out_dir):
    """Save decoded JXRC float32 array as an appropriate PNG."""
    if fmt_id == 15:  # range in mm
        # clip to 200 m (200000 mm), mask NaN/negative
        valid = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        valid = np.clip(valid, 0, 200_000)
        img   = Image.fromarray((valid / 200_000 * 255).astype(np.uint8))
        out   = out_dir / f"{stem}_range.png"

    elif fmt_id == 16:  # reflectance 0-1
        valid = np.clip(np.nan_to_num(arr, nan=0.0), 0, 1)
        img   = Image.fromarray((valid * 255).astype(np.uint8))
        out   = out_dir / f"{stem}_reflectance.png"

    else:  # generic float normalise
        mn, mx = float(np.nanmin(arr)), float(np.nanmax(arr))
        if mx > mn:
            norm = np.clip((arr - mn) / (mx - mn), 0, 1)
        else:
            norm = np.zeros_like(arr)
        norm = np.nan_to_num(norm, nan=0.0)
        img  = Image.fromarray((norm * 255).astype(np.uint8))
        out  = out_dir / f"{stem}_cubemap.png"

    img.save(str(out))
    return out


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main():
    import argparse

    ap = argparse.ArgumentParser(description="Decode a Leica RTC360 .cubemap file.")
    ap.add_argument("cubemap_file", help="Path to .cubemap file")
    ap.add_argument("output_dir", nargs="?", default=None,
                    help="Output directory (default: cubemap's parent)")
    ap.add_argument("--format", type=int, default=None, dest="fmt_id",
                    help="Format ID from XML (15/16/17/22/12); used for naming")
    args = ap.parse_args()

    cm_path = pathlib.Path(args.cubemap_file)
    out_dir = pathlib.Path(args.output_dir) if args.output_dir else cm_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Decoding {cm_path.name} …")
    r = decode_cubemap(cm_path, args.fmt_id)
    stem = cm_path.stem

    if r['mode'] == 'openexr':
        out = out_dir / f"{stem}.exr"
        out.write_bytes(r['exr_bytes'])
        print(f"  OpenEXR  ({len(r['exr_bytes']):,} bytes)  → {out.name}")

    elif r['mode'] == 'jxrc':
        arr    = r['array']
        fmt_id = args.fmt_id
        out    = _save_jxrc(arr, fmt_id, stem, out_dir)
        mn     = float(np.nanmin(arr))
        mx     = float(np.nanmax(arr))
        print(f"  JXRC  shape={arr.shape}  dtype={arr.dtype}  "
              f"min={mn:.3f}  max={mx:.3f}  → {out.name}")

    else:
        print(f"  Unknown encoding (format_byte={r['format_byte']}); no output written.")


if __name__ == "__main__":
    sys.exit(main())
