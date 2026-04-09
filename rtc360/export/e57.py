"""Export point clouds to ASTM E2807 E57 format via pye57."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np


def write_e57(
    path,
    xyz: np.ndarray,
    *,
    intensity: Optional[np.ndarray] = None,
    rgb: Optional[np.ndarray] = None,
    name: str = "scan",
    rotation: Optional[np.ndarray] = None,
    translation: Optional[np.ndarray] = None,
) -> None:
    """Write a point cloud to an E57 file.

    Parameters
    ----------
    path : path-like
        Output file path (will be created/overwritten).
    xyz : np.ndarray, shape (N, 3), dtype float64
        Point coordinates in metres.
    intensity : np.ndarray, shape (N,), optional
        Greyscale intensity values.  Accepted dtypes:
          - float32/float64 – assumed already normalised 0.0–1.0
          - uint8            – rescaled to 0.0–1.0
          - uint16           – rescaled to 0.0–1.0
    rgb : np.ndarray, shape (N, 3), optional
        Colour per point.  Accepted dtypes: uint8 (0–255) or float (0.0–1.0).
    name : str
        Scan name written into the E57 header.
    rotation : np.ndarray, shape (3, 3), optional
        Rotation matrix for the scan's pose (world-frame).
    translation : np.ndarray, shape (3,), optional
        Translation vector for the scan's pose (world-frame, metres).

    Raises
    ------
    ImportError
        If ``pye57`` is not installed.
    ValueError
        If ``xyz`` is not an (N, 3) float64 array.
    """
    try:
        import pye57
    except ImportError as exc:
        raise ImportError(
            "pye57 is required for E57 export.  Install it with:\n"
            "  pip install pye57"
        ) from exc

    xyz = np.asarray(xyz, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3:
        raise ValueError(f"xyz must be (N, 3), got {xyz.shape}")

    data: dict = {
        "cartesianX": xyz[:, 0],
        "cartesianY": xyz[:, 1],
        "cartesianZ": xyz[:, 2],
    }

    if intensity is not None:
        inten = np.asarray(intensity)
        if inten.dtype == np.uint8:
            inten = inten.astype(np.float64) / 255.0
        elif inten.dtype == np.uint16:
            inten = inten.astype(np.float64) / 65535.0
        else:
            inten = inten.astype(np.float64)
        data["intensity"] = inten

    if rgb is not None:
        rgb = np.asarray(rgb)
        if rgb.dtype != np.uint8:
            # float colours 0.0–1.0 → uint8
            rgb = (np.clip(rgb, 0.0, 1.0) * 255).astype(np.uint8)
        if rgb.ndim != 2 or rgb.shape[1] != 3:
            raise ValueError(f"rgb must be (N, 3), got {rgb.shape}")
        data["colorRed"]   = rgb[:, 0]
        data["colorGreen"] = rgb[:, 1]
        data["colorBlue"]  = rgb[:, 2]

    rot = rotation.tolist()  if rotation    is not None else None
    trs = translation.tolist() if translation is not None else None

    e57 = pye57.E57(str(Path(path)), mode="w")
    try:
        e57.write_scan_raw(data, name=name, rotation=rot, translation=trs)
    finally:
        e57.close()
