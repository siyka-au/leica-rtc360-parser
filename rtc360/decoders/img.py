"""Decode Leica RTC360 .img files (format=13/23, raw HDR camera tiles).

Each .img file is one exposure bracket from one camera at one rotation position.
Naming convention: raw_<posIdx>_<camId>_<expIdx>_<uuid>.img
  posIdx  0–11  (12 rotation positions, 30° apart = full 360°)
  camId   0–2   (three cameras)
  expIdx  0–4   (five HDR exposure brackets, 0=shortest / darkest)

File layout
-----------
  Bytes  0-11   Outer header: 3 × uint32 LE = [0x7c, compressed_header_size, 0]
  Bytes 12–N    zlib-compressed DNG/TIFF IFD (metadata; see _parse_dng_ifd)
  Bytes  N–N+11 Inner header: 3 × uint32 LE = [0x7c, ?, 0]
  Bytes N+12–N+15  uint32 LE = uncompressed pixel data size
  Bytes N+16–N+19  uint32 LE = 0 (padding)
  Bytes N+20–EOF   JPEG-LS stream (CharLS, SOI 0xFFD8, SOF55 0xFFF7)
                   12-bit packed single-channel Bayer CFA (RGGB pattern)
                   Decoded shape: (H, W) uint16, values 0–4095

DNG colour metadata (from the compressed TIFF IFD)
---------------------------------------------------
  CFAPattern         [0,1,1,2] = RGGB (2×2 repeat)
  BlackLevel         215.0 counts (must be subtracted before demosaic)
  WhiteLevel         4095 (12-bit sensor)
  ColorMatrix1       3×3 float64, XYZ_D50 → camera (CalibrationIlluminant1=21=D50)
  ColorMatrix2       3×3 float64, XYZ_StdA → camera (CalibrationIlluminant2=17=tungsten)
  AsShotNeutral      per-channel WB gains [R,G,B] (all 1.0 if not set)
  active_area        [top, left, bottom, right] valid pixel region

format=13  fast-capture bracket (shortest exposure, darkest)
format=23  normal brackets (longer exposures, same structure)
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import imagecodecs
import numpy as np

# ---------------------------------------------------------------------------
# DNG TIFF tag IDs
# ---------------------------------------------------------------------------
_TAG_IMAGE_WIDTH           = 0x0100
_TAG_IMAGE_LENGTH          = 0x0101
_TAG_BITS_PER_SAMPLE       = 0x0102
_TAG_ORIENTATION           = 0x0112
_TAG_CFA_REPEAT_PATTERN    = 0x828D
_TAG_CFA_PATTERN           = 0x828E
_TAG_BLACK_LEVEL           = 0xC61A
_TAG_WHITE_LEVEL           = 0xC61D
_TAG_DEFAULT_CROP_ORIGIN   = 0xC68D  # [top, left, bottom, right] active area
_TAG_DEFAULT_CROP_SIZE     = 0xC68E
_TAG_COLOR_MATRIX_1        = 0xC621
_TAG_COLOR_MATRIX_2        = 0xC622
_TAG_AS_SHOT_NEUTRAL       = 0xC627
_TAG_BASELINE_EXPOSURE     = 0xC62A
_TAG_CAMERA_SERIAL         = 0xC62F

_TIFF_TYPE_SIZE = {1:1, 2:1, 3:2, 4:4, 5:8, 6:1, 7:1, 8:2, 9:4, 10:8, 11:4, 12:8}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def decode_img(path) -> tuple[np.ndarray, dict]:
    """Decode a .img file to a demosaiced RGB image with colour calibration applied.

    Steps performed:
      1. Decompress zlib header → parse DNG TIFF IFD (BlackLevel, ColorMatrix, etc.)
      2. JPEG-LS decode → raw 12-bit Bayer (H×W uint16)
      3. Subtract BlackLevel (215), scale to [0, WhiteLevel-BlackLevel]
      4. Apply AsShotNeutral white-balance per channel (if not all-ones)
      5. Bilinear Bayer demosaic → RGB float32, normalised 0–1
      6. Apply ColorMatrix1 (XYZ_D50→cam inverse) to convert to sRGB-like output
      7. Return as uint16 in [0, 65535] (full 16-bit range for downstream HDR merge)

    Returns
    -------
    rgb : np.ndarray (H, W, 3) uint16
        Colour-corrected RGB.  Divide by 65535 for normalised float.
    meta : dict
        'width', 'height'      – sensor dimensions (pre-crop)
        'bayer_pattern'        – 'RGGB'
        'black_level'          – subtracted offset (default 215)
        'white_level'          – sensor saturation (default 4095)
        'color_matrix1'        – (3,3) float64 XYZ_D50→camera
        'color_matrix2'        – (3,3) float64 XYZ_StdA→camera (may be None)
        'as_shot_neutral'      – [R,G,B] WB gains
        'active_area'          – [top,left,bottom,right] or None
        'camera_serial'        – serial number string
        'baseline_exposure'    – EV offset
    """
    data = Path(path).read_bytes()
    dng  = _parse_dng_ifd(data)
    bayer = _load_bayer(data)

    black  = dng.get('black_level', 215.0)
    white  = dng.get('white_level', 4095.0)
    scale  = white - black

    # Subtract black level; clip to valid range
    f = bayer.astype(np.float32)
    f = np.clip(f - black, 0.0, scale) / scale   # normalised [0, 1]

    # Apply per-channel WB gains (AsShotNeutral = normalised gains, max=1)
    wb = np.array(dng.get('as_shot_neutral', [1.0, 1.0, 1.0]), dtype=np.float32)
    if wb.max() > 0 and not np.allclose(wb, 1.0):
        # AsShotNeutral values ≤1; scale so green=1 by dividing all by G gain
        wb_gains = wb[1] / wb          # per-channel multiplier, G=1
        # Apply gains to Bayer channels before demosaic
        cfa = dng.get('bayer_pattern', 'RGGB')
        _apply_wb_gains_inplace(f, wb_gains, cfa)

    # Bilinear demosaic → float32 (H, W, 3) in [0,1]
    rgb_f = _demosaic_bilinear_float(f, pattern=dng.get('bayer_pattern', 'RGGB'))

    # Apply ColorMatrix1 (XYZ_D50 → camera) in its inverse form (camera → linear sRGB)
    cm1 = dng.get('color_matrix1')
    if cm1 is not None:
        rgb_f = _apply_color_matrix(rgb_f, cm1)

    # Scale to uint16
    rgb_u16 = np.clip(rgb_f * 65535.0, 0, 65535).astype(np.uint16)

    meta = {
        'width':            dng.get('width',  bayer.shape[1]),
        'height':           dng.get('height', bayer.shape[0]),
        'bayer_pattern':    dng.get('bayer_pattern', 'RGGB'),
        'black_level':      black,
        'white_level':      white,
        'color_matrix1':    dng.get('color_matrix1'),
        'color_matrix2':    dng.get('color_matrix2'),
        'as_shot_neutral':  dng.get('as_shot_neutral', [1.0, 1.0, 1.0]),
        'active_area':      dng.get('active_area'),
        'camera_serial':    dng.get('camera_serial', ''),
        'baseline_exposure':dng.get('baseline_exposure', 0.0),
    }
    return rgb_u16, meta


def decode_img_raw(path) -> tuple[np.ndarray, dict]:
    """Return the raw 12-bit Bayer array and DNG metadata without demosaicing.

    Returns
    -------
    bayer : np.ndarray (H, W) uint16, values 0–4095 (raw, black NOT subtracted)
    meta  : dict  (same keys as decode_img)
    """
    data  = Path(path).read_bytes()
    dng   = _parse_dng_ifd(data)
    bayer = _load_bayer(data)
    return bayer, dng


# ---------------------------------------------------------------------------
# DNG/TIFF IFD parser
# ---------------------------------------------------------------------------

def _parse_dng_ifd(data: bytes) -> dict:
    """Decompress the zlib header and parse the DNG TIFF IFD.

    Returns a dict with colour calibration and geometry fields.
    """
    # Decompress header (starts at byte 12)
    d = zlib.decompressobj()
    try:
        tiff = d.decompress(data[12:])
    except zlib.error:
        return {}

    if len(tiff) < 8 or tiff[:2] not in (b'II', b'MM'):
        return {}

    endian = '<' if tiff[:2] == b'II' else '>'
    ifd0_off = struct.unpack_from(endian + 'I', tiff, 4)[0]
    if ifd0_off + 2 > len(tiff):
        return {}

    count = struct.unpack_from(endian + 'H', tiff, ifd0_off)[0]
    tags: dict[int, object] = {}
    for i in range(count):
        e = ifd0_off + 2 + i * 12
        if e + 12 > len(tiff):
            break
        tag  = struct.unpack_from(endian + 'H', tiff, e)[0]
        typ  = struct.unpack_from(endian + 'H', tiff, e + 2)[0]
        nval = struct.unpack_from(endian + 'I', tiff, e + 4)[0]
        tsz  = _TIFF_TYPE_SIZE.get(typ, 1)
        total = tsz * nval
        voff = e + 8 if total <= 4 else struct.unpack_from(endian + 'I', tiff, e + 8)[0]
        try:
            tags[tag] = _read_tiff_value(tiff, voff, typ, nval, endian)
        except Exception:
            pass

    out: dict = {}

    def _scalar(tag, default=None):
        v = tags.get(tag)
        if v is None:
            return default
        return v[0] if isinstance(v, list) and len(v) == 1 else v

    out['width']            = _scalar(_TAG_IMAGE_WIDTH)
    out['height']           = _scalar(_TAG_IMAGE_LENGTH)
    out['black_level']      = float(_scalar(_TAG_BLACK_LEVEL, 215.0))
    out['white_level']      = float(_scalar(_TAG_WHITE_LEVEL, 4095.0))
    out['baseline_exposure']= float(_scalar(_TAG_BASELINE_EXPOSURE, 0.0))
    out['camera_serial']    = tags.get(_TAG_CAMERA_SERIAL, '')

    cfa = tags.get(_TAG_CFA_PATTERN)
    _CFA_MAP = {(0,1,1,2): 'RGGB', (1,0,2,1): 'GRBG',
                (1,2,0,1): 'GBRG', (2,1,1,0): 'BGGR'}
    if cfa and len(cfa) == 4:
        out['bayer_pattern'] = _CFA_MAP.get(tuple(cfa), 'RGGB')
    else:
        out['bayer_pattern'] = 'RGGB'

    # ColorMatrix1 — 9 RATIONAL values → 3×3 ndarray
    cm1 = tags.get(_TAG_COLOR_MATRIX_1)
    if cm1 and len(cm1) == 9:
        out['color_matrix1'] = np.array(cm1, dtype=np.float64).reshape(3, 3)
    cm2 = tags.get(_TAG_COLOR_MATRIX_2)
    if cm2 and len(cm2) == 9:
        out['color_matrix2'] = np.array(cm2, dtype=np.float64).reshape(3, 3)

    wb = tags.get(_TAG_AS_SHOT_NEUTRAL)
    if wb and len(wb) >= 3:
        out['as_shot_neutral'] = [float(v) for v in wb[:3]]

    # Active area — tag 0xC68D stores [top, left, bottom, right] as 4 LONGs
    aa = tags.get(_TAG_DEFAULT_CROP_ORIGIN)
    if aa and len(aa) == 4:
        out['active_area'] = list(aa)

    return out


def _read_tiff_value(tiff: bytes, voff: int, typ: int, nval: int, endian: str):
    """Read nval values of TIFF type from tiff[voff:]."""
    if typ == 2:   # ASCII
        return tiff[voff:voff + nval].rstrip(b'\x00').decode('latin1')
    if typ in (5, 10):  # RATIONAL / SRATIONAL
        fmt = endian + ('ii' if typ == 10 else 'II')
        vals = []
        for j in range(nval):
            n, d = struct.unpack_from(fmt, tiff, voff + j * 8)
            vals.append(n / d if d else 0.0)
        return vals
    if typ == 11:  # FLOAT
        return [struct.unpack_from(endian + 'f', tiff, voff + j * 4)[0] for j in range(nval)]
    if typ == 12:  # DOUBLE
        return [struct.unpack_from(endian + 'd', tiff, voff + j * 8)[0] for j in range(nval)]
    if typ in (1, 7):  # BYTE / UNDEFINED
        return list(tiff[voff:voff + nval])
    if typ == 3:   # SHORT
        return list(struct.unpack_from(endian + f'{nval}H', tiff, voff))
    if typ == 4:   # LONG
        return list(struct.unpack_from(endian + f'{nval}I', tiff, voff))
    if typ == 8:   # SSHORT
        return list(struct.unpack_from(endian + f'{nval}h', tiff, voff))
    if typ == 9:   # SLONG
        return list(struct.unpack_from(endian + f'{nval}i', tiff, voff))
    return None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load_bayer(data: bytes) -> np.ndarray:
    """Extract and JPEG-LS decode the Bayer CFA from raw .img bytes.

    The JPEG-LS stream stores 12-bit packed bytes (2 pixels per 3 bytes,
    BE order) in what imagecodecs decodes as uint16 with values 0–255 (i.e.
    each decoded uint16 element IS a raw byte).  We cast to uint8 and unpack
    the 12-bit values per row.

    Packing: for each row of W_bayer Bayer pixels (W_bayer = 4168):
      - Encoded width in JPEG-LS = W_bayer × 3 / 2 = 6252  (12-bit: 2 px per 3 B)
      - Each decoded uint16 value holds one byte (0–255)

    Returns uint16 (H, W_bayer) with raw 12-bit sensor values 0–4095
    (black level NOT subtracted).
    """
    # Exhaust the outer zlib stream to find where it ends
    d = zlib.decompressobj()
    d.decompress(data[12:])
    pixel_start = 12 + (len(data) - 12) - len(d.unused_data)

    # 20-byte inner header before JPEG-LS stream
    jpegls_start = pixel_start + 20
    encoded = imagecodecs.jpegls_decode(data[jpegls_start:])
    # encoded: (H, W_enc) uint16, values 0–255 — each element is one packed byte

    return _unpack_12bit_rows(encoded)


def _unpack_12bit_rows(encoded: np.ndarray) -> np.ndarray:
    """Unpack a 12-bit-packed row-encoded array from the JPEG-LS decoded form.

    Input : (H, W_enc) uint16 where W_enc = W_bayer × 3/2 and each uint16
            is a raw byte (0–255 range, big-endian 12-bit packing per row).
    Output: (H, W_bayer) uint16, values 0–4095.

    BE 12-bit packing per row:
      3 bytes [B0, B1, B2] → pixel0 = (B0<<4)|(B1>>4),  pixel1 = ((B1&0xF)<<8)|B2
    """
    H, W_enc = encoded.shape
    assert W_enc % 3 == 0, f"Encoded width {W_enc} not divisible by 3"
    n_triplets = W_enc // 3          # = W_bayer / 2
    W_bayer = n_triplets * 2

    b = encoded.astype(np.uint16).reshape(H, n_triplets, 3)
    p0 = (b[:, :, 0] << 4) | (b[:, :, 1] >> 4)
    p1 = ((b[:, :, 1] & 0xF) << 8) | b[:, :, 2]

    out = np.empty((H, W_bayer), dtype=np.uint16)
    out[:, 0::2] = p0
    out[:, 1::2] = p1
    return out


def _apply_wb_gains_inplace(f: np.ndarray, gains: np.ndarray, pattern: str) -> None:
    """Multiply Bayer channels in-place by per-channel WB gains.

    f      : float32 (H, W), normalised [0,1]
    gains  : [R_gain, G_gain, B_gain]  (G=1 by convention)
    pattern: 'RGGB' | 'GRBG' | 'GBRG' | 'BGGR'
    """
    _CHAN_OFFSETS = {
        'RGGB': {'R':(0,0), 'Gr':(0,1), 'Gb':(1,0), 'B':(1,1)},
        'GRBG': {'Gr':(0,0), 'R':(0,1), 'B':(1,0), 'Gb':(1,1)},
        'GBRG': {'Gb':(0,0), 'B':(0,1), 'R':(1,0), 'Gr':(1,1)},
        'BGGR': {'B':(0,0), 'Gb':(0,1), 'Gr':(1,0), 'R':(1,1)},
    }
    offs = _CHAN_OFFSETS.get(pattern, _CHAN_OFFSETS['RGGB'])
    r_off  = offs['R']
    gr_off = offs.get('Gr', offs.get('G', (0, 1)))
    gb_off = offs.get('Gb', offs.get('G', (1, 0)))
    b_off  = offs['B']
    f[r_off[0]::2,  r_off[1]::2]  *= gains[0]
    f[gr_off[0]::2, gr_off[1]::2] *= gains[1]
    f[gb_off[0]::2, gb_off[1]::2] *= gains[1]
    f[b_off[0]::2,  b_off[1]::2]  *= gains[2]


def _demosaic_bilinear_float(f: np.ndarray, pattern: str = 'RGGB') -> np.ndarray:
    """Bilinear Bayer demosaic on a normalised float32 (H, W) input.

    Works correctly for any (H, W) — even or odd dimensions.
    Returns float32 (H, W, 3) RGB in approximately [0, 1].
    """
    H, W = f.shape

    def _upsample(sub, row_off, col_off):
        """Bilinearly upsample a Bayer sub-grid back to (H, W).

        sub      : (sh, sw) float32 — the sub-sampled channel
        row_off  : 0 or 1 — row  index of first known sample in full image
        col_off  : 0 or 1 — col  index of first known sample in full image
        """
        sh, sw = sub.shape
        # Pad 2 rows + 2 cols to safely bilinear-average into the borders
        sp = np.pad(sub, ((0, 2), (0, 2)), mode='edge')  # (sh+2, sw+2)

        out = np.empty((H, W), dtype=np.float32)

        # How many outputs in each dimension for each parity
        n_kr = sh           # "known" rows   = len(range(row_off, H, 2))
        n_or = H - sh       # "other" rows   = len(range(1-row_off, H, 2))
        n_kc = sw           # "known" cols
        n_oc = W - sw       # "other" cols

        # Place known values
        out[row_off::2, col_off::2] = sub        # (n_kr, n_kc)

        # Horizontal interpolation: (row_off::2, (1-col_off)::2)
        # each = avg(sp[i, j] + sp[i, j+1])
        h_avg = (sp[:sh, :sw] + sp[:sh, 1:sw+1]) / 2.0   # (sh, sw)
        out[row_off::2, (1-col_off)::2] = h_avg[:n_kr, :n_oc]

        # Vertical interpolation: ((1-row_off)::2, col_off::2)
        # each = avg(sp[i, j] + sp[i+1, j])
        v_avg = (sp[:sh+1, :sw] + sp[1:sh+2, :sw]) / 2.0  # (sh+1, sw)
        out[(1-row_off)::2, col_off::2] = v_avg[:n_or, :n_kc]

        # Diagonal interpolation: ((1-row_off)::2, (1-col_off)::2)
        # each = avg of 4 diagonal neighbours
        d_avg = (sp[:sh+1, :sw] + sp[:sh+1, 1:sw+1] +
                 sp[1:sh+2, :sw] + sp[1:sh+2, 1:sw+1]) / 4.0  # (sh+1, sw)
        out[(1-row_off)::2, (1-col_off)::2] = d_avg[:n_or, :n_oc]

        return out

    if pattern == 'RGGB':
        r_sub, gr_sub, gb_sub, b_sub = (f[0::2, 0::2], f[0::2, 1::2],
                                        f[1::2, 0::2], f[1::2, 1::2])
        R  = _upsample(r_sub,  0, 0)
        Gr = _upsample(gr_sub, 0, 1)
        Gb = _upsample(gb_sub, 1, 0)
        B  = _upsample(b_sub,  1, 1)
    elif pattern == 'GRBG':
        gr_sub, r_sub, b_sub, gb_sub = (f[0::2, 0::2], f[0::2, 1::2],
                                        f[1::2, 0::2], f[1::2, 1::2])
        R  = _upsample(r_sub,  0, 1)
        Gr = _upsample(gr_sub, 0, 0)
        Gb = _upsample(gb_sub, 1, 1)
        B  = _upsample(b_sub,  1, 0)
    elif pattern == 'GBRG':
        gb_sub, b_sub, r_sub, gr_sub = (f[0::2, 0::2], f[0::2, 1::2],
                                        f[1::2, 0::2], f[1::2, 1::2])
        R  = _upsample(r_sub,  1, 0)
        Gr = _upsample(gr_sub, 1, 1)
        Gb = _upsample(gb_sub, 0, 0)
        B  = _upsample(b_sub,  0, 1)
    elif pattern == 'BGGR':
        b_sub, gb_sub, gr_sub, r_sub = (f[0::2, 0::2], f[0::2, 1::2],
                                        f[1::2, 0::2], f[1::2, 1::2])
        R  = _upsample(r_sub,  1, 1)
        Gr = _upsample(gr_sub, 1, 0)
        Gb = _upsample(gb_sub, 0, 1)
        B  = _upsample(b_sub,  0, 0)
    else:
        raise ValueError(f"Unsupported Bayer pattern: {pattern!r}")

    G = (Gr + Gb) / 2.0
    return np.stack([R, G, B], axis=2)


def _apply_color_matrix(rgb: np.ndarray, color_matrix: np.ndarray) -> np.ndarray:
    """Convert camera-native linear RGB to sRGB primaries using a DNG ColorMatrix.

    DNG stores ColorMatrix as XYZ_D50 → CameraRaw (forward).  To go
    CameraRaw → XYZ we invert it.  We then multiply by the standard
    sRGB_from_XYZ matrix (D65 adapted) to get sRGB linear.

    rgb          : float32 (H, W, 3)
    color_matrix : float64 (3, 3) XYZ → Camera (DNG forward)
    """
    # Camera → XYZ_D50
    try:
        cam_to_xyz = np.linalg.inv(color_matrix)
    except np.linalg.LinAlgError:
        return rgb  # singular matrix, skip correction

    # Bradford chromatic adaptation D50 → D65
    d50_to_d65 = np.array([
        [ 0.9555766, -0.0230393,  0.0631636],
        [-0.0282895,  1.0099416,  0.0210077],
        [ 0.0122982, -0.0204830,  1.3299098],
    ], dtype=np.float64)

    # sRGB from XYZ_D65 (IEC 61966-2-1)
    xyz_to_srgb = np.array([
        [ 3.2404542, -1.5371385, -0.4985314],
        [-0.9692660,  1.8760108,  0.0415560],
        [ 0.0556434, -0.2040259,  1.0572252],
    ], dtype=np.float64)

    M = (xyz_to_srgb @ d50_to_d65 @ cam_to_xyz).astype(np.float32)

    h, w, _ = rgb.shape
    flat = rgb.reshape(-1, 3)
    out  = flat @ M.T
    return np.clip(out, 0.0, 1.0).reshape(h, w, 3)
