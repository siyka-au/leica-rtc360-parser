# RTC360 Pipeline TODO

## Format IDs

| format | extension    | codec / structure                           | status     |
|--------|--------------|---------------------------------------------|------------|
| 12     | `.cubemap`   | unknown (JXRC parse fails)                  | ❓ unknown  |
| 13     | `.img`       | JPEG-LS 12-bit Bayer CFA (fast bracket)     | 🔧 partial |
| 15     | `.cubemap`   | JXRC float32 — range in mm, 512×512         | ✅ decoded  |
| 16     | `.cubemap`   | JXRC float32 — reflectance 0–1, 512×512     | ✅ decoded  |
| 17     | `.cubemap`   | raw OpenEXR — full HDR panorama             | ✅ decoded  |
| 18     | `.thumbnail` | 12-byte header + raw RGB bytes              | ✅ decoded  |
| 21     | `.scan`      | SCV6 → JXRC float32 range + JPEG intensity | ✅ decoded  |
| 22     | `.cubemap`   | JXRC float32 — all-NaN (purpose unknown)    | ❓ unclear  |
| 23     | `.img`       | JPEG-LS 12-bit Bayer CFA (full quality)     | 🔧 partial |

---

## Phase 0 — Reverse engineering & format documentation ✅

- [x] Parse `project.rtc360` marker + job/setup discovery
- [x] Parse Job XML: bundles, links, tags, thumbnail ref
- [x] Parse `SetupPositions`: absolute 4×4 world-space pose per station
- [x] Parse `.tag` files: pairwise 4×4 registration offsets (bundle adjustment inputs)
- [x] Parse Setup XML: all slices, sensors, KinematicParameters (stored as raw JSON)
- [x] Understand bundle/registration model:
      `SetupPositions` = final registered world poses (scanner-computed, ready to use directly)
      `RegistrationOffset` (.tag) = pairwise relative transforms fed into bundle adjustment
      `Bundle`/`Link` = graph bookkeeping only — no re-registration needed by us
- [x] Decode `.thumbnail` format=18 → PNG
- [x] Decode `.scan` format=21: SCV6 header → JXRC float32 range (metres) + JPEG intensity
      96 mdeg/pixel angular resolution; 6 or 41 slices per station
      Block A: JXRC at offset 28; Block B: JPEG at offset 28+jxrc_size+16
      IFD tags 0xBC80–0xBC83: dims + angular res; 0xBCC0/1: data offsets
- [x] Decode `.cubemap` fmt=15 (range mm), 16 (reflectance), 17 (OpenEXR), 22 (all-NaN)
      11-byte pre-header; JXRC at offset 11; OpenEXR at offset 11 for fmt=17
- [x] Python library `rtc360/` — full object model + loader
- [x] CLI `read_project.py`
- [x] `RTC360_FORMAT.md` — full binary format documentation
- [ ] Inspect `KinematicParameters` JSON from a real Setup XML — identify camera intrinsic
      structure (focal length, principal point, distortion, camera↔scanner extrinsic)
- [ ] Understand `.cubemap` format=12 encoding (JXRC parse fails; unknown codec)
- [ ] Confirm format=13 vs format=23 structural difference (or confirm identical)

---

## Phase 1 — Package reorganisation + decoder consolidation

Move decoder logic from `scripts/` into importable `rtc360/decoders/` subpackage.
Scripts become thin argparse wrappers with no duplicated logic.

- [ ] Create `rtc360/decoders/__init__.py`
- [ ] `rtc360/decoders/scan.py` — from `scripts/decode_scan.py`
- [ ] `rtc360/decoders/cubemap.py` — from `scripts/decode_cubemap.py`
- [ ] `rtc360/decoders/thumbnail.py` — from `scripts/decode_thumbnail.py`
- [ ] `rtc360/decoders/img.py` — from `scripts/decode_img.py`, improved:
      select single best-exposed bracket per tile (highest `exposure_time_ms`)
      upgrade Bayer demosaic: nearest-neighbour → bilinear (or AHD)
      return uint16 RGB array (preserve 12-bit depth)
      install `colour-demosaicing` or `opencv-python-headless`
- [ ] Refactor `scripts/decode_*.py` to import from `rtc360.decoders`

---

## Phase 2 — Point cloud geometry

Assemble scan slices into XYZ point cloud in scanner-local frame.

- [ ] Create `rtc360/assembly/__init__.py`
- [ ] Create `rtc360/assembly/scan.py`:
      `slices_to_pointcloud(setup, scan_dir) → (xyz: Nx3 float64, intensity: N float32, pose: 4×4)`
      per slice: build azimuth/elevation grid from IFD step_x_mdeg / step_y_mdeg
      spherical → Cartesian: x=r·cos(el)·cos(az), y=r·cos(el)·sin(az), z=r·sin(el)
      drop NaN rows; carry intensity from Block B JPEG as scalar attribute
- [ ] Verify: inter-station distances from assembled clouds should match SetupPositions separations

---

## Phase 3 — Colour projection

Assign RGB from camera tiles to LiDAR points.

- [ ] Inspect `KinematicParameters` JSON (blocker for projection; angular fallback available)
- [ ] Create `rtc360/assembly/colour.py`:
      `colourise(xyz_local, setup, img_dir) → colours: Nx3 uint8`
      per ImagingSlice: decode best-exposed `.img` tile → uint16 RGB
      project local XYZ through ImagingSlice.pose (extrinsic) + KinematicParameters intrinsics
      sample bilinear RGB; keep nearest-camera assignment per point
      fallback if intrinsics absent: assign colour by angular proximity (az/el match)
- [ ] Apply `LwpoColorCorrection` matrix from Setup XML (white balance / exposure correction)

---

## Phase 4 — Export

### E57 (primary)
Richer format: native spherical coordinates, multi-scan in one file, embedded images, per-scan pose.

- [ ] `pip install pye57`
- [ ] Create `rtc360/export/__init__.py`
- [ ] Create `rtc360/export/e57.py`:
      `write_e57(job, output_path, include_images=False)`
      one `data3D` entry per Setup; store points as spherical (range, az, el) — no conversion loss
      per-station pose from SetupPosition: decompose 4×4 → quaternion + translation for E57 pose
      embed intensity as scalar; embed RGB if colourisation was run
      optionally attach format=17 OpenEXR panorama (converted to PNG) as E57 image

### LAS/LAZ (secondary)
Broad GIS / CloudCompare / QGIS compatibility.

- [ ] `pip install laspy[lazrs]`
- [ ] Create `rtc360/export/las.py`:
      `write_las(job, output_path)`
      points pre-transformed to world space via SetupPosition pose per station
      all stations merged into one file; PointSourceID tags per-station origin
      LAS 1.4, point format 7 (XYZRGB + intensity)

### Pipeline CLIs
- [ ] `scripts/export_e57.py` — project path → E57 (all jobs or named job)
- [ ] `scripts/export_las.py` — project path → LAS/LAZ (all jobs or named job)

---

## Deferred / optional

- [ ] HDR merge: merge all 5 exposure brackets per camera tile into linear EXR
      (single best exposure sufficient for now)
- [ ] Panorama stitching: stitch 180 `.img` tiles into full 360° equirectangular image
      using ImagingSlice pose matrices + camera intrinsics
- [ ] `.cubemap` format=12 — identify unknown encoding
- [ ] `.cubemap` format=22 — confirm semantics (all-NaN observed; secondary range channel?)
