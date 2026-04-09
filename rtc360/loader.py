"""
Parsing logic for the Leica RTC360 project file format.

All XML files are named VGFibGVPZkNvbnRlbnQ= (base64 for "TableOfContent")
and are stored without extension inside the project directory tree.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from .models import (
    Bundle,
    GnssInfo,
    ImagingSlice,
    Job,
    Link,
    PreviewSlice,
    Project,
    RegistrationOffset,
    ScanSensors,
    ScanSlice,
    Setup,
    SetupPosition,
    TagBlob,
    ThumbnailRef,
)

_TOC_FILENAME = "VGFibGVPZkNvbnRlbnQ="
_MARKER_FILENAME = "project.rtc360"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def load(path: Path) -> Project:
    """Load an RTC360 project from a path.

    *path* may be:
    - a directory containing ``project.rtc360``
    - the ``project.rtc360`` file itself
    """
    path = Path(path)

    if path.is_dir():
        project_dir = path
        marker = project_dir / _MARKER_FILENAME
        if not marker.exists():
            raise FileNotFoundError(
                f"No {_MARKER_FILENAME} found in {project_dir}. "
                "Not an RTC360 project directory."
            )
    elif path.is_file() and path.name == _MARKER_FILENAME:
        project_dir = path.parent
    else:
        raise ValueError(
            f"Expected a directory or a {_MARKER_FILENAME} file, got: {path}"
        )

    jobs = _load_jobs(project_dir)
    return Project(path=project_dir, jobs=jobs)


# ---------------------------------------------------------------------------
# Job discovery and loading
# ---------------------------------------------------------------------------

def _load_jobs(project_dir: Path) -> list[Job]:
    jobs = []
    for subdir in sorted(project_dir.iterdir()):
        if not subdir.is_dir():
            continue
        toc = subdir / _TOC_FILENAME
        if not toc.exists():
            continue
        root = _parse_xml(toc)
        if root.tag != "Job":
            continue
        jobs.append(_load_job(subdir, root))
    return jobs


def _load_job(job_dir: Path, root: ET.Element) -> Job:
    # Thumbnail
    thumbnail = None
    thumb_el = root.find("Thumbnail")
    if thumb_el is not None:
        thumbnail = ThumbnailRef(
            id=thumb_el.get("Id", ""),
            format=int(thumb_el.get("Format", "0")),
            filename=thumb_el.get("FileName", ""),
        )

    # Bundles (collect links into each bundle below)
    bundles_by_id: dict[str, Bundle] = {}
    for b_el in root.findall("Bundles/Bundle"):
        b = Bundle(
            id=b_el.get("Id", ""),
            name=b_el.get("Name", ""),
            creation_time=b_el.get("CreationTime", ""),
            modification_time=b_el.get("ModificationTime", ""),
        )
        bundles_by_id[b.id] = b

    # Links (attach to their bundle)
    for l_el in root.findall("Links/Link"):
        link = Link(
            from_id=l_el.get("from", ""),
            to_id=l_el.get("to", ""),
            link_type=int(l_el.get("Type", "0")),
            creation_time=l_el.get("CreationTime", ""),
            bundle_id=l_el.get("BundleId", ""),
        )
        bundle = bundles_by_id.get(link.bundle_id)
        if bundle is not None:
            bundle.links.append(link)

    # Tags
    tags = []
    for tag_el in root.findall("Tags/Tag"):
        blob_el = tag_el.find("Blob")
        if blob_el is None:
            continue
        tags.append(TagBlob(
            id=tag_el.get("Id", ""),
            name=tag_el.get("Name", ""),
            description=tag_el.get("Description", ""),
            blob_id=blob_el.get("Id", ""),
            internal_filename=blob_el.get("InternalFilename", ""),
            original_filename=blob_el.get("OriginalFilename", ""),
        ))

    # SetupPositions file
    setup_positions = _load_setup_positions(job_dir)

    # Registration offsets from all .tag files
    registration_offsets = _load_registration_offsets(job_dir)

    # Scan station subfolders
    setups = _load_setups(job_dir)

    return Job(
        id=root.get("Id", ""),
        name=root.get("Name", ""),
        description=root.get("Description", ""),
        creator_device=root.get("CreatorDevice", ""),
        creation=root.get("Creation", ""),
        status=root.get("Status", ""),
        path=job_dir,
        thumbnail=thumbnail,
        bundles=list(bundles_by_id.values()),
        tags=tags,
        setup_positions=setup_positions,
        registration_offsets=registration_offsets,
        setups=setups,
    )


# ---------------------------------------------------------------------------
# SetupPositions
# ---------------------------------------------------------------------------

def _load_setup_positions(job_dir: Path) -> dict[str, SetupPosition]:
    sp_file = job_dir / "SetupPositions"
    if not sp_file.exists():
        return {}

    root = _parse_xml(sp_file)
    positions: dict[str, SetupPosition] = {}
    for el in root.findall("SetupPosition"):
        setup_id = el.get("SetupId", "")
        positions[setup_id] = SetupPosition(
            setup_id=setup_id,
            creation_time=el.get("CreationTime", ""),
            modification_time=el.get("ModificationTime", ""),
            pose_raw=el.get("Pose", "{}"),
        )
    return positions


# ---------------------------------------------------------------------------
# Registration offsets (.tag files)
# ---------------------------------------------------------------------------

def _load_registration_offsets(job_dir: Path) -> list[RegistrationOffset]:
    offsets: list[RegistrationOffset] = []
    seen: set[tuple[str, str]] = set()

    # Sort .tag files by modification time so the latest wins for duplicates
    tag_files = sorted(job_dir.glob("*.tag"), key=lambda p: p.stat().st_mtime)

    for tag_file in tag_files:
        root = _parse_xml(tag_file)
        for entry in root.findall("entry"):
            key = entry.get("key", "")
            # key format: <fromId>_<toId>_Offset
            match = re.match(
                r"^([0-9a-f-]{36})_([0-9a-f-]{36})_Offset$", key, re.IGNORECASE
            )
            if not match:
                continue
            from_id, to_id = match.group(1), match.group(2)
            pair = (from_id, to_id)
            if pair in seen:
                continue  # already loaded from an earlier (older) file
            seen.add(pair)
            matrix = [float(v) for v in (entry.text or "").split()]
            offsets.append(RegistrationOffset(
                from_id=from_id,
                to_id=to_id,
                matrix=matrix,
            ))
    return offsets


# ---------------------------------------------------------------------------
# Scan stations (Setup subfolders)
# ---------------------------------------------------------------------------

def _load_setups(job_dir: Path) -> list[Setup]:
    setups = []
    for subdir in sorted(job_dir.iterdir()):
        if not subdir.is_dir():
            continue
        toc = subdir / _TOC_FILENAME
        if not toc.exists():
            continue
        root = _parse_xml(toc)
        if root.tag != "Setup":
            continue
        setups.append(_load_setup(subdir, root))
    return setups


def _load_setup(setup_dir: Path, root: ET.Element) -> Setup:
    # Scan slices
    scan_slices = [
        ScanSlice(
            id=el.get("id", ""),
            format=int(el.get("format", "0")),
            filename=el.get("filename", ""),
            capture_time=el.get("captureTime", ""),
        )
        for el in root.findall("Scan/ScanSlices/ScanSlice")
    ]

    # Imaging slices
    imaging_slices = [
        ImagingSlice(
            id=el.get("id", ""),
            camera_id=int(el.get("cameraId", "0")),
            position_index=int(el.get("positionIndex", "0")),
            exposure_time_ms=float(el.get("exposureTimeInMilliseconds", "0")),
            capture_time=el.get("captureTime", ""),
            pose=_parse_pose_matrix(el.get("pose", "")),
            format=int(el.get("format", "0")),
            filename=el.get("filename", ""),
        )
        for el in root.findall("Imaging/ImagingSlices/ImagingSlice")
    ]

    # Preview slices
    preview_slices = [
        PreviewSlice(
            id=el.get("id", ""),
            format=int(el.get("format", "0")),
            filename=el.get("filename", ""),
            crc32=el.get("crc32"),
        )
        for el in root.findall("Preview/LwpoSlice")
    ]

    # Thumbnail
    thumbnail = None
    thumb_el = root.find("Preview/Thumbnail")
    if thumb_el is not None:
        thumbnail = ThumbnailRef(
            id=thumb_el.get("id", ""),
            format=int(thumb_el.get("format", "0")),
            filename=thumb_el.get("filename", ""),
        )

    # Sensors
    sensors = _load_scan_sensors(root)

    # Kinematic parameters (raw JSON string)
    kp_el = root.find("KinematicParameters")
    kinematic_raw = kp_el.text if kp_el is not None else None

    return Setup(
        id=root.get("Id", ""),
        name=root.get("Name", ""),
        creator_device=root.get("CreatorDevice", ""),
        creation=root.get("Creation", ""),
        status=root.get("Status", ""),
        temperature=root.get("Temperature"),
        size=int(root.get("Size", "0")),
        path=setup_dir,
        owner_job_id=_find_attr(root, "OwnerJob", "Id"),
        scan_slices=scan_slices,
        imaging_slices=imaging_slices,
        preview_slices=preview_slices,
        thumbnail=thumbnail,
        sensors=sensors,
        kinematic_parameters_raw=kinematic_raw,
    )


def _load_scan_sensors(root: ET.Element) -> ScanSensors:
    sensors = ScanSensors()

    alt_el = root.find("Sensors/Altitude")
    if alt_el is not None and alt_el.text:
        try:
            sensors.altitude = float(alt_el.text)
        except ValueError:
            pass

    comp_el = root.find("Sensors/Compass")
    if comp_el is not None:
        _try_set_float(comp_el, "angle", lambda v: setattr(sensors, "compass_angle", v))
        _try_set_float(comp_el, "accuracy", lambda v: setattr(sensors, "compass_accuracy", v))

    gnss_el = root.find("Sensors/Gnss")
    if gnss_el is not None:
        gga_el = gnss_el.find("GGA")
        try:
            sensors.gnss = GnssInfo(
                lat=float(gnss_el.get("lat", "0")),
                lon=float(gnss_el.get("lon", "0")),
                altitude=float(gnss_el.get("altitude", "0")),
                hdop=float(gnss_el.get("hdop", "0")),
                gga=(gga_el.text or "").strip() if gga_el is not None else "",
            )
        except (ValueError, TypeError):
            pass

    return sensors


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_xml(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _find_attr(root: ET.Element, tag: str, attr: str) -> str:
    el = root.find(tag)
    return el.get(attr, "") if el is not None else ""


def _try_set_float(el: ET.Element, attr: str, setter) -> None:
    val = el.get(attr)
    if val is not None:
        try:
            setter(float(val))
        except ValueError:
            pass


def _parse_pose_matrix(pose_str: str) -> list[list[float]]:
    """Parse the [[r0,r1,r2,t][...][...][...]] pose format into a 4×4 nested list."""
    nums = [float(x) for x in re.findall(r"[-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?", pose_str)]
    if len(nums) == 16:
        return [nums[0:4], nums[4:8], nums[8:12], nums[12:16]]
    return []
