#!/usr/bin/env python3
"""
read_project.py — inspect a Leica RTC360 project from the command line.

Usage:
    ./read_project.py ./some-folder/
    ./read_project.py ./some-folder/project.rtc360
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import rtc360


def main():
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <project_dir_or_rtc360_file>")
        sys.exit(1)

    project = rtc360.load(Path(sys.argv[1]))

    print(f"Project: {project.path}")
    print(f"  Jobs: {len(project.jobs)}")

    for job in project.jobs:
        print()
        print(f"  Job: {job.name!r}  [{job.id}]")
        print(f"    Device:  {job.creator_device}")
        print(f"    Created: {job.creation}")
        print(f"    Status:  {job.status}")

        if job.bundles:
            print(f"    Bundles ({len(job.bundles)}):")
            for bundle in job.bundles:
                print(f"      {bundle.name!r}  [{bundle.id}]  links={len(bundle.links)}")

        if job.registration_offsets:
            print(f"    Registration offsets: {len(job.registration_offsets)}")

        if job.tags:
            print(f"    Tags: {len(job.tags)}")

        print(f"    Setups ({len(job.setups)}):")
        for setup in job.setups:
            pos = job.get_setup_position(setup.id)
            gnss = setup.sensors.gnss if setup.sensors else None
            gnss_str = (
                f"  gnss=({gnss.lat:.5f}, {gnss.lon:.5f})" if gnss else ""
            )
            print(
                f"      {setup.name!r}  [{setup.id}]"
                f"  scans={len(setup.scan_slices)}"
                f"  images={len(setup.imaging_slices)}"
                f"  temp={setup.temperature}"
                f"{gnss_str}"
                + (f"  pose=✓" if pos else "")
            )


if __name__ == "__main__":
    main()
