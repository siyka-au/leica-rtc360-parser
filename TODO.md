# RTC360 Pipeline TODO

## Format IDs

| format | extension    | codec / structure                                   | status       |
|--------|--------------|-----------------------------------------------------|--------------|
| 12     | `.cubemap`   | unknown (JXRC parse fails)                          | ❓ unknown   |
| 13     | `.img`       | JPEG-LS 12-bit Bayer CFA (short exposure)           | ✅ decoded   |
| 15     | `.cubemap`   | JXRC float32 — range in mm, 512×512                 | ✅ decoded   |
| 16     | `.cubemap`   | JXRC float32 — reflectance 0–1, 512×512             | ✅ decoded   |
| 17     | `.cubemap`   | OpenEXR DWA RGB panorama                            | ❌ undecodable (DWA chunk error) |
| 18     | `.thumbnail` | 12-byte header + raw RGB bytes                      | ✅ decoded   |
| 21     | `.scan`      | SCV6 → JXRC float32 range + JPEG intensity          | ✅ decoded   |
| 22     | `.cubemap`   | JXRC float32 — all-NaN (purpose unknown)            | ❓ unclear   |
| 23     | `.img`       | JPEG-LS 12-bit Bayer CFA (proper exposure, expIdx=3)| ✅ decoded   |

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
- [x] Decode `.scan` format=21: SCV6 → JXRC float32 range + JPEG intensity
      IFD step_x/y = 96 mdeg (encoding artifact); actual angular res = 18 mdeg from ScanParameters
      rows = azimuth (head rotation), cols = elevation (mirror, −150° to +150°)
      Leica SDK formula: x=R·cos(el)·sin(az), y=R·cos(el)·cos(az), z=R·sin(el)
- [x] Decode `.cubemap` fmt=15 (range mm), 16 (reflectance), 22 (all-NaN / unknown)
- [x] fmt=17 OpenEXR DWA RGB panorama identified but undecodable (chunk table error in all libs)
- [x] Python library `rtc360/` — full object model + loader
- [x] CLI `read_project.py`
- [x] `RTC360_FORMAT.md` — full binary format documentation
- [x] Leica RTC360 SDK (C header) found and consulted — confirmed coordinate formula
- [ ] Inspect `KinematicParameters` JSON — identify camera intrinsic parameters
- [ ] Understand `.cubemap` format=12 encoding

---

## Phase 1 — Decoders ✅

- [x] `rtc360/decoders/__init__.py`
- [x] `rtc360/decoders/scan.py` — SCV6 decode, JXRC range + JPEG intensity
- [x] `rtc360/decoders/cubemap.py` — fmt 15/16/22
- [x] `rtc360/decoders/thumbnail.py` — fmt 18
- [x] `rtc360/decoders/img.py` — JPEG-LS Bayer + bilinear demosaic + DNG colour matrix
      expIdx=3 files (765 rows) give correct colour; expIdx=0-2 are short-exposure (avoid)
      BlackLevel≈199–215, WhiteLevel=4095, RGGB pattern, ColorMatrix1 (XYZ_D50→Camera)

---

## Phase 2 — Point cloud geometry ✅

- [x] `rtc360/assembly/scan.py`:
      `parse_scan_parameters(toc)` — reads az/el start, step, pixel counts from Setup TOC XML
      `slices_to_pointcloud(setup, max_slices=N)` — in-memory assembly (use max_slices for tests)
      `scan_to_e57(setup, path)` — streaming E57 export, one slice at a time (~200 MB peak RAM)
      `scan_to_las(setup, path, laz=True)` — streaming LAS/LAZ export
      `apply_pose(xyz, pose)` — apply 4×4 SetupPosition matrix to transform to world frame
- [x] Verified geometry: Z range −10 to +8 m for indoor Van Leeuwen setup ✓
- [x] Streaming exports tested: 3 slices (25 M pts) → 402 MB E57 / 36 MB LAZ in 9 s

---

## Phase 3 — Export ✅

- [x] `pip install pye57 laspy[lazrs]`
- [x] `rtc360/export/e57.py` — `write_e57(path, xyz, intensity, rgb)`
- [x] `rtc360/export/las.py` — `write_las(path, xyz, intensity, rgb, laz=False)`
- [x] `rtc360/export/__init__.py`
- [ ] `scripts/export_e57.py` — CLI: project path + job name → full E57
- [ ] `scripts/export_las.py` — CLI: project path + job name → LAS/LAZ
- [ ] Wire `scan_to_e57` / `scan_to_las` into CLI scripts with SetupPosition pose transform

---

## Phase 4 — Colour projection

Assign RGB from camera tiles to LiDAR points.

- [ ] Inspect `KinematicParameters` JSON — extract focal length, principal point, distortion,
      and camera↔scanner extrinsic transform
- [ ] `rtc360/assembly/colour.py`:
      `colourise(xyz_local, setup) → colours: Nx3 uint8`
      use expIdx=3 `.img` tiles; project local XYZ via extrinsic + intrinsics → pixel coords
      sample bilinear RGB; keep nearest-camera assignment per point

---

## Deferred / optional

- [ ] OpenEXR DWA decode — try `minexr` or older OpenEXR 2.x for cubemap fmt=17
- [ ] HDR merge across all 5 exposure brackets per tile
- [ ] Panorama stitching: stitch 180 `.img` tiles into 360° equirectangular
- [ ] `.cubemap` format=12 reverse engineering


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
