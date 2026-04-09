"""Export point clouds to ASPRS LAS 1.4 / LAZ format via laspy."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np


# Scale used for integer storage of coordinates (1 mm precision).
_XYZ_SCALE: float = 0.001


def write_las(
    path,
    xyz: np.ndarray,
    *,
    intensity: Optional[np.ndarray] = None,
    rgb: Optional[np.ndarray] = None,
    laz: bool = False,
) -> None:
    """Write a point cloud to a LAS 1.4 (or LAZ) file.

    Parameters
    ----------
    path : path-like
        Output file path.  Use a ``.laz`` extension together with
        ``laz=True`` to write a compressed LAZ file.
    xyz : np.ndarray, shape (N, 3), dtype float64
        Point coordinates in metres.
    intensity : np.ndarray, shape (N,), optional
        Per-point greyscale intensity.  Accepted dtypes:
          - uint8   – stored as 0–65535 (value × 257)
          - uint16  – stored as-is
          - float   – rescaled to 0–65535
    rgb : np.ndarray, shape (N, 3), optional
        Colour per point.  Accepted dtypes: uint8 (0–255) or float (0–1).
        Chosen point format:
          - With RGB    → point format 7 (LAS 1.4, with RGB)
          - Without RGB → point format 6 (LAS 1.4)
    laz : bool
        If True, use LAZ compression (``lazrs`` backend).  Requires
        ``laspy[lazrs]`` to be installed.

    Raises
    ------
    ImportError
        If ``laspy`` is not installed (or ``lazrs`` when ``laz=True``).
    ValueError
        If ``xyz`` is not an (N, 3) array.
    """
    try:
        import laspy
    except ImportError as exc:
        raise ImportError(
            "laspy is required for LAS/LAZ export.  Install it with:\n"
            "  pip install laspy[lazrs]"
        ) from exc

    xyz = np.asarray(xyz, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3:
        raise ValueError(f"xyz must be (N, 3), got {xyz.shape}")

    has_rgb   = rgb       is not None
    has_inten = intensity is not None

    point_fmt = 7 if has_rgb else 6
    header = laspy.LasHeader(point_format=point_fmt, version="1.4")
    header.offsets = np.floor(xyz.min(axis=0) / _XYZ_SCALE) * _XYZ_SCALE
    header.scales  = np.full(3, _XYZ_SCALE)

    las = laspy.LasData(header=header)
    las.x = xyz[:, 0]
    las.y = xyz[:, 1]
    las.z = xyz[:, 2]

    if has_inten:
        inten = np.asarray(intensity)
        if inten.dtype == np.uint8:
            # expand 8-bit → 16-bit (multiply by 257 ≈ 0xFF00/0xFF)
            inten = inten.astype(np.uint16) * 257
        elif inten.dtype == np.uint16:
            pass  # already in range
        else:
            # float 0–1 → 0–65535
            inten = (np.clip(inten, 0.0, 1.0) * 65535).astype(np.uint16)
        las.intensity = inten

    if has_rgb:
        rgb_arr = np.asarray(rgb)
        if rgb_arr.dtype != np.uint8:
            rgb_arr = (np.clip(rgb_arr, 0.0, 1.0) * 255).astype(np.uint8)
        if rgb_arr.ndim != 2 or rgb_arr.shape[1] != 3:
            raise ValueError(f"rgb must be (N, 3), got {rgb_arr.shape}")
        # LAS RGB channels are 16-bit; scale 8-bit → 16-bit
        las.red   = rgb_arr[:, 0].astype(np.uint16) * 257
        las.green = rgb_arr[:, 1].astype(np.uint16) * 257
        las.blue  = rgb_arr[:, 2].astype(np.uint16) * 257

    out_path = Path(path)
    if laz:
        try:
            las.write(str(out_path), do_compress=True)
        except Exception as exc:
            raise RuntimeError(
                "LAZ compression failed.  Ensure laspy[lazrs] is installed:\n"
                "  pip install laspy[lazrs]"
            ) from exc
    else:
        las.write(str(out_path))
