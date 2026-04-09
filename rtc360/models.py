from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------

@dataclass
class GnssInfo:
    lat: float
    lon: float
    altitude: float
    hdop: float
    gga: str


@dataclass
class ThumbnailRef:
    id: str
    format: int
    filename: str


# ---------------------------------------------------------------------------
# Scan-level (Setup / scan station)
# ---------------------------------------------------------------------------

@dataclass
class ScanSlice:
    id: str
    format: int
    filename: str
    capture_time: str

    @property
    def path(self) -> str:
        return self.filename


@dataclass
class ImagingSlice:
    id: str
    camera_id: int
    position_index: int
    exposure_time_ms: float
    capture_time: str
    pose: list[list[float]]   # 4×4 nested list
    format: int
    filename: str


@dataclass
class PreviewSlice:
    id: str
    format: int
    filename: str
    crc32: Optional[str] = None


@dataclass
class ScanSensors:
    altitude: Optional[float] = None
    compass_angle: Optional[float] = None
    compass_accuracy: Optional[float] = None
    gnss: Optional[GnssInfo] = None


@dataclass
class Setup:
    """A single scan station inside a Job."""
    id: str
    name: str
    creator_device: str
    creation: str
    status: str
    temperature: Optional[str]
    size: int
    path: Path                          # directory on disk
    owner_job_id: str
    scan_slices: list[ScanSlice] = field(default_factory=list)
    imaging_slices: list[ImagingSlice] = field(default_factory=list)
    preview_slices: list[PreviewSlice] = field(default_factory=list)
    thumbnail: Optional[ThumbnailRef] = None
    sensors: Optional[ScanSensors] = None
    kinematic_parameters_raw: Optional[str] = None  # raw JSON string

    @property
    def kinematic_parameters(self) -> Optional[dict]:
        if self.kinematic_parameters_raw:
            return json.loads(self.kinematic_parameters_raw)
        return None

    def __repr__(self) -> str:
        return (
            f"<Setup {self.name!r} id={self.id!r} "
            f"scans={len(self.scan_slices)} images={len(self.imaging_slices)}>"
        )


# ---------------------------------------------------------------------------
# Job-level
# ---------------------------------------------------------------------------

@dataclass
class SetupPosition:
    """Absolute pose of a scan station in project space."""
    setup_id: str
    creation_time: str
    modification_time: str
    pose_raw: str           # raw JSON string from the Pose attribute

    @property
    def pose(self) -> dict:
        return json.loads(self.pose_raw)


@dataclass
class RegistrationOffset:
    """Pairwise relative transform between two scan stations (from a .tag file)."""
    from_id: str
    to_id: str
    matrix: list[float]     # 16 floats, row-major 4×4

    @property
    def matrix_4x4(self) -> list[list[float]]:
        m = self.matrix
        return [m[0:4], m[4:8], m[8:12], m[12:16]]


@dataclass
class Link:
    """Registration link between two scan stations within a bundle."""
    from_id: str
    to_id: str
    link_type: int
    creation_time: str
    bundle_id: str


@dataclass
class Bundle:
    """A named group of linked scan stations."""
    id: str
    name: str
    creation_time: str
    modification_time: str
    links: list[Link] = field(default_factory=list)

    def __repr__(self) -> str:
        return f"<Bundle {self.name!r} id={self.id!r} links={len(self.links)}>"


@dataclass
class TagBlob:
    """A metadata blob attached to an entity (references a .tag file)."""
    id: str
    name: str
    description: str
    blob_id: str
    internal_filename: str
    original_filename: str


@dataclass
class Job:
    """A collection of scan stations sharing a registration."""
    id: str
    name: str
    description: str
    creator_device: str
    creation: str
    status: str
    path: Path
    thumbnail: Optional[ThumbnailRef] = None
    bundles: list[Bundle] = field(default_factory=list)
    tags: list[TagBlob] = field(default_factory=list)
    setup_positions: dict[str, SetupPosition] = field(default_factory=dict)
    registration_offsets: list[RegistrationOffset] = field(default_factory=list)
    setups: list[Setup] = field(default_factory=list)

    @property
    def links(self) -> list[Link]:
        return [link for bundle in self.bundles for link in bundle.links]

    def get_setup(self, setup_id: str) -> Optional[Setup]:
        return next((s for s in self.setups if s.id == setup_id), None)

    def get_bundle(self, bundle_id: str) -> Optional[Bundle]:
        return next((b for b in self.bundles if b.id == bundle_id), None)

    def get_setup_position(self, setup_id: str) -> Optional[SetupPosition]:
        return self.setup_positions.get(setup_id)

    def __repr__(self) -> str:
        return (
            f"<Job {self.name!r} id={self.id!r} "
            f"setups={len(self.setups)} bundles={len(self.bundles)}>"
        )


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------

@dataclass
class Project:
    """Root of an RTC360 project."""
    path: Path
    jobs: list[Job] = field(default_factory=list)

    def get_job(self, job_id: str) -> Optional[Job]:
        return next((j for j in self.jobs if j.id == job_id), None)

    def get_job_by_name(self, name: str) -> Optional[Job]:
        return next((j for j in self.jobs if j.name == name), None)

    def __repr__(self) -> str:
        return f"<Project path={str(self.path)!r} jobs={len(self.jobs)}>"
