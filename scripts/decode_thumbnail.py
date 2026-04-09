#!/usr/bin/env python3

import struct
import sys
from pathlib import Path
from PIL import Image

def decode_thumbnail(path: Path):
    data = path.read_bytes()
    width, height, fmt = struct.unpack_from("<III", data, 0)
    print(f"Header: width={width}, height={height}, format_flag={fmt}")
    print(f"File size: {len(data)}, expected: {width * height * 3 + 12}")

    pixels = data[12:]
    img = Image.frombytes("RGB", (width, height), pixels)
    out = path.with_suffix(".png")
    img.save(out)
    print(f"Saved: {out}")

if __name__ == "__main__":
    p = Path(sys.argv[1])
    decode_thumbnail(p)
