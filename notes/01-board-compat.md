# 01 — Can ERPro-8 EdgeOS run on the USG-Pro-4 (e220/e221)?

Date: 18 Dec 2026. Analysis only: nothing has been written to the device.

## Short answer

- **The stock install route is blocked.** `add system image ER-e200.v3.0.1…tar` on the USG
  will stop with *"Upgrade image does not support the device. Upgrade failed."* This was
  confirmed on the device (see §2).
- **The hardware is very close to an ERPro-8.** U-Boot, the eMMC layout, the device tree
  template (`ubnt,e200`), the PHYs and the platform kernel module all come from the e200 family.
  The EdgeOS 3.0.1 kernel and `ubnt_platform.ko` both reference board type 20005 (the
  USG-Pro-4's). Nothing at boot checks the image's identity.
- **Unmodified EdgeOS would boot with no Ethernet.** EdgeOS loads `octeon-ethernet`, the
  hardware offload and IPsec modules from a per-board script, `/etc/ubnt/ubnt-rcS/start-e.<boardid>`,
  and only ships e200/e201/e202 versions. A one-file addition in the config overlay should fix
  this. That is a reasoned expectation, not yet tested.
- **Recommended first test (Route B, §6):** copy the EdgeOS files onto the eMMC next to the USG
  firmware under different names and boot them once from the U-Boot serial console. Nothing
  that U-Boot boots by default changes, and a power cycle returns to the USG firmware.

## 1. What was looked at

| Item | Source | Notes |
|---|---|---|
| ERPro-8 v3.0.1 | `https://dl.ui.com/firmwares/edgemax/3.0.1/ER-e200.v3.0.1.5862409.tar` | 78,868,480 B, SHA256 `de973ad7…6b784cac` |
| ERPro-8 v2.0.9-hotfix.7 | `https://dl.ubnt.com/firmwares/edgemax/v2.0.9-hotfix.7/ER-e200.v2.0.9-hotfix.7.5622762.tar` | 78,848,000 B, SHA256 `bbcf6c70…cdd86a` |
| USG firmware 4.4.57 | backup image, partitions 1+2 copied to `work/` | squashfs md5 matches its `.md5` |
| Live device | read-only SSH queries (key auth worked) | `/proc/octeon_info`, HAL getters, live DT |
| NOR flash | `backup-nor/mtd{0,1,2}.bin` (new, see §7) | SHA256 matches on-device hashes |

**Checksums:** ui.com publishes no SHA256/MD5 for either of these builds (the API's
`description`/`size` fields are empty), so rule 4 could not be met against a vendor value. Our
own hashes are in `downloads/SHA256SUMS.local`. The md5 files inside both tarballs match their
contents.

Tarball contents (both versions have the same layout):

```
vmlinux.tmp      Linux 4.9.79-UBNT kernel (MIPS64 ELF)  + vmlinux.tmp.md5
squashfs.tmp     root filesystem, squashfs 4.0 xz      + squashfs.tmp.md5
version.tmp      "Version: v3.0.1.5862409.250924.1408"
compat           "20003:7"
```

There are no install scripts in the tarball. The installer is the **running** system's own
`/usr/bin/ubnt-upgrade`.

## 2. Hardware-identity checks found

| # | Where | What it checks | USG-Pro-4 result |
|---|---|---|---|
| 1 | `ubnt-upgrade` (USG and EdgeOS, same logic) → `ubnt-hal compatLevelSupported "$(tar compat)"` | `compat` = `<octeon board_type>:<min level>` | **FAIL.** Tested on the device: `20003:7` → rc 1, `20003:5` → rc 1, `20002:5` → rc 1, `20005:4` → rc 1, `20005:5/6/7` → rc 0. The device's own `/etc/ubnt-compat` is `20005:5`. |
| 2 | `ubnt-upgrade` sources `/usr/bin/ubnt-upgrade.$(ubnt-hal-e getBoardIdE)` | Board ID must have a platform script | USG ID is `e221` and the USG has `.e220`/`.e221`. **EdgeOS 3.0.1 has only `.e200/.e201/.e202`**, so once EdgeOS is running, its own `add system image` would fail with *"Platform script … is missing"*. |
| 3 | EdgeOS `ubnt-rcS.sh` runs `start-e.<boardid>` | Loads `octeon-ethernet`, `cavium-ip-offload`, `cvm-ipsec-kame`, `ifup -a`, **and auto-flashes U-Boot** | No `start-e.e220/e221` in EdgeOS → **no Ethernet interfaces** (only `ubnt_platform` loads, via `modules-load.d`). |
| 4 | EdgeOS `ubnt-hal-e` model table (reads `board_type` from `/proc/octeon_info`) | Maps board type → ID/model | Has `e220` → "ER-e220 / UBNT ER-e220" (a generic leftover) but **no `e221`/UGW4**. Expected `getBoardIdE` on EdgeOS: `e220` (not yet verified). |
| 5 | Kernel `ubnt_platform.ko` | Per-board port, SFP, fan and LED setup | The USG 3.10 and EdgeOS 4.9 modules have the same structure. EdgeOS's adds a locate LED and a second SFP EEPROM reader. Both contain board-type constants 20003 and 20005 (a byte-pattern scan, not a disassembly). |
| 6 | U-Boot (`bootcmd`) | Nothing: `fatload mmc 0 vmlinux.64; bootoctlinux … root=/dev/mmcblk0p2 rootsqimg=squashfs.img rootsqwdir=w` | No signature or board check on the kernel or rootfs. |
| 7 | Kernel built-in DTBs | Used only if the bootloader passes no FDT | Not used here. U-Boot passes its own FDT (`fdt_addr 0x80000`). |

None of these checks look for the strings `UniFi-Gateway`, `systemid`/`ee32` or `/proc/ubnthal`.
`/proc/ubnthal` comes from the USG-only `unifihal.ko`, which EdgeOS doesn't have.

v2.0.9-hotfix.7 and v3.0.1 are the same in every respect relevant here: identical `compat`,
upgrade scripts, `ubnt-hal-e`, `start-e.e200`, `ubnt_platform.ko` and kernel version
(4.9.79-UBNT). Only `ubnt-hal` differs. v2.0.9 offers no advantage for this board.

## 3. What the device actually is

From `/proc/octeon_info`, the HAL and the live device tree (read-only queries, 18 Dec 2026):

- `board_type 20005` (= `UBNT_E220` in `/proc/cpuinfo`), `ubnt_r1 1`, `ubnt_r2 18`
  (board revision 18), `mac_addr_count 4`, Octeon II `0xd9301`, 2 GB, 2 cores
- **USG HAL board ID is `e221`, short name `UGW4` ("UniFi-Gateway-4").** In USG firmware
  `e220` = `UGW8` ("UniFi-Gateway-8"), an 8-port variant of the same board.
  *`CLAUDE.md` calls this board "e220". That's the Octeon board type; the product ID is e221.*
- NOR flash: `mtd0 boot0` 640 KiB (U-Boot 2012.04.01, build 5102844, Jul 2018),
  `mtd1 boot1` 640 KiB (U-Boot **`e221_002_01aa9`**, Aug 2018), `mtd2 eeprom` 64 KiB
- eMMC: p1 FAT32 142 MiB (`vmlinux.64`, `vmlinux.64o`; 135 MB free), p2 ext3 1.67 GiB
  (`squashfs.img` 4.4.57, `squashfs.o` 4.4.55, `w/`, `w.o/`; ~1.3 GB free), p3 ext3 1.8 GiB
  (UniFi data, `/root.dev/ugw`). **p1/p2 are the EdgeOS ERPro-8 layout.**

### Port mapping (U-Boot device tree, trimmed by U-Boot at boot)

U-Boot carries one `ubnt,e200` device tree template with `cavium,qlm-trim` tags and removes
the parts that aren't fitted before handing it to the kernel. The live tree on this unit:

| Linux | Octeon port | PHY (MDIO bus / addr) | Front panel (USG-Pro-4) | Notes |
|---|---|---|---|---|
| eth0 | interface 0 port 0 | mdio0 / 4 (Broadcom) | LAN1 (RJ45) | configured 192.168.1.1 |
| eth1 | interface 0 port 1 | mdio0 / 5 | LAN2 (RJ45) | |
| eth2 | interface 0 port 2 | mdio1 / 0 (combo) | WAN1 RJ45 / SFP1 | `sfp_present`, `sfp_data` attrs; currently 1G copper |
| eth3 | interface 0 port 3 | mdio1 / 1 (combo) | WAN2 RJ45 / SFP2 | as above |
| — | interface 1 ports 0–3 | mdio0 / 0–3 | (UGW8 only) | trimmed: interface node empty |

Copper-only alternatives for ports 2/3 (mdio0 / 6, 7, tag `0,nosfp`) are also trimmed.
Front-panel labels are taken from the USG config (eth0 LAN, eth2 WAN) and should be checked
on the bench.

This is the same pattern as the ERPro-8: 8 RJ45, of which eth6/eth7 are RJ45/SFP combo ports.
**Port and PHY description comes from U-Boot, not from the EdgeOS image**, so the EdgeOS
kernel will be given a correct 4-port tree.

Sensors and fan under USG (`/sys/module/ubnt_platform/global`): `fan_ctrl=2`, `temp=41 59 40 61`.

## 4. Does e220/e221 pass?

| Check | Pass? |
|---|---|
| `add system image` compat check (USG side) | **No.** Confirmed on the device. |
| U-Boot will load and boot an EdgeOS kernel and rootfs | Yes (no check). Same file names and layout. |
| EdgeOS kernel accepts board 20005 + U-Boot FDT | Probably. Same SDK lineage, and 20005 is referenced in the kernel and platform module. **Unverified.** |
| EdgeOS boot scripts bring up Ethernet | **No**, not without adding `start-e.e220` (and `.e221`). |
| Future upgrades from inside EdgeOS | **No**, not without adding `ubnt-upgrade.e220`. Its compat result on 20005 is also unknown. Manual file copy works regardless. |

## 5. What would likely break or differ

| Area | Expectation | Confidence |
|---|---|---|
| eth0–eth3 copper | Work once `start-e.e220` loads `octeon-ethernet` | Medium–high |
| SFP on eth2/eth3 | Module has `sfp_present`/`sfp_data` and same driver lineage, so likely works. Combo copper/fibre switching untested | Medium |
| Hardware offload (`cavium-ip-offload`) | Same module family on both, loaded by the same script | Medium–high |
| Fan / temperature | `fan_ctrl`/`temp` in both platform modules | Medium |
| Front LEDs | USG drives them through USG-only `unifigpio.ko` (`/proc/gpio/led_pattern`). EdgeOS lacks it, so LEDs probably stay in their U-Boot state | Low (expect broken) |
| Reset button | Unknown. EdgeOS uses `freset` in `ubnt_platform`, which exists on USG too | Low |
| Web UI / `show version` model name | Will show "UBNT ER-e220" or similar, may assume 8 ports | n/a (cosmetic) |
| `add system image` from EdgeOS | Fails (no platform script). Need manual file copy or overlay fix | High |
| **U-Boot** | EdgeOS's `start-e.e200` **auto-flashes ERPro-8 U-Boot `e200_002_80eda` to `/dev/mtd1`**. That only happens if the board ID resolves to `e200`, which it shouldn't (expected `e220`, and there is no `boot_e220_*` image). This is still the biggest brick risk: **never** "fix" things by making the board report e200, and neutralise the flash block in any copied `start-e` script | High importance |
| UniFi data partition p3 | Ignored by EdgeOS. Left intact | High |
| USG `config.boot` | UniFi-generated config, mostly Vyatta syntax, but may contain nodes EdgeOS rejects. Start from a clean EdgeOS config instead | Medium |

## 6. Install routes

### Route A — `add system image` on the USG (stock tool)

- **As is:** blocked at the compat check. Nothing is written beyond the temporary tarball
  extract in `/root.dev`.
- **With a re-packed tarball** (`compat` changed to `20005:5`; the md5s still match because
  only `compat` changes): passes. It installs EdgeOS as the **default** image, keeps USG 4.4.57
  as the `.o` backup image (deletes 4.4.55), and copies the **USG config** into EdgeOS.
- **Risk:** medium. First boot has no Ethernet (finding 3), so you'd be on the serial console,
  and EdgeOS can't switch back (no `ubnt-upgrade.e220`).
- **Rollback:** at the U-Boot console, boot the `.o` image by hand:
  `fatload mmc 0 $(loadaddr) vmlinux.64o; bootoctlinux $(loadaddr) numcores=2 endbootargs mem=0 root=/dev/mmcblk0p2 rootdelay=10 rw rootsqimg=squashfs.o rootsqwdir=w.o mtdparts=phys_mapped_flash:640k(boot0),640k(boot1),64k(eeprom)`
  then, in the USG firmware, `ubnt-upgrade --switch` (or the op-mode equivalent) to make it the default
  again.
- **Not recommended** as the first step.

### Route B — side-by-side staging + one-off U-Boot console boot (recommended first test)

1. From the running USG (needs care, because it writes to eMMC p1/p2 free space):
   copy `vmlinux.tmp` → p1 `vmlinux.er` (+ `.md5`), `squashfs.tmp` → p2 `squashfs.er`
   (+ `.md5`), and create `w.er/` on p2 pre-seeded with:
   - `etc/ubnt/ubnt-rcS/start-e.e220` and `start-e.e221`: EdgeOS's `start-e.e200` **with
     the bootloader-update block removed** (this matches what USG's own `start-e.e221` is);
   - an overlay override of `etc/ubnt/ubnt-rcS/start-e.e200` with the same content, so the
     U-Boot flash can't run even if the board ID comes back as e200;
   - a minimal EdgeOS `config/config.boot` (eth0 192.168.1.1/24, SSH on, nothing else).
2. Serial console at 115200 8N1, interrupt U-Boot, then:
   `fatload mmc 0 $(loadaddr) vmlinux.er; bootoctlinux $(loadaddr) numcores=2 endbootargs mem=0 root=/dev/mmcblk0p2 rootdelay=10 rw rootsqimg=squashfs.er rootsqwdir=w.er mtdparts=phys_mapped_flash:640k(boot0),640k(boot1),64k(eeprom)`
   (the EdgeOS 3.0.1 kernel supports `rootsqimg=`/`rootsqwdir=`; strings confirm)
3. Check: `ubnt-hal-e getBoardIdE`, `ip link`, link on each port, SFP, `show ubnt offload`,
   fan/temperature, LEDs, reset button.

- **Risk:** low. U-Boot's default `bootcmd` and the USG files are untouched, and NOR is never written
  (as long as the overlay override in step 1 is in place before the first boot).
- **Rollback:** power cycle (the USG boots normally), then delete `vmlinux.er*`, `squashfs.er*`, `w.er/`.
- **Variant:** load the kernel with `tftpboot` instead of copying `vmlinux.er` to p1. This
  saves one write, but the rootfs still has to go on p2.

### Route C — make it permanent (only after Route B passes)

Rename the staged files to `vmlinux.64`/`squashfs.img`/`w` (keeping the USG ones as
`.64o`/`.o`). Add `ubnt-upgrade.e220` (a copy of `.e200`) to the overlay so later upgrades work.
Even then, EdgeOS's `ubnt-hal compatLevelSupported 20003:7` on board 20005 may still
refuse; test it before relying on it. Rollback is the same as Route A.

### Not needed

- Re-imaging the eMMC from USB/U-Boot (`mmc write`): the layout already matches, and the
  3.7 GB image is larger than RAM, so a full restore from U-Boot would have to be done in chunks.
- Any U-Boot replacement: the USG's U-Boot already boots EdgeOS-style images. **Do not flash
  NOR.** Recovering bad NOR would need EJTAG.

## 7. Rollback assets and gaps

- `usgpro4-emmc.img.gz`: verified 18 Dec (SHA256 OK, 3,909,091,328 bytes).
- **New:** `backup-nor/mtd0.bin`, `mtd1.bin`, `mtd2.bin` + `SHA256SUMS`, read from
  `/dev/mtdblock{0,1,2}` as `ubnt` (disk group, no sudo), hashes match the device. These
  hold U-Boot and the board EEPROM, which **the eMMC backup didn't include**.
- Not backed up: eMMC hardware boot areas `mmcblk0boot0/1` (2 MiB each) and RPMB. They're
  probably unused on this board, since U-Boot is on NOR. They can be copied read-only the same way if wanted.
- `usgpro4-info.txt` contains only the partition list, not the `/proc/ubnthal`,
  `/etc/version` and `config.boot` that `CLAUDE.md` describes. The equivalent facts are
  recorded in this note.

## 8. Open questions for the bench

1. What does EdgeOS's `ubnt-hal-e getBoardIdE` return on board 20005 (`e220` expected)?
2. Does the EdgeOS 4.9 kernel bring up all four ports from the U-Boot FDT?
3. SFP detection and combo-port behaviour on eth2/eth3.
4. Does offload engage (`show ubnt offload`)?
5. LEDs, fan control, reset button.

## Working files

- Scripts: `scripts/dtb_dump.py` (FDT finder/dumper), `scripts/mips_imm_scan.py`
  (constant scan; heuristic only, no disassembler on this machine)
- `work/`: `usg-p1.img`, `usg-p1/vmlinux.64`, `usg-p2/` (USG squashfs + version files +
  `w/config`, `w/etc`), `usg-rootfs/`, `dtb-*/`, `usg-live/` (live device tree)
- `downloads/erpro8-v3.0.1/{extract,rootfs}`, `downloads/erpro8-v2.0.9-hotfix.7/{extract,rootfs-partial}`
