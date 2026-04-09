# Leica RTC360 Project Format

## Directory Structure

```
<project>/
├── project.rtc360               ← empty marker file (presence flags an RTC360 project)
├── <JobName>-<Id>/              ← Job folder (client/site name + short random suffix)
│   ├── VGFibGVPZkNvbnRlbnQ=    ← Job-level TableOfContent XML
│   ├── SetupPositions           ← Absolute 3D poses for every scan station
│   ├── <uuid>.tag               ← Pairwise scan-to-scan registration offset transforms
│   ├── <uuid>.thumbnail         ← Binary preview thumbnail of the job
│   └── <ScanName>-<Id>/         ← One folder per scan station
│       ├── VGFibGVPZkNvbnRlbnQ= ← Setup XML (main metadata for this scan)
│       ├── <N>-<uuid>.scan       ← Binary LiDAR point cloud slices
│       ├── <N>-<uuid>.cubemap    ← Binary preview cubemap images
│       └── raw_<pos>_<cam>_<exp>_<uuid>.img  ← Raw HDR camera images
```

## File Reference

### `project.rtc360`
Empty file. Its presence is the sole signal that the directory is an RTC360 project.

---

### Job folder: `VGFibGVPZkNvbnRlbnQ=` (`TableOfContent`)
Root element: `<Job Id="..." Name="..." ...>`

Contains:
- `<Setups>` — lists every `<Setup Id="..."/>` (scan station) in this job
- `<Links>` — pairs of scan IDs that were registered to each other, each referencing a `BundleId` that matches a `.tag` file
- `<Tags>` — references to `.tag` blob files by UUID and internal filename

---

### Job folder: `SetupPositions`
Root element: `<Positions Id="..." ...>`

One `<SetupPosition SetupId="..." Pose="..."/>` per scan station. The `Pose` is a JSON-encoded 4×4 transformation matrix giving the scan's absolute position and orientation in project space (metres).

---

### Job folder: `<uuid>.tag`
Root element: `<meta version="1.0.0">`

Each `<entry>` key has the form:

```
<setupId_A>_<setupId_B>_Offset
```

The value is a flat 4×4 row-major transformation matrix (the relative transform from station A to station B as measured during registration).

Multiple `.tag` files exist per job — they accumulate as more pairwise registrations are added. The latest file contains all previous offsets plus new ones.

---

### Scan folder: `VGFibGVPZkNvbnRlbnQ=` (`TableOfContent`)
Root element: `<Setup Id="..." Name="..." CreatorDevice="..." Creation="..." ...>`

Key attributes on `<Setup>`:
| Attribute | Description |
|---|---|
| `Id` | UUID of this scan station — matches `SetupId` in `SetupPositions` and `.tag` keys |
| `Name` | Human-readable scan name (e.g. `205221-001`) |
| `CreatorDevice` | Scanner serial (e.g. `RTC360-2985101`) |
| `Status` | `Completed` once scan is finished |
| `Size` | Total data size in bytes |
| `WhitePoint` | Colour calibration white point |
| `LwpoColorCorrection` | JSON colour correction matrix |

Child elements:
- **`<OwnerJob Id="..."/>`** — UUID of the parent job; links back to the job-level `VGFibGVPZkNvbnRlbnQ=`
- **`<Scan><ScanSlices>`** — each `<ScanSlice id="..." filename="N-<uuid>.scan" captureTime="..."/>` references a binary `.scan` file
- **`<Imaging><ImagingSlices>`** — each `<ImagingSlice id="..." cameraId="0|1|2" positionIndex="N" exposureTimeInMilliseconds="..." pose="[[...]]" filename="raw_<pos>_<cam>_<exp>_<uuid>.img"/>` references a raw image file; the `pose` is a 4×4 matrix for that camera at that position
- **`<Preview>`** — `<LwpoSlice>` entries → `.cubemap` files; `<Thumbnail>` → `.thumbnail` file
- **`<Sensors>`** — tilt/IMU matrix, altitude, compass bearing, GNSS fix (`<Gnss lat="..." lon="..." altitude="...">` including raw NMEA `$GGA` sentence)
- **`<KinematicParameters>`** — JSON blob of scanner-internal geometric calibration (axis errors, range calibration, warmup factors, camera intrinsics)

---

## Binary File Formats

### Design philosophy

The binary formats are not invented from scratch. Leica chose existing codecs for the hard data-compression problems, wrapped them in thin proprietary headers for seeking and metadata, and extended existing container metadata mechanisms (JXRC IFD tags) rather than writing new ones.

```
┌──────────────────────┬──────────────────────────────────────────────────────┐
│ Problem              │ Solution                                             │
├──────────────────────┼──────────────────────────────────────────────────────┤
│ Float range data     │ JPEG XR (JXRC) float32 — native float support,       │
│ with compression     │   lossless-ish, excellent compression ratio          │
│ Intensity image      │ Standard JPEG — already solved, lossy OK             │
│ Raw camera image     │ JPEG-LS 12-bit — lossless, 12-bit capable,           │
│   (12-bit Bayer)     │   standardised (ISO 14495)                           │
│ HDR panorama         │ OpenEXR — industry standard for multi-channel float  │
│ Thumbnail            │ Raw RGB with trivial 3×uint32 header                 │
│ Container metadata   │ JXRC IFD with Leica-namespace tags (0xBC**)         │
│ XML obfuscation      │ Base64-encoded filenames; content is plain XML       │
└──────────────────────┴──────────────────────────────────────────────────────┘
```

The thin wrappers (SCV6 for `.scan`, 11-byte header for `.cubemap`) exist solely to carry block dimensions and a size field so the reader can seek to block B without parsing the JXRC IFD. The JXRC container itself carries precise angular resolution metadata in Leica-namespace IFD tags.

### Firmware version context

The data format evolved alongside firmware; the `ApiVersion` in each Setup XML records which version produced that scan.

| Firmware | Year | Relevant changes |
|---|---|---|
| 2.0–2.5 | 2019 | Scan file size reduced ×3 (likely JXRC introduced); image size reduced ×1.5–4; image compression option added |
| 3.0 | ~2020 | Linux API released; no stated format change |
| 4.0 | ~2021 | Scan file size reduced another ⅓ (JXRC tuning); image size reduced ⅓; Adaptive Image Resolution option |
| 5.0–5.11 | ~2022 | High Tilt Accuracy; no stated format change |
| 6.0 | ~2023 | Data Security: digital signatures on jobs; per-file authentication (CRC32 fields in XML) |

The data in this repository was captured with `ApiVersion="6.1.131"` (firmware 6.x).

---

### `.scan` — LiDAR range slice (format ID = 21)

One `.scan` file = one horizontal stripe of the full spherical scan. A complete scan station has 6 (coarse) or 41 (fine) slices that together span ~400° azimuth × 48° elevation at 0.096°/pixel.

```
Offset  Size   Type        Field
──────  ─────  ──────────  ──────────────────────────────────────────────────
0       4      char[4]     Magic 'SCV6'
4       4      uint32 LE   num_slices   — number of .scan files in this Setup
8       4      uint32 LE   rows         — pixel rows in this slice
12      4      uint32 LE   jxrc_size    — byte length of block A from offset 28
16      4      uint32 LE   cols         — pixel columns in this slice
20      4      uint32 LE   rows         — duplicate of above
24      4      uint32 LE   reserved     — constant value per Setup

─── Block A (range image) ────────────────────────────────────────────────────
28      jxrc_size  JXRC container (magic II 0x01BC, Leica-variant JXRC)
                   Decodes to float32 ndarray (rows × cols)
                   Values = range in METRES.  Negative ≈ −0.5 = no-return.

   JXRC IFD tags (Leica namespace 0xBC**):
     0xBC01   16 bytes   UUID of this Setup
     0xBC02   uint32     0 (reserved)
     0xBC80   uint32     cols (image width)
     0xBC81   uint32     rows (image height)
     0xBC82   float32    angular step X in milli-degrees/pixel  (96 = 0.096°)
     0xBC83   float32    angular step Y in milli-degrees/pixel  (96 = 0.096°)
     0xBCC0   uint32     data offset within JXRC container (134)
     0xBCC1   uint32     WMPHOTO blob size in bytes

─── Block B header (at offset 28 + jxrc_size) ───────────────────────────────
0       4      uint32 LE   cols (same as above)
4       4      uint32 LE   rows (same as above)
8       4      uint32 LE   0 (reserved)
12      4      uint32 LE   jpeg_size    — byte length of JPEG data following

─── Block B (intensity image) ───────────────────────────────────────────────
16      jpeg_size  Standard JPEG (mode L, greyscale)
                   Same (cols × rows) grid as block A.
                   = reflectance / intensity image.

─── Block C (after Block B, purpose TBD) ────────────────────────────────────
0       4      uint32 LE   40  (constant; may be record count)
0+4     4      uint32 LE   0
0+8     4      uint32 LE   cols
0+12    4      uint32 LE   0
0+16    ?      float32[]   unknown; likely per-column angular offset or waveform
```

**Observed values (400° scan, 0.096°/pixel):**
- cols = 4166, rows per slice = 42–500
- Range: 0–258 m; valid return density ~95%
- Azimuth span: 4166 × 0.096° = 399.9°; elevation per slice ≤ 48°

---

### `.cubemap` — LWPO preview image (format IDs 12, 15, 16, 17, 22)

One `.cubemap` file = one semantic layer of the panoramic preview. Five files are always written per scan station in a fixed order:

| File index | Format ID | Payload | Decoded content |
|---|---|---|---|
| 0 | 15 | JXRC float32 | Range in **millimetres** (1.6 mm – 95,880 mm observed) |
| 1 | 22 | JXRC float32 | All-NaN or secondary range (purpose TBD) |
| 2 | 16 | JXRC float32 | Reflectance 0.0–1.0 |
| 3 | 12 | unknown | JXRC parse fails; encoding TBD |
| 4 | 17 | OpenEXR     | Full-quality HDR panorama (~11 MB) |

All JXRC cubemaps decode to 512 × 512 float32.

```
Offset  Size   Type        Field
──────  ─────  ──────────  ──────────────────────────────────────────────────
0       4      uint32 LE   0x00000516 (constant)
4       2      bytes       0x0000 (padding)
6       4      char[4]     'PosY' (face label; all observed files use PosY)
10      1      uint8       format byte (16 for formats 15/16, 15 for 22/12, 20 for 17)

─── For formats 15, 16, 22 ──────────────────────────────────────────────────
11      N      JXRC container (magic II 0x01BC)
               Decodes to float32 (512 × 512)
               Same IFD tag layout as .scan block A above.

─── For format 17 ───────────────────────────────────────────────────────────
11      N      OpenEXR file (magic 0x762F3101)
               Multi-channel HDR; pass bytes[11:] directly to an EXR reader.

─── For format 12 ───────────────────────────────────────────────────────────
11      N      Unknown encoding (JXRC parse fails)
```

---

### `.img` — Raw HDR camera image (format IDs 13, 23)

One `.img` file = one exposure bracket from one camera at one rotation position.

Naming: `raw_<positionIndex>_<cameraId>_<exposureIndex>_<uuid>.img`
- positionIndex: 0–11 (12 angular positions = full 360° in 30° steps)
- cameraId: 0, 1, 2 (three cameras)
- exposureIndex: 0–4 (five HDR exposure brackets)

180 `.img` files per scan station = 12 × 3 × 5.

Each `.img` file is a zlib-compressed TIFF IFD wrapper around a JPEG-LS stream:

```
[outer zlib-compressed TIFF IFD]
    └── contains inner header (12 bytes + 8-byte size field)
            └── JPEG-LS 12-bit Bayer CFA stream
```

Decoded: single-channel 12-bit image; Bayer pattern demosaic required to get RGB.

**Format ID difference:**
- `format=13` — fast-capture bracket (shortest exposure, ~0.37 ms)
- `format=23` — normal brackets (longer exposures); structurally identical

---

### `.thumbnail` — Job/Setup preview (format ID 18)

```
Offset  Size   Type        Field
──────  ─────  ──────────  ─────────────────────
0       4      uint32 LE   width  (pixels)
4       4      uint32 LE   height (pixels)
8       4      uint32 LE   format (always 18)
12      W×H×3  uint8[]     raw RGB bytes (no compression, no row padding)
```

---

## ID Cross-Reference

```
project.rtc360  (empty marker)
    │
    └── <Job folder>/
            VGFibGVPZkNvbnRlbnQ=   <Job Id="JOB_UUID">
            │   <Setup Id="SCAN_A"/>
            │   <Setup Id="SCAN_B"/>
            │   <Link from="SCAN_A" to="SCAN_B" BundleId="TAG_UUID"/>
            │   <Tag> → <uuid>.tag (blob Id)
            │
            SetupPositions
            │   <SetupPosition SetupId="SCAN_A" Pose="4x4 matrix"/>
            │   <SetupPosition SetupId="SCAN_B" Pose="4x4 matrix"/>
            │
            <TAG_UUID>.tag
            │   entry key="SCAN_A_SCAN_B_Offset" = 4x4 relative matrix
            │
            <ScanName>-<Id>/    (SetupId = SCAN_A)
                VGFibGVPZkNvbnRlbnQ=   <Setup Id="SCAN_A">
                    <OwnerJob Id="JOB_UUID"/>
                    <ScanSlice> → N-<uuid>.scan
                    <ImagingSlice> → raw_pos_cam_exp_uuid.img
                    <LwpoSlice>  → N-<uuid>.cubemap
                    <Thumbnail>  → <uuid>.thumbnail
```
