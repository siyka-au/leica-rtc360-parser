#!/usr/bin/env python3
"""Decode a Leica RTC360 .scan file to range image + intensity image.

.scan file structure
====================
Bytes  0- 3  : 'SCV6' magic
Bytes  4-27  : 6 × uint32 little-endian
                  [0] num_slices_in_setup  (= number of .scan files in this Setup)
                  [1] rows
                  [2] jxrc_container_size  (bytes consumed by block A from offset 28)
                  [3] cols
                  [4] rows (duplicate)
                  [5] reserved / constant per setup
Bytes 28-    : Block A – JXRC container (magic II 0x01BC)
               Decodes to float32 array (rows × cols) = range image in METRES
               Negative values (~-0.5) indicate no-return / invalid points.
Block B header (at offset 28 + jxrc_container_size, 16 bytes)
               [cols uint32][rows uint32][0 uint32][jpeg_size uint32]
Block B data   (16 bytes later, jpeg_size bytes)
               Standard JPEG, greyscale (mode L), same (cols × rows) grid
               = intensity / reflectance image
Block C        (at Block B data end, 16-byte header + float32 data, purpose TBD)

JXRC IFD metadata tags
-----------------------
  0xBC80  Width (cols)
  0xBC81  Height (rows)
  0xBC82  Step X in milli-degrees = angular resolution per column  (typically 96 = 0.096°)
  0xBC83  Step Y in milli-degrees = angular resolution per row     (typically 96 = 0.096°)

Usage
-----
  decode_scan.py <scan_file> [output_dir]

Outputs (in output_dir, default = scan_file's parent):
  <uuid>_range.tiff   – float32 range image (metres); NaN where no return
  <uuid>_intensity.png – 8-bit greyscale intensity image (JPEG quality)
"""

import sys, struct, pathlib, io, imagecodecs, numpy as np
from PIL import Image


# ─── helpers ──────────────────────────────────────────────────────────────────

def _read_jxrc_ifd_metadata(data, tiff_abs):
    """Return (width, height, step_x_mdeg, step_y_mdeg) from JXRC IFD."""
    ifd0_rel  = struct.unpack_from('<I', data, tiff_abs + 4)[0]
    ifd_abs   = tiff_abs + ifd0_rel
    n         = struct.unpack_from('<H', data, ifd_abs)[0]
    meta      = {}
    for i in range(min(n, 32)):
        ep  = ifd_abs + 2 + i * 12
        if ep + 12 > len(data):
            break
        tag = struct.unpack_from('<H', data, ep)[0]
        typ = struct.unpack_from('<H', data, ep + 2)[0]
        raw = data[ep + 8: ep + 12]
        if   tag == 0xBC80: meta['width']  = struct.unpack_from('<I', raw)[0]
        elif tag == 0xBC81: meta['height'] = struct.unpack_from('<I', raw)[0]
        elif tag == 0xBC82: meta['step_x'] = struct.unpack_from('<f', raw)[0]
        elif tag == 0xBC83: meta['step_y'] = struct.unpack_from('<f', raw)[0]
    return meta


def decode_scan(path):
    """Decode a .scan file.

    Returns
    -------
    range_arr : np.ndarray, shape (rows, cols), dtype float32
        Range in metres.  np.nan for no-return points.
    intensity_img : PIL.Image (mode L)
        Greyscale intensity image, same spatial grid.
    meta : dict
        Keys: 'rows', 'cols', 'step_x_mdeg', 'step_y_mdeg',
              'num_slices', 'jxrc_size'.
    """
    data = pathlib.Path(path).read_bytes()

    if data[:4] != b'SCV6':
        raise ValueError(f"Not an SCV6 scan file: {path}")

    num_slices, rows, jxrc_size, cols, _, _ = struct.unpack_from('<6I', data, 4)

    # Block A: JXRC range image
    range_arr = imagecodecs.jpegxr_decode(bytes(data[28:]))
    range_arr = range_arr.astype(np.float32)
    range_arr[range_arr < 0] = np.nan  # mask no-return

    # JXRC IFD metadata
    ifd_meta = _read_jxrc_ifd_metadata(data, tiff_abs=28)

    # Block B: 16-byte header + JPEG intensity
    off_b    = 28 + jxrc_size
    b_size   = struct.unpack_from('<I', data, off_b + 12)[0]
    jpeg_raw = data[off_b + 16: off_b + 16 + b_size]
    intensity_img = Image.open(io.BytesIO(jpeg_raw))

    meta = {
        'rows':        rows,
        'cols':        cols,
        'step_x_mdeg': ifd_meta.get('step_x', None),
        'step_y_mdeg': ifd_meta.get('step_y', None),
        'num_slices':  num_slices,
        'jxrc_size':   jxrc_size,
    }
    return range_arr, intensity_img, meta


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main():
    import argparse
    import tifffile

    ap = argparse.ArgumentParser(description="Decode a Leica RTC360 .scan file.")
    ap.add_argument("scan_file", help="Path to .scan file")
    ap.add_argument("output_dir", nargs="?", default=None,
                    help="Output directory (default: scan file's parent)")
    args = ap.parse_args()

    scan_path = pathlib.Path(args.scan_file)
    out_dir   = pathlib.Path(args.output_dir) if args.output_dir else scan_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Decoding {scan_path.name} …")
    range_arr, intensity_img, meta = decode_scan(scan_path)

    stem = scan_path.stem

    # Save range as float32 TIFF
    range_tiff = out_dir / f"{stem}_range.tiff"
    tifffile.imwrite(str(range_tiff), range_arr)
    valid = int(np.sum(~np.isnan(range_arr)))
    total = range_arr.size
    print(f"  Range:     {range_arr.shape}  "
          f"min={np.nanmin(range_arr):.3f}m  max={np.nanmax(range_arr):.3f}m  "
          f"valid={valid:,}/{total:,}  → {range_tiff.name}")

    # Save intensity
    int_png = out_dir / f"{stem}_intensity.png"
    intensity_img.save(str(int_png))
    print(f"  Intensity: {intensity_img.size} mode={intensity_img.mode}  → {int_png.name}")

    step_x = meta['step_x_mdeg']
    step_y = meta['step_y_mdeg']
    if step_x:
        print(f"  Angular resolution: {step_x:.3f} × {step_y:.3f} milli-degrees/pixel "
              f"({step_x*1e-3:.5f}° × {step_y*1e-3:.5f}°)")
        print(f"  Azimuth span: {meta['cols'] * step_x * 1e-3:.1f}°  "
              f"Elevation span: {meta['rows'] * step_y * 1e-3:.1f}°")


if __name__ == "__main__":
    sys.exit(main())
