"""Assemble scan slices into a point cloud for one scan station (Setup).

Each .scan file is a narrow azimuth strip of the full spherical scan.
The RTC360 scans with 6 (coarse) or 41 (fine) strips per station, each
strip covering roughly 9° of azimuth while spanning the full 300° elevation.

Coordinate conventions
-----------------------
Pixel (row, col) in a .scan file:

  row ↔ azimuth   :  az = row_global × az_step_deg
  col ↔ elevation :  θ  = θ_start + col × el_step_deg
                      where θ is the polar angle from zenith
                      (0° = directly up, 90° = horizontal, 180° = directly down)

RTC360 standard scan geometry (from ScanParameters in each Setup's TOC):
  V_size       = 300°    vertical FOV
  H_size       ≈ 363°    horizontal span (slight ~3° overlap with scan start)
  center_θ     = 90°     horizontal centre
  θ_start      = -60°    polar angle at col=0  (= 60° past zenith on far side)
  θ_end        = +240°   polar angle at last col (= 60° past nadir on far side)

Spherical → Cartesian:
  x = R × sin(θ) × cos(az)
  y = R × sin(θ) × sin(az)
  z = R × cos(θ)

World frame
  ``slices_to_pointcloud`` returns points in the scanner's local frame
  (scanner at origin, Z-up).  Pass a 4×4 pose matrix (from SetupPosition)
  to ``apply_pose`` to transform to world space.

Usage
-----
    from rtc360 import load
    from rtc360.assembly.scan import slices_to_pointcloud, apply_pose
    import numpy as np

    project = load("./my-project/")
    job     = project.jobs[0]
    setup   = job.setups[0]

    points, intensity, meta = slices_to_pointcloud(setup)

    # transform to world space
    pose = np.array(job.get_setup_position(setup.id).pose['matrix']).reshape(4,4)
    points_world = apply_pose(points, pose)
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Optional

import numpy as np

from rtc360.decoders.scan import decode_scan


# ---------------------------------------------------------------------------
# RTC360 default scan geometry constants
# ---------------------------------------------------------------------------

# Total vertical (elevation) field of view, in degrees.
_V_SIZE_DEG: float = 300.0

# Total horizontal (azimuth) span, in degrees.
# The RTC360 sweeps 363° ≈ 360° + 3° overlap.
_H_SIZE_DEG: float = 363.0

# Polar angle (from zenith, degrees) at the centre of the elevation sweep.
# 90° = horizontal.
_CENTER_EL_POLAR_DEG: float = 90.0


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def slices_to_pointcloud(
    setup,
    *,
    include_intensity: bool = True,
) -> tuple[np.ndarray, Optional[np.ndarray], dict]:
    """Decode all .scan slices for a Setup into a single point cloud.

    Points are returned in the scanner's **local** coordinate frame
    (scanner at origin, Z-up).  Use ``apply_pose`` with the SetupPosition
    matrix to transform to world space.

    Geometry
    --------
    Each .scan file is one azimuth strip; the strips are stacked in order
    (by filename prefix) to cover the ~363° azimuth sweep.  Within each
    file the columns span the full 300° elevation range centred at
    horizontal.

    Parameters
    ----------
    setup : rtc360.models.Setup
        A parsed Setup object from ``rtc360.load()``.
    include_intensity : bool
        If True, also decode and return per-point intensity values (0–255).

    Returns
    -------
    xyz : np.ndarray, shape (N, 3), dtype float64
        Point coordinates in metres, scanner-local frame.
    intensity : np.ndarray, shape (N,), dtype uint8  or  None
        Per-point greyscale intensity.  None if include_intensity=False.
    meta : dict
        'num_points'   – total valid returns
        'num_slices'   – number of scan slices processed
        'az_step_mdeg' – azimuth angular step in milli-degrees per row
        'el_step_mdeg' – elevation angular step in milli-degrees per column
    """
    scan_dir = setup.path

    # Collect ScanSlice objects and sort by their numeric filename prefix
    # (e.g. "0-uuid.scan" < "1-uuid.scan" < … < "40-uuid.scan").
    slices_raw = [sl for sl in setup.scan_slices if (scan_dir / sl.filename).exists()]
    slices_raw.sort(key=lambda s: int(s.filename.split('-')[0]))

    if not slices_raw:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, None, {'num_points': 0, 'num_slices': 0,
                             'az_step_mdeg': None, 'el_step_mdeg': None}

    # Pre-read SCV6 headers to collect per-slice row counts and the column count.
    # SCV6 layout: 4B magic + 6×uint32 LE: [num_slices, rows, jxrc_sz, cols, …]
    slice_rows: list[int] = []
    cols_per_slice: int = 0
    total_rows: int = 0
    for sl in slices_raw:
        with open(scan_dir / sl.filename, 'rb') as f:
            hdr = f.read(28)
        _, rows_hdr, _, cols_hdr, _, _ = struct.unpack_from('<6I', hdr, 4)
        slice_rows.append(rows_hdr)
        total_rows += rows_hdr
        if cols_per_slice == 0:
            cols_per_slice = cols_hdr

    # Angular steps derived from the RTC360 scan geometry:
    #   az_step = H_size / total_rows  (e.g. 363° / 20 167 ≈ 18.0 mdeg/row)
    #   el_step = V_size / cols        (e.g. 300° / 16 666 ≈ 18.0 mdeg/col)
    el_step_deg = _V_SIZE_DEG / cols_per_slice
    az_step_deg = _H_SIZE_DEG / total_rows

    # Elevation: polar angle θ from zenith at each column, in radians.
    # θ_start = center_θ − V_size/2 = 90° − 150° = −60°  (past zenith looking back)
    # θ_end   = center_θ + V_size/2 = 90° + 150° = +240° (past nadir looking back)
    theta_start_deg = _CENTER_EL_POLAR_DEG - _V_SIZE_DEG / 2.0  # = −60°
    theta_deg = theta_start_deg + np.arange(cols_per_slice) * el_step_deg
    theta_rad = np.deg2rad(theta_deg)
    sin_theta = np.sin(theta_rad)  # shape (cols,) – horizontal projection factor
    cos_theta = np.cos(theta_rad)  # shape (cols,) – Z factor

    all_xyz:   list[np.ndarray] = []
    all_inten: list[np.ndarray] = []

    az_row_offset: int = 0  # cumulative row index across all slices

    for sl, rows_in_slice in zip(slices_raw, slice_rows):
        range_arr, intensity_img, _ = decode_scan(scan_dir / sl.filename)

        # Azimuth angle for each row in this slice
        az_deg = (az_row_offset + np.arange(rows_in_slice, dtype=np.float64)) * az_step_deg
        az_rad = np.deg2rad(az_deg)    # shape (rows,)
        cos_az = np.cos(az_rad)        # shape (rows,)
        sin_az = np.sin(az_rad)        # shape (rows,)

        R = range_arr.astype(np.float64)  # shape (rows, cols), NaN = no-return

        # Spherical → Cartesian using broadcasting (rows,1) × (1,cols)
        X = R * sin_theta[np.newaxis, :] * cos_az[:, np.newaxis]
        Y = R * sin_theta[np.newaxis, :] * sin_az[:, np.newaxis]
        Z = R * cos_theta[np.newaxis, :]

        valid = ~np.isnan(R)
        all_xyz.append(np.stack([X[valid], Y[valid], Z[valid]], axis=1))

        if include_intensity:
            inten_arr = np.array(intensity_img, dtype=np.uint8)
            # Ensure shape is (rows, cols); the JPEG is usually stored consistently.
            if inten_arr.shape == (range_arr.shape[1], range_arr.shape[0]):
                inten_arr = inten_arr.T
            all_inten.append(inten_arr[valid])

        az_row_offset += rows_in_slice

    xyz_out   = np.concatenate(all_xyz,   axis=0)
    inten_out = np.concatenate(all_inten, axis=0) if include_intensity else None

    return xyz_out, inten_out, {
        'num_points':   len(xyz_out),
        'num_slices':   len(slices_raw),
        'az_step_mdeg': az_step_deg * 1000.0,
        'el_step_mdeg': el_step_deg * 1000.0,
    }


def apply_pose(xyz: np.ndarray, pose: np.ndarray) -> np.ndarray:
    """Apply a 4×4 rigid-body transform to an (N, 3) point array.

    Parameters
    ----------
    xyz  : np.ndarray (N, 3)
    pose : np.ndarray (4, 4)  – row-major homogeneous transform

    Returns
    -------
    np.ndarray (N, 3) in the target coordinate frame.
    """
    ones = np.ones((len(xyz), 1), dtype=xyz.dtype)
    xyzh = np.hstack([xyz, ones])            # (N, 4)
    return (pose @ xyzh.T).T[:, :3]          # (N, 3)


def pose_from_setup_position(setup_position) -> np.ndarray:
    """Extract a 4×4 numpy pose matrix from a SetupPosition object.

    The SetupPosition.pose property returns a dict.  The RTC360 stores
    them as either a flat 16-element 'matrix' list or as separate
    'translation' + 'rotation' keys.  Both forms are handled here.

    Returns
    -------
    np.ndarray (4, 4), dtype float64
    """
    p = setup_position.pose

    if 'matrix' in p:
        m = np.array(p['matrix'], dtype=np.float64)
        if m.size == 16:
            return m.reshape(4, 4)

    # Try separate translation + rotation (quaternion or 3×3)
    if 'translation' in p and 'rotation' in p:
        t = np.array(p['translation'], dtype=np.float64)  # (3,) or (4,) with w
        r = np.array(p['rotation'],    dtype=np.float64)

        M = np.eye(4, dtype=np.float64)

        if r.size == 9:
            M[:3, :3] = r.reshape(3, 3)
        elif r.size == 4:
            M[:3, :3] = _quat_to_rot(r)

        M[:3, 3] = t[:3]
        return M

    raise ValueError(f"Unrecognised SetupPosition.pose format: {list(p.keys())}")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _quat_to_rot(q: np.ndarray) -> np.ndarray:
    """Convert a unit quaternion [x, y, z, w] to a 3×3 rotation matrix."""
    x, y, z, w = q / np.linalg.norm(q)
    return np.array([
        [1 - 2*(y*y + z*z),     2*(x*y - z*w),     2*(x*z + y*w)],
        [    2*(x*y + z*w), 1 - 2*(x*x + z*z),     2*(y*z - x*w)],
        [    2*(x*z - y*w),     2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ], dtype=np.float64)
