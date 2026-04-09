"""
Decode Leica RTC360 .img files (raw camera tiles) to PNG.

File structure:
  [0:12]       Outer header: uint32_LE x3 = [0x7c, compressed_hdr_size, 0]
  [12:N]       zlib-compressed TIFF IFD (metadata only; StripOffset points outside)
  [N:N+12]     Inner header: uint32_LE x3 = [0x7c, ?, 0]
  [N+12:N+16]  uint32_LE uncompressed pixel size
  [N+16:N+20]  uint32_LE padding (0)
  [N+20:EOF]   JPEG-LS stream (ff d8 ff f7 ...) — 12-bit packed Bayer CFA
"""
import zlib
import io
import struct
import sys
from pathlib import Path

import numpy as np
import imagecodecs
from PIL import Image


def load_img(path: Path) -> np.ndarray:
    data = path.read_bytes()

    # skip outer zlib (TIFF metadata)
    d = zlib.decompressobj()
    d.decompress(data[12:])
    pixel_start = 12 + len(data[12:]) - len(d.unused_data)

    # inner header (12 bytes) + 8 bytes (uncompressed size + pad)
    jpegls_start = pixel_start + 20
    jpegls_bytes = data[jpegls_start:]

    arr = imagecodecs.jpegls_decode(jpegls_bytes)
    return arr


def demosaic_simple(bayer: np.ndarray, pattern: str = "RGGB") -> np.ndarray:
    """Minimal nearest-neighbour Bayer demosaic → uint8 RGB."""
    # bayer is (H, W) uint16 — values are 12-bit packed in rows
    # JPEG-LS decoded as (H_packed, W_packed); unpack to sensor dims first
    h, w = bayer.shape
    # scale to 8-bit: auto-scale based on actual bit depth used
    actual_max = int(bayer.max())
    if actual_max > 255:
        img8 = (bayer >> 4).astype(np.uint8)   # 12-bit → 8-bit
    else:
        img8 = bayer.astype(np.uint8)           # already 8-bit range

    # nearest-neighbour demosaic for RGGB
    R  = img8[0::2, 0::2]
    G1 = img8[0::2, 1::2]
    G2 = img8[1::2, 0::2]
    B  = img8[1::2, 1::2]

    min_h = min(R.shape[0], G1.shape[0], G2.shape[0], B.shape[0])
    min_w = min(R.shape[1], G1.shape[1], G2.shape[1], B.shape[1])
    G = ((G1[:min_h, :min_w].astype(np.uint16) + G2[:min_h, :min_w].astype(np.uint16)) // 2).astype(np.uint8)
    rgb = np.stack([R[:min_h, :min_w], G, B[:min_h, :min_w]], axis=2)
    return rgb


def decode_img_to_png(img_path: Path, out_path: Path):
    arr = load_img(img_path)
    print(f"  JPEG-LS decoded: shape={arr.shape}, dtype={arr.dtype}, "
          f"min={arr.min()}, max={arr.max()}")

    if arr.ndim == 2:
        # Bayer raw — do simple demosaic
        rgb = demosaic_simple(arr)
        img = Image.fromarray(rgb, mode="RGB")
    else:
        # already colour
        img8 = (arr >> (arr.dtype.itemsize * 8 - 8)).astype(np.uint8)
        img = Image.fromarray(img8)

    img.save(out_path)
    print(f"  Saved: {out_path}")


if __name__ == "__main__":
    base = Path("2024-08-05 - laser-scanner-tronox/RTC360Store/Job 001-a0JV")
    out_dir = Path("examples")
    out_dir.mkdir(exist_ok=True)

    # pick one file from each scan position (BBB=0, CCC=0 across all AAA values)
    scan_dirs = sorted(base.glob("*/"))
    for scan_dir in scan_dirs:
        imgs = sorted(scan_dir.glob("raw_*_000_000_*.img"))
        for img_file in imgs[:1]:
            name = scan_dir.name + "_" + img_file.stem
            out = out_dir / (name + ".png")
            print(f"Decoding {img_file.name} ...")
            try:
                decode_img_to_png(img_file, out)
            except Exception as e:
                print(f"  ERROR: {e}")
