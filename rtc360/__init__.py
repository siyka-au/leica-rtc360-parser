"""
rtc360 — Python library for reading Leica RTC360 project files.

Usage::

    from rtc360 import load

    project = load("./some-folder/project.rtc360")
    # or just pass the directory:
    project = load("./some-folder/")

    for job in project.jobs:
        print(job)
        for setup in job.setups:
            print(" ", setup)
"""
from .loader import load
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

__all__ = [
    "load",
    "Project",
    "Job",
    "Setup",
    "Bundle",
    "Link",
    "TagBlob",
    "SetupPosition",
    "RegistrationOffset",
    "ScanSlice",
    "ImagingSlice",
    "PreviewSlice",
    "ThumbnailRef",
    "ScanSensors",
    "GnssInfo",
]
