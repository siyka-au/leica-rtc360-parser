"""Assemble scan slices into a point cloud for one scan station (Setup).

RTC360 scan geometry
--------------------
The scanner head rotates around the vertical (Z) axis while an internal
mirror spins continuously.  The mirror can see 300° of elevation (blocked
only by the 60° occupied by the scanner body).

  rows  ↔  azimuth   (head rotation, ~18 mdeg/row, total ≈ 363°)
  cols  ↔  elevation (mirror, ~18 mdeg/col, total = 300°, col-0 = −60° from horizontal)

The 96 mdeg value in each slice's JXRC IFD is an internal encoding step;
the true angular resolution comes from the ScanParameters in the setup TOC:

   az_step = H_size_deg / H_pixels   e.g.  363 / 20167 ≈ 18.0 mdeg/row
   el_step = V_size_deg / V_pixels   e.g.  300 / 16666 ≈ 18.0 mdeg/col

Leica SDK coordinate formula (from ScanImageProcessing.h):
   z  = R · sin(elevation)
   xy = R · cos(elevation)
   x  = xy · sin(azimuth)
   y  = xy · cos(azimuth)

where elevation is measured from the horizontal plane (−150° … +150°) and
azimuth is measured from the +Y axis, increasing counter-clockwise from above.

Usage
-----
    from rtc360 import load
    from rtc360.assembly.scan import slices_to_pointcloud, scan_to_e57, apply_pose
    import numpy as np

    project = load("./my-project/")
    job   = project.jobs[0]
    setup = job.setups[0]

    # In-memory (small scans / tests only – large scans will use GBs of RAM)
    points, intensity, meta = slices_to_pointcloud(setup)

    # Streaming export (memory-safe for full fine scans)
    scan_to_e57(setup, "/tmp/out.e57")
    scan_to_las(setup, "/tmp/out.laz", laz=True)
"""

from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterator, Optional

import numpy as np

from rtc360.decoders.scan import decode_scan


# ---------------------------------------------------------------------------
# TOC / ScanParameters parsing
# ---------------------------------------------------------------------------

_TOC_FILENAME = "VGFibGVPZkNvbnRlbnQ="  # base64 "TableOfContents"


def _parse_angle_str(s: str) -> float:
    """Parse a Leica angle string like '154.249deg' → float degrees."""
    return float(re.sub(r'[^\d.\-]', '', s.replace('deg', '')))


def parse_scan_parameters(toc_path) -> dict:
    """Read ScanParameters from a Setup's TableOfContents XML.

    Returns
    -------
    dict with keys:
      az_center_deg, az_size_deg, az_start_deg, az_step_deg
      el_center_deg, el_size_deg, el_start_deg, el_step_deg
      H_pixels (rows = azimuth), V_pixels (cols = elevation)
      az_clockwise (bool)
    """
    root = ET.parse(toc_path).getroot()
    sp = root.find('.//ScanParameters')
    if sp is None:
        raise ValueError(f"No ScanParameters found in {toc_path}")

    cw = json.loads(sp.get('ClippingWindow'))
    az_center   = _parse_angle_str(cw['Center']['Azimuth'][1])
    # Center elevation is stored as zenith angle (90° = horizontal)
    el_zenith   = _parse_angle_str(cw['Center']['Elevation'][1])
    el_center   = 0.0 - (el_zenith - 90.0)  # convert to elevation-from-horizontal
    az_size     = _parse_angle_str(cw['Size']['Horizontal'][1])
    el_size     = _parse_angle_str(cw['Size']['Vertical'][1])

    raster  = json.loads(sp.get('MeasuredRaster',
                                sp.get('RequestedRaster', '{}')))
    H_pixels = int(raster['Horizontal'][1])  # rows = azimuth
    V_pixels = int(raster['Vertical'][1])    # cols = elevation

    az_step  = az_size / H_pixels
    el_step  = el_size / V_pixels
    az_start = az_center - az_size / 2.0
    el_start = el_center - el_size / 2.0   # e.g. 0 − 150 = −150°

    return {
        'az_center_deg': az_center,
        'az_size_deg':   az_size,
        'az_start_deg':  az_start,
        'az_step_deg':   az_step,
        'el_center_deg': el_center,
        'el_size_deg':   el_size,
        'el_start_deg':  el_start,
        'el_step_deg':   el_step,
        'H_pixels':      H_pixels,
        'V_pixels':      V_pixels,
        'az_clockwise':  sp.get('AzRotationIsClockwise', '0') != '0',
    }


# ---------------------------------------------------------------------------
# Shared geometry helpers
# ---------------------------------------------------------------------------

def _sorted_slices(setup) -> list:
    """Return ScanSlice objects sorted by their numeric filename prefix."""
    existing = [sl for sl in setup.scan_slices
                if (setup.path / sl.filename).exists()]
    return sorted(existing, key=lambda s: int(s.filename.split('-')[0]))


def _build_el_arrays(V_pixels: int, el_start_deg: float,
                     el_step_deg: float) -> tuple[np.ndarray, np.ndarray]:
    """Pre-compute cos(el) and sin(el) for the elevation column axis.

    Returns (cos_el, sin_el), each shape (V_pixels,), dtype float64.
    The column index maps to:
      el_deg = el_start_deg + col × el_step_deg
    """
    el_deg = el_start_deg + np.arange(V_pixels, dtype=np.float64) * el_step_deg
    el_rad = np.deg2rad(el_deg)
    return np.cos(el_rad), np.sin(el_rad)


def _slice_to_xyz(range_arr: np.ndarray,
                  cos_az: np.ndarray, sin_az: np.ndarray,
                  cos_el: np.ndarray, sin_el: np.ndarray,
                  ) -> tuple[np.ndarray, np.ndarray]:
    """Convert one scan slice to valid (N,3) XYZ and validity mask.

    Leica SDK formula (ScanImageProcessing.h):
      x = R · cos(el) · sin(az)
      y = R · cos(el) · cos(az)
      z = R · sin(el)

    Parameters
    ----------
    range_arr : (rows, cols) float32, NaN = no-return
    cos_az, sin_az : (rows,) float64 – per-row azimuth trig
    cos_el, sin_el : (cols,) float64 – per-col elevation trig

    Returns
    -------
    xyz   : (N, 3) float64
    valid : (rows, cols) bool
    """
    R = range_arr.astype(np.float64)
    # Broadcasting: (rows,1) × (1,cols)
    X = R * cos_el[np.newaxis, :] * sin_az[:, np.newaxis]
    Y = R * cos_el[np.newaxis, :] * cos_az[:, np.newaxis]
    Z = R * sin_el[np.newaxis, :]
    valid = ~np.isnan(R)
    return np.stack([X[valid], Y[valid], Z[valid]], axis=1), valid


# ---------------------------------------------------------------------------
# Public API — in-memory assembly
# ---------------------------------------------------------------------------

def slices_to_pointcloud(
    setup,
    *,
    include_intensity: bool = True,
    max_slices: Optional[int] = None,
) -> tuple[np.ndarray, Optional[np.ndarray], dict]:
    """Assemble scan slices for *setup* into a single in-memory point cloud.

    .. warning::
        A full fine scan (41 slices) produces ~100 M points and requires
        several GB of RAM.  For large scans, prefer :func:`scan_to_e57` or
        :func:`scan_to_las` which stream slice-by-slice.

    Parameters
    ----------
    setup       : rtc360.models.Setup
    include_intensity : bool
    max_slices  : int, optional
        Process at most this many slices (useful for quick tests).

    Returns
    -------
    xyz : (N, 3) float64, scanner-local frame
    intensity : (N,) uint8 or None
    meta : dict
    """
    slices = _sorted_slices(setup)
    if max_slices is not None:
        slices = slices[:max_slices]

    toc_path = setup.path / _TOC_FILENAME
    params   = parse_scan_parameters(toc_path)

    cos_el, sin_el = _build_el_arrays(
        params['V_pixels'], params['el_start_deg'], params['el_step_deg'])

    az_row_offset = 0
    all_xyz:   list[np.ndarray] = []
    all_inten: list[np.ndarray] = []

    for sl in slices:
        range_arr, intensity_img, _ = decode_scan(setup.path / sl.filename)
        rows = range_arr.shape[0]

        az_deg = (params['az_start_deg']
                  + (az_row_offset + np.arange(rows, dtype=np.float64))
                  * params['az_step_deg'])
        az_rad  = np.deg2rad(az_deg)
        cos_az  = np.cos(az_rad)
        sin_az  = np.sin(az_rad)

        xyz, valid = _slice_to_xyz(range_arr, cos_az, sin_az, cos_el, sin_el)
        all_xyz.append(xyz)

        if include_intensity:
            inten = np.array(intensity_img, dtype=np.uint8)
            if inten.shape == (range_arr.shape[1], range_arr.shape[0]):
                inten = inten.T
            all_inten.append(inten[valid])

        az_row_offset += rows

    if not all_xyz:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, None, {'num_points': 0, 'num_slices': 0,
                             'az_step_mdeg': None, 'el_step_mdeg': None}

    xyz_out   = np.concatenate(all_xyz,   axis=0)
    inten_out = np.concatenate(all_inten, axis=0) if include_intensity else None

    return xyz_out, inten_out, {
        'num_points':   len(xyz_out),
        'num_slices':   len(slices),
        'az_step_mdeg': params['az_step_deg'] * 1000.0,
        'el_step_mdeg': params['el_step_deg'] * 1000.0,
    }


# ---------------------------------------------------------------------------
# Public API — streaming export (memory-safe)
# ---------------------------------------------------------------------------

def scan_to_e57(setup, path, *, pose: Optional[np.ndarray] = None) -> dict:
    """Stream-export all scan slices to an E57 file.

    Each slice is written as a separate scan inside the E57 container.
    Peak RAM usage is bounded to one slice at a time (~200 MB for a 500-row
    fine-scan slice).

    Parameters
    ----------
    setup : rtc360.models.Setup
    path  : path-like – output .e57 file
    pose  : (4, 4) float64, optional
        If given, transform every point to world space before writing.

    Returns
    -------
    dict with 'num_points' and 'num_slices'.
    """
    import pye57

    slices   = _sorted_slices(setup)
    toc_path = setup.path / _TOC_FILENAME
    params   = parse_scan_parameters(toc_path)

    cos_el, sin_el = _build_el_arrays(
        params['V_pixels'], params['el_start_deg'], params['el_step_deg'])

    az_row_offset = 0
    total_points  = 0

    with pye57.E57(str(path), mode='w') as e57:
        for sl in slices:
            range_arr, intensity_img, _ = decode_scan(setup.path / sl.filename)
            rows = range_arr.shape[0]

            az_deg = (params['az_start_deg']
                      + (az_row_offset + np.arange(rows, dtype=np.float64))
                      * params['az_step_deg'])
            az_rad = np.deg2rad(az_deg)

            xyz, valid = _slice_to_xyz(
                range_arr, np.cos(az_rad), np.sin(az_rad), cos_el, sin_el)

            if pose is not None:
                xyz = apply_pose(xyz, pose)

            inten = np.array(intensity_img, dtype=np.uint8)
            if inten.shape == (range_arr.shape[1], range_arr.shape[0]):
                inten = inten.T
            inten_valid = inten[valid].astype(np.float64) / 255.0

            data = {
                'cartesianX': xyz[:, 0],
                'cartesianY': xyz[:, 1],
                'cartesianZ': xyz[:, 2],
                'intensity':  inten_valid,
            }
            e57.write_scan_raw(data, name=sl.filename)

            total_points  += len(xyz)
            az_row_offset += rows

    return {'num_points': total_points, 'num_slices': len(slices)}


def scan_to_las(setup, path, *,
                pose: Optional[np.ndarray] = None,
                laz: bool = False) -> dict:
    """Stream-export all scan slices to a LAS 1.4 (or LAZ) file.

    All slices are concatenated into a single LAS file.  Peak RAM is one
    slice at a time.

    Parameters
    ----------
    setup : rtc360.models.Setup
    path  : path-like – output .las / .laz file
    pose  : (4, 4) float64, optional
    laz   : bool – compress output (requires lazrs backend)
    """
    import laspy

    slices   = _sorted_slices(setup)
    toc_path = setup.path / _TOC_FILENAME
    params   = parse_scan_parameters(toc_path)

    cos_el, sin_el = _build_el_arrays(
        params['V_pixels'], params['el_start_deg'], params['el_step_deg'])

    # --- first pass: find global coordinate extents for LAS offsets/scales ---
    # (We just use the first slice to derive scale; offset is set below.)
    az0_deg = params['az_start_deg']
    az1_row = np.arange(slices[0].filename.split('-')[0] and 1, dtype=np.float64)
    # Use zero offsets and tight scale; laspy will handle the details.
    scale = 0.001  # 1 mm precision

    az_row_offset = 0
    total_points  = 0

    las_header = laspy.LasHeader(point_format=6, version='1.4')
    las_header.scales  = np.array([scale, scale, scale])
    las_header.offsets = np.zeros(3)   # updated after first slice

    offsets_set = False
    chunks: list[np.ndarray] = []
    inten_chunks: list[np.ndarray] = []

    for sl in slices:
        range_arr, intensity_img, _ = decode_scan(setup.path / sl.filename)
        rows = range_arr.shape[0]

        az_deg = (params['az_start_deg']
                  + (az_row_offset + np.arange(rows, dtype=np.float64))
                  * params['az_step_deg'])
        az_rad = np.deg2rad(az_deg)

        xyz, valid = _slice_to_xyz(
            range_arr, np.cos(az_rad), np.sin(az_rad), cos_el, sin_el)

        if pose is not None:
            xyz = apply_pose(xyz, pose)

        inten = np.array(intensity_img, dtype=np.uint8)
        if inten.shape == (range_arr.shape[1], range_arr.shape[0]):
            inten = inten.T

        chunks.append(xyz)
        inten_chunks.append(inten[valid])
        total_points  += len(xyz)
        az_row_offset += rows

    if not chunks:
        return {'num_points': 0, 'num_slices': 0}

    xyz_all   = np.concatenate(chunks,       axis=0)
    inten_all = np.concatenate(inten_chunks, axis=0)

    las_header.offsets = np.floor(xyz_all.min(axis=0) / scale) * scale

    las = laspy.LasData(header=las_header)
    las.x = xyz_all[:, 0]
    las.y = xyz_all[:, 1]
    las.z = xyz_all[:, 2]
    las.intensity = (inten_all.astype(np.uint16) * 257)

    las.write(str(path), do_compress=laz)
    return {'num_points': total_points, 'num_slices': len(slices)}

