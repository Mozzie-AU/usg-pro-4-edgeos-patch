# EdgeOS on the UniFi Security Gateway Pro 4 (USG-PRO-4)

Tools and notes for running **EdgeOS 3.0.1** (the EdgeRouter Pro 8 firmware) on a **USG-PRO-4**, with hardware offload, no UniFi controller, and the stock bootloader. The USG line is end of life; this gives the hardware current EdgeOS firmware and the EdgeOS CLI and web UI.

**Status (Dec 2026):** installed and running on one unit (board revision 18, `ubnt_r1 = 1`). Treat it as an experiment: read the warnings below before you try it.

Not affiliated with or endorsed by Ubiquiti. This repository contains **no Ubiquiti firmware or files**. You download the EdgeOS release yourself, and the tool patches your copy.

## What works (tested on the one unit)
- Boots with the stock U-Boot and its stock `bootcmd`. U-Boot and its settings are never changed.
- All four ports as eth0 to eth3 (LAN1, LAN2, WAN1, WAN2), gigabit link, EdgeOS CLI, web UI (shows "UniFi Security Gateway Pro", 4 ports).
- Hardware offload. LAN to WAN through firewall and NAT, iperf3: **940 Mb/s up, 896 Mb/s down at about 25% CPU**. With offload off, 730 to 850 Mb/s at 100% CPU. VLAN and PPPoE also reach line rate with their offload enabled.
- Front panel LED: white flashing while booting, blue once the config has loaded, the same patterns as the USG firmware (`notes/06-front-panel-led.md`).
- Temperatures and fan readings under `/sys/module/ubnt_platform/`.
- SFP modules in both WAN combo ports (tested with two 1000BASE-T copper SFPs: Finisar FCLF8522 and Cisco GLC-T). Detected with their vendor, part and serial data under `/sys/module/ubnt_platform/eth2|eth3/`, 1 Gb/s link, DHCP, and line rate with offload: 936 to 941 Mb/s up, 896 Mb/s down at about 25% CPU.
- DHCP server, DNS forwarding, NTP, firewall, NAT, port forwarding: the normal EdgeOS features.
- Upgrade and rollback with EdgeOS's own image tools (two images on the eMMC).

Not tested yet: fibre SFP modules (only copper ones so far), other board revisions, the 8-port UGW8 variant, EdgeOS releases other than 3.0.1 and 2.0.9-hotfix.7.

## Warnings
- **Never write the NOR flash** (`/dev/mtd*`). It holds U-Boot and the board's EEPROM data. If it is damaged, recovery needs EJTAG. Stock EdgeOS for the ERPro-8 flashes its own U-Boot on boot if it thinks it is on an e200 board; this build removes that, and `add system boot-image` is refused. Don't add it back.
- **Back up first**, from the USG firmware, before anything else:
  - a full raw image of the eMMC: `ssh ubnt@<usg> 'sudo dd if=/dev/mmcblk0 bs=1M' | gzip > usgpro4-emmc.img.gz` (about 540 MB compressed);
  - the NOR flash: `ssh ubnt@<usg> 'cat /dev/mtdblock0' > backup-nor/mtd0.bin` (also mtdblock1 and 2), with SHA256s. Both are only read, never written. Check the NOR hashes again after each boot of a new image.
- You need the **serial console** (RJ45, Cisco pinout, RS-232 levels, 115200 8N1) for the first boot. See `notes/04-bench-boot.md`. Don't connect a 3.3 V TTL adapter directly.
- The patches are checked against the exact bytes they expect, and the tool refuses anything it doesn't recognise. Still, this has been run on one unit only. You do this at your own risk.

## Why it's needed (short version)
Full detail in `notes/01-board-compat.md` and `notes/02-hal-disassembly.md`.
- The USG-PRO-4 and the ERPro-8 are close relatives (Octeon II, same eMMC layout, same U-Boot boot command), but EdgeOS refuses the image (compat check), has no start-up script for this board (so no Ethernet), and its HAL gives this board no name, because it only recognises the unreleased 8-port variant.
- `scripts/usgpro4_fw.py` converts any ER-e200 EdgeOS release tarball into one for this board:
  - sets the compat string for board 20005;
  - patches the HAL binaries (4 words each) so the board is named `e220` with 4 ports and SFP combo ports eth2/eth3;
  - patches `ubnt_platform.ko` so the ports are eth0 to eth3 and the sysfs, temperature and SFP code works (`notes/05-ubnt-platform-module.md`);
  - adds `start-e.e220` (start-up without the U-Boot flashing), `ubnt-upgrade.e220` (image upgrades, no bootloader upgrades), a default config for this port layout, the LED service, and the web UI device entry;
  - rebuilds the squashfs under fakeroot, keeping every owner, mode, device node and file capability;
  - leaves the kernel byte-identical.
- `verify` then compares the result with the original, file by file, and checks that only the intended bytes changed.

## Build
Linux host with Python 3, `fakeroot` and squashfs-tools 4.6.

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
mkdir -p downloads/edgeos-3.0.1        # put the ER-e200 v3.0.1 tarball from ui.com here
.venv/bin/python -I scripts/usgpro4_fw.py inspect downloads/edgeos-3.0.1/ER-e200.v3.0.1.*.tar
.venv/bin/python -I scripts/usgpro4_fw.py build   downloads/edgeos-3.0.1/ER-e200.v3.0.1.*.tar
```
The output goes to `build/` with a `.sha256` and a `.json` record of every change; `build` runs `verify` itself. Details: `notes/03-patch-tool.md`. Use the **e200** tarball (ER-8 / ERPro-8 / EP-R8), not the e300 or e50 ones.

## Install (the route that was tested)
1. **First boot from the side** (`notes/04-bench-boot.md`). From the USG firmware, copy the kernel to the FAT partition as `vmlinux.er` and the squashfs to p2 as `squashfs.er`, and make an empty `w.er` directory. Then, at the U-Boot prompt, boot them once with the stock boot command and only the three file names changed. Nothing permanent changes: a power cycle goes back to the USG firmware.
2. **Check and configure** under EdgeOS (`scripts/edgeos_checks.sh` gives a read-only report). Log in as `ubnt` / `ubnt` and change the password. Set up and `save` the config you want to keep.
3. **Install permanently** from inside that EdgeOS boot: copy the built tarball to `/tmp` and run `sudo /usr/bin/ubnt-upgrade --upgrade-noprompt /tmp/<built>.tar`. This makes EdgeOS the default image, keeps the USG firmware as the second image, and deletes the USG's older backup image. **Catch:** during a side boot, the installer's "current" overlay is the USG firmware's `w`, so it copies the USG's `config/` and SSH and web keys into the new image. Before rebooting, replace these in `/root.dev/w` with the ones from `/root.dev/w.er` (`config/`, `etc/ssh`, `etc/lighttpd`, `etc/hostname`, `etc/hosts`, `etc/mailname`), and give `config/config.boot` owner `root:vyattacfg`, mode 660.
4. Power cycle without touching the console. It boots EdgeOS by itself. Check the NOR hashes again.
5. Remove the side-boot files (`vmlinux.er*` on p1, `squashfs.er*` and `w.er` on p2) once you're happy.

Untested alternative: the built tarball's compat string also passes the USG firmware's own check, so `add system image` from the USG firmware may install it directly. It would carry the USG's config across, and hasn't been tried.

## Roll back
- To the USG firmware, from EdgeOS: `set system image default-boot` (it's the second image), then reboot.
- One-off from U-Boot: boot `vmlinux.64o` with `rootsqimg=squashfs.o rootsqwdir=w.o`.
- Last resort: the full eMMC image. Writing it back over the eMMC you have booted from isn't safe, so work out how you would do it (for example from a RAM-only boot) before you need it. This was never needed here.

## Files
- `scripts/usgpro4_fw.py`: the firmware builder (`inspect`, `build`, `verify`).
- `scripts/usgpro4_led.pl`: front panel LED tool and service (installed by the builder as `/usr/sbin/usgpro4-led`).
- `scripts/sqxattrs.py`: lists xattrs inside a squashfs image (used by the builder).
- `scripts/mipsdis.py`, `scripts/kodis.py`: MIPS disassemblers (user-space binaries and kernel modules).
- `scripts/dtb_dump.py`, `scripts/mips_imm_scan.py`: device tree and constant search helpers.
- `scripts/edgeos_checks.sh`: read-only checks under EdgeOS. `scripts/bench_iperf.sh`, `scripts/bindnc.py`: throughput test through the USG with its CPU load sampled over SSH.
- `notes/01` to `06`: the investigation, in order. They are dated working notes: early ones say things like "not run yet" that later notes overtake. They refer to a working layout of `downloads/`, `work/`, `build/`, `backup-nor/` and the eMMC image, none of which is in this repository.

## Licence
GPL-3.0-or-later: you may redistribute and modify this under the GNU General Public License, version 3 or (at your option) any later version. See `LICENSE`. This covers the tools and notes in this repository only, not any Ubiquiti firmware they are used on.
