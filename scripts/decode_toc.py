#!/usr/bin/env python3

import shutil
import sys
from pathlib import Path

def main():
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} <project_dir>")
        sys.exit(1)

    project_dir = Path(sys.argv[1])

    if not project_dir.is_dir():
        print(f"Error: {project_dir} is not a directory")
        sys.exit(1)

    if not (project_dir / "project.rtc360").exists():
        print(f"Error: {project_dir} does not contain project.rtc360 — not an RTC360 project")
        sys.exit(1)

    encoded_name = "VGFibGVPZkNvbnRlbnQ="
    decoded_name = "TableOfContents"
    dest_filename = f".{decoded_name}.xml"

    matches = list(project_dir.rglob(encoded_name))

    if not matches:
        print("No VGFibGVPZkNvbnRlbnQ= files found.")
        return

    for src in matches:
        dest = src.parent / dest_filename
        shutil.copy2(src, dest)
        print(f"Copied: {src} -> {dest}")

    print(f"\nDone. {len(matches)} file(s) processed.")


if __name__ == "__main__":
    main()
