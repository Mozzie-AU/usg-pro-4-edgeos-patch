# 03 — `usgpro4_fw`: build USG-Pro-4 firmware from any ER-e200 EdgeOS release

> Working note from 18 Dec 2026, before the first boot. Later results: notes 05 and 06 and the README.

Date: 18 Dec 2026. Tool: `scripts/usgpro4_fw.py` v0.1.0. Built and verified for EdgeOS v3.0.1
and v2.0.9-hotfix.7. **Nothing has been installed on the device.**

Added since this note: the `ubnt_platform.ko` patch (tool 0.2.0, note 05), and the LED service and web UI entry (0.3.0, note 06).

## Use

```
.venv/bin/python -I scripts/usgpro4_fw.py inspect <ER-e200.vX.tar>    # read-only report
.venv/bin/python -I scripts/usgpro4_fw.py build   <ER-e200.vX.tar>    # -> build/USGPRO4-e220.vX.usgpro4.tar
.venv/bin/python -I scripts/usgpro4_fw.py verify  <built.tar> <ER-e200.vX.tar>
```

`build` runs `verify` itself and deletes its work directory (`work/build-*`) on success
(`--keep-work` keeps it). Alongside each output it writes `.sha256` and `.json`; the JSON
records the source hash and every patched word. Needs `fakeroot` and squashfs-tools 4.6, plus
the venv (`capstone`, `pyelftools`, `PySquashfsImage`).

For a new EdgeOS release: download it into `downloads/<name>/`, run `inspect`, then `build`.
If the firmware has changed in a way the tool doesn't recognise, it **refuses** (exit 2)
instead of guessing. Examples: a different HAL code pattern, a `start-e.e200` without the
expected bootloader block, `*.e220` files that already exist, xattrs other than
`security.capability`, or extra tar members.

## What it changes

| Part | Change |
|---|---|
| `vmlinux.tmp` | none (byte-identical; `.md5` copied) |
| `compat` | `20003:<level>` → `20005:<level>` (level kept, e.g. 7; passes the USG's ≥5 and EdgeOS's ≥2) |
| `version.tmp` | `-usgpro4` suffix (`--no-version-suffix` to skip) |
| `squashfs.tmp` | rebuilt (xz, 128 KiB) from a fakeroot extraction, with the changes below |
| HAL binaries | found by code pattern (any binary containing the `UBNT ER-e220` board table). In the board-20005 branch: `bnez` on `ubnt_r1` → `nop`, combo ports 6/7 → 2/3, port count 8 → 4. 4 words per binary, and the old bytes are checked before writing. |
| + `etc/ubnt/ubnt-rcS/start-e.e220` | `start-e.e200` up to `# Update bootloader if available` (loads octeon-ethernet, offload, IPsec; **no U-Boot flash**) |
| + `usr/bin/ubnt-upgrade.e220` | `ubnt-upgrade.e200` plus overrides: `platform_get_boot_dev` returns nothing, `platform_upgrade_boot` exits 1. This makes `add system image` work on the patched system, while `add system boot-image` is refused. |
| + `opt/vyatta/etc/config.boot.default-e220` | e200 default with an `interfaces` block for the USG-Pro-4: eth0 LAN1 192.168.1.1/24, eth1 LAN2, eth2 WAN1 DHCP + WAN firewall, eth3 WAN2; host name `USG-Pro-4` |
| + `etc/ubnt/usgpro4-build.json` | build record (tool version, source, patch list) |

### Preserving the filesystem

The squashfs has root-owned files, setuid binaries, 42 device nodes (31 block, 11 char), FIFOs, hard links and
**21 files with `security.capability`** (`ip`, `tc`, `ethtool`, `ping`, `ubnt-util`,
`ubnt-ifctl`, the CLI helpers…). A plain unpack/repack as a normal user loses all of that,
and EdgeOS would boot with a broken CLI. The tool:

- extracts and rebuilds inside one `fakeroot` session (keeps owners, modes, devices);
- reads the capabilities straight from the image with `scripts/sqxattrs.py` (unsquashfs
  4.6.1 can't list them, and its `-pf` export aborts on them) and re-adds them with mksquashfs
  pseudo definitions (`path x security.capability=0x…`).

## What `verify` checks

- tar has exactly the six members; md5 files match; kernel byte-identical; compat `20005:<orig level>`
- same squashfs compression and block size
- `unsquashfs -lln`: no path removed; only the 4 expected paths added, all `0/0`; **no change in
  mode, owner, size, link target or device number on any of the ~35,000 existing entries**
- xattrs identical (21 entries, values compared)
- full content hash of both trees: **only the patched HAL binaries differ**, and in each the changed
  bytes all fall inside the recorded patch words (6 bytes per binary)
- `start-e.e220` loads `octeon-ethernet` and contains no bootloader/mtd code

Results 18 Dec 2026: **PASS** for both.

| Output | SHA256 |
|---|---|
| `build/USGPRO4-e220.v3.0.1.5862409.usgpro4.tar` | `f6325c7ed2032931aa5f00fe3f148e385d86de3d916650b219d0b191ca3ed903` |
| `build/USGPRO4-e220.v2.0.9-hotfix.7.5622762.usgpro4.tar` | `115880d3e14afc26252150869051bc6c51dc78fe0c073a17c30ffc8c5b8f088d` |

(Each rebuild produces a different hash: timestamps change. The `.json` record is what to compare.)

## Limits and open points

- Static analysis and offline checks only. Not yet booted: the bench test (Route B in note 01)
  is the next step. Each write to the device was done by hand, one step at a time.
- Untested by design: whether the EdgeOS kernel's `ubnt_platform.ko` creates the
  `eth0..3` sysfs nodes for board 20005, SFP detection, LEDs (expected not to work), fan and
  offload behaviour.
- The patch pattern is confirmed for v2.0.9-hotfix.7 and v3.0.1 (identical HAL binaries).
  Older 1.x releases (kernel 3.10, different HAL) have not been tried; expect a refusal.
- Install route options (note 01): the output's `compat` now passes the USG's own check. So
  `add system image build/….tar` on the USG would install it as the default image and keep 4.4.57
  as the backup image, and it carries the USG `config.boot` across. Side-by-side staging
  (Route B) is still recommended for the first boot.
