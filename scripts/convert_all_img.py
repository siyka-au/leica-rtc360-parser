"""Convert all .img files in a directory to .png (demosaiced RGB)."""
import zlib
import sys
from pathlib import Path

import numpy as np
import imagecodecs
from PIL import Image


def load_jpegls(path: Path) -> np.ndarray:
    data = path.read_bytes()
    d = zlib.decompressobj()
    d.decompress(data[12:])
    pstart = 12 + len(data[12:]) - len(d.unused_data)
    return imagecodecs.jpegls_decode(data[pstart + 20:])


def demosaic(arr: np.ndarray) -> np.ndarray:
    """Simple nearest-neighbour RGGB Bayer demosaic, auto-stretched to uint8."""
    def stretch(ch):
        lo, hi = np.percentile(ch, 2), np.percentile(ch, 98)
        if hi == lo:
            return ch.astype(np.uint8)
        return np.clip((ch.astype(np.float32) - lo) / (hi - lo) * 255, 0, 255).astype(np.uint8)

    R  = stretch(arr[0::2, 0::2])
    G1 = stretch(arr[0::2, 1::2])
    G2 = stretch(arr[1::2, 0::2])
    B  = stretch(arr[1::2, 1::2])
    h = min(R.shape[0], G1.shape[0], G2.shape[0], B.shape[0])
    w = min(R.shape[1], G1.shape[1], G2.shape[1], B.shape[1])
    G = ((G1[:h, :w].astype(np.uint16) + G2[:h, :w].astype(np.uint16)) // 2).astype(np.uint8)
    return np.stack([R[:h, :w], G, B[:h, :w]], axis=2)


def convert_dir(img_dir: Path):
    files = sorted(img_dir.glob("raw_*.img"))
    total = len(files)
    print(f"Converting {total} files in {img_dir} ...")
    for i, f in enumerate(files, 1):
        out = f.with_suffix(".png")
        if out.exists():
            print(f"  [{i}/{total}] skip (exists): {f.name}")
            continue
        try:
            arr = load_jpegls(f)
            rgb = demosaic(arr)
            Image.fromarray(rgb).save(out)
            print(f"  [{i}/{total}] {f.name} -> {out.name}  ({arr.shape})")
        except Exception as e:
            print(f"  [{i}/{total}] ERROR {f.name}: {e}")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        "2024-08-05 - laser-scanner-tronox/RTC360Store/Job 001-a0JV/205221-001-ONRR"
    )
    convert_dir(target)
    print("Done.")
