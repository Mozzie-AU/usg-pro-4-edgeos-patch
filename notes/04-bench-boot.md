# 04 — Bench boot: EdgeOS (usgpro4 build) side by side with USG firmware

> Working note: the plan as written before the first boot. It was carried out on 20 Dec 2026 and worked; later
> builds added the module patch (note 05) and the LED (note 06). Permanent install: see the README.

Prepared 18 Dec 2026. **Not run yet.** Route B from note 01: put the EdgeOS kernel and rootfs
on the eMMC under new names, boot them **once** by hand from the U-Boot console, then power-cycle
back to the USG firmware. U-Boot's saved settings, the USG files and NOR flash are never touched.

Image: `build/USGPRO4-e220.v3.0.1.5862409.usgpro4.tar`
(sha256 `f6325c7ed2032931aa5f00fe3f148e385d86de3d916650b219d0b191ca3ed903`, verify PASS).

| Staged file | md5 | Size |
|---|---|---|
| `vmlinux.tmp` → p1 `vmlinux.er` | `f8f3329a8718900679e21af58c4f1137` (unchanged vendor kernel) | 6,784,984 |
| `squashfs.tmp` → p2 `squashfs.er` | `a34664527cc7ff36b940802b945e60fd` | 72,073,216 |

Names were chosen so the USG's own `ubnt-upgrade` won't touch them: its cleanup deletes
`*tmp*` and `w.r*` in `/root.dev`, and these names match neither. `vmlinux.er` is a valid
8.3 name on the FAT partition.

Device state checked read-only, 18 Dec: p1 (`/dev/mmcblk0p1`, FAT) not mounted, ~135 MB free;
p2 mounted rw at `/root.dev`, 1.16 GB free; `/tmp` tmpfs ~1 GB; `ubnt` has passwordless sudo.

Each step that writes is marked **[WRITE: approve]**. Run them one at a time and check the
output before going on.

---

## Phase 0 — laptop only (done 18 Dec)

```bash
cd usg-pro-4
(cd build && sha256sum -c USGPRO4-e220.v3.0.1.5862409.usgpro4.tar.sha256)
mkdir -p work/stage && tar -xf build/USGPRO4-e220.v3.0.1.5862409.usgpro4.tar -C work/stage
(cd work/stage && md5sum vmlinux.tmp squashfs.tmp && cat vmlinux.tmp.md5 squashfs.tmp.md5)
```

## Phase 1 — copy to the USG's RAM disk  **[WRITE: approve]** (RAM only, gone at reboot)

```bash
scp work/stage/vmlinux.tmp work/stage/vmlinux.tmp.md5 \
    work/stage/squashfs.tmp work/stage/squashfs.tmp.md5 ubnt@192.168.1.1:/tmp/
ssh ubnt@192.168.1.1 'cd /tmp && md5sum vmlinux.tmp squashfs.tmp && cat vmlinux.tmp.md5 squashfs.tmp.md5'
```
Expect the two md5 pairs to match the table above.

## Phase 2 — stage on the eMMC  **[WRITE: approve each]**

2a. Kernel onto p1, the FAT kernel partition (the same mount the USG's own upgrader does):
```bash
ssh ubnt@192.168.1.1 'sudo mkdir -p /tmp/p1 && sudo mount -t vfat /dev/mmcblk0p1 /tmp/p1 && ls -la /tmp/p1'
```
Expect `vmlinux.64`, `vmlinux.64o` (+ `.md5`) and nothing called `vmlinux.er`. Then:
```bash
ssh ubnt@192.168.1.1 'sudo cp /tmp/vmlinux.tmp /tmp/p1/vmlinux.er && sudo cp /tmp/vmlinux.tmp.md5 /tmp/p1/vmlinux.er.md5 && sync && md5sum /tmp/p1/vmlinux.er /tmp/p1/vmlinux.64 && sudo umount /tmp/p1 && echo UNMOUNTED'
```
Expect `vmlinux.er` = `f8f3329a…`, `vmlinux.64` unchanged, `UNMOUNTED`.

2b. Rootfs and empty overlay dir onto p2:
```bash
ssh ubnt@192.168.1.1 'sudo cp /tmp/squashfs.tmp /root.dev/squashfs.er && sudo cp /tmp/squashfs.tmp.md5 /root.dev/squashfs.er.md5 && sudo mkdir /root.dev/w.er && sync && md5sum /root.dev/squashfs.er && ls -la /root.dev'
```
Expect `squashfs.er` = `a3466452…`, and `squashfs.img`, `version`, `w` unchanged.
`w.er/` starts empty. On first boot EdgeOS has no `/config/config.boot`, so it loads the new
`config.boot.default-e220`.

2c. Free the RAM copies:
```bash
ssh ubnt@192.168.1.1 'rm -f /tmp/vmlinux.tmp* /tmp/squashfs.tmp*'
```

## Console cable (to sort out before Phase 3)

- The USG-Pro-4 RJ45 console port is widely reported to use the Cisco-style pinout, the same as
  the EdgeRouter Pro. **Unconfirmed** for this unit: check before relying on it.
- Cisco RJ45 console (from the device's point of view): pin 3 = TxD (device transmits), pin 6 =
  RxD (device receives), pins 4 and 5 = GND. Pins 1/2/7/8 (RTS/DTR/DSR/CTS) aren't needed:
  turn flow control off (`picocom` default is none).
- To a DB9 on the PC side: RJ45 pin 3 → DB9 pin 2 (RxD), RJ45 pin 6 → DB9 pin 3 (TxD),
  RJ45 pin 4 or 5 → DB9 pin 5 (GND). A standard blue Cisco console cable (RJ45 to DB9F) does this.
- **Voltage levels:** the port is RS-232 (±several volts), not 3.3 V TTL. Use an RS-232 USB adapter
  (DB9, e.g. FTDI/Prolific "USB to RS232"). **Don't connect a bare 3.3 V TTL USB-serial board**
  straight to it: it can damage the adapter, and it won't read correctly anyway. If you only have TTL
  adapters, put a MAX3232-type level shifter between them.
- Quick check without risk: with the USG powered and idle, a multimeter between RJ45 pin 3 and
  pin 4/5 should read about −5 to −12 V (an idle RS-232 line). That confirms both the pinout and
  the RS-232 levels.
- Settings: 115200 8N1, no flow control. Press Enter at the USG login to see a prompt before
  trying the U-Boot step.

## Phase 3 — one-off boot from the U-Boot console  (at the bench)

1. Console cable on the RJ45 console port and a USB serial adapter. Log everything:
   `picocom -b 115200 /dev/ttyUSB0 --logfile work/bench/boot1-$(date +%F-%H%M).log`
   (`mkdir -p work/bench` first).
2. Laptop on **eth0 (LAN1)**. EdgeOS's default is 192.168.1.1/24 there, the same as now.
3. Power-cycle the USG and press a key at `Hit any key to stop autoboot`.
4. Type the two commands **separately**: `;` would run the boot even if the load failed.
   ```
   fatload mmc 0 $(loadaddr) vmlinux.er
   ```
   Expect `6784984 bytes read`. If it says file not found, stop and power-cycle.
   ```
   bootoctlinux $(loadaddr) numcores=2 endbootargs mem=0 root=/dev/mmcblk0p2 rootdelay=10 rw rootsqimg=squashfs.er rootsqwdir=w.er mtdparts=phys_mapped_flash:640k(boot0),640k(boot1),64k(eeprom)
   ```
   This is the stock `bootcmd` with only the three file names changed.
5. **Never** type `setenv`, `saveenv`, `run update*`, `sf`/`flash`/`erase`/`protect`/`cp.b`,
   or anything else that changes U-Boot's saved settings or the flash.

Expected: Linux 4.9.79-UBNT boot log, then the EdgeOS login on the console (`ubnt` / `ubnt`). If
it hangs, panics or loops: power-cycle, and the USG firmware boots as normal.

## Phase 4 — checks under EdgeOS (read-only; console or `ssh ubnt@192.168.1.1`)

The SSH host key differs from the USG's. Use
`ssh -o UserKnownHostsFile=work/bench/known_hosts_edgeos ubnt@192.168.1.1` so the USG
entry is kept. The USG key isn't installed under EdgeOS, so use password `ubnt`.

```bash
cat /etc/version; cat /etc/ubnt/usgpro4-build.json | head -5
cat /proc/octeon_info | grep -E 'board_type|ubnt_r'
/usr/sbin/ubnt-hal-e getBoardIdE; /usr/sbin/ubnt-hal-e getPortCountE    # expect e220, 4
/usr/sbin/ubnt-hal getBoardId; /usr/sbin/ubnt-hal getBoardShortName      # expect e220, ER-e220
/usr/sbin/ubnt-hal compatLevelSupported 20005:7; echo rc=$?              # expect rc=0
lsmod | grep -E 'octeon|ubnt|offload|ipsec'
ip -o link | cut -d' ' -f2,17-                                          # expect eth0..eth3
ls /sys/module/ubnt_platform/ ; for p in 0 1 2 3; do echo eth$p $(cat /sys/module/ubnt_platform/eth$p/carrier /sys/module/ubnt_platform/eth$p/speed 2>&1); done
cat /sys/module/ubnt_platform/eth2/sfp_present /sys/module/ubnt_platform/eth3/sfp_present
cat /sys/module/ubnt_platform/global/temp /sys/module/ubnt_platform/global/fan_ctrl
dmesg | grep -iE 'error|fail|warn|phy|sfp|eth[0-3]' | head -60
/opt/vyatta/bin/vyatta-op-cmd-wrapper show interfaces
/opt/vyatta/bin/vyatta-op-cmd-wrapper show ubnt offload
/opt/vyatta/bin/vyatta-op-cmd-wrapper show system image                 # lists squashfs.img etc.: do NOT change images here
for m in 0 1 2; do sha256sum /dev/mtdblock$m; done                     # must equal backup-nor/SHA256SUMS
```

Then, by hand:
- **Ports:** plug each port in turn and note link up/down and speed. eth2 should pick up a
  DHCP address if it's on the home LAN.
- **Throughput and offload:** whatever is convenient (e.g. `iperf3` through the box).
- **SFP:** if a module is available, put it in WAN1/WAN2 and check `sfp_present`/`sfp_data`
  and the web UI.
- **Front panel:** LED state, fan noise, and the reset button (don't hold it long enough to factory-reset).

**Do not** run `add system image`, `delete system image`, `set system image default-boot` or
`add system boot-image` under EdgeOS during this test. Don't commit config changes you need to keep:
`w.er` is thrown away afterwards.

## Phase 5 — back to USG and clean up

1. Power-cycle with no console input. U-Boot runs its normal `bootcmd`, which boots USG 4.4.57.
   Check: `ssh ubnt@192.168.1.1 'cat /etc/version; for m in 0 1 2; do sha256sum /dev/mtdblock$m; done'`
   and compare with `backup-nor/SHA256SUMS`.
2. Keep the staged files for more test boots, or remove them  **[WRITE: approve]**:
   ```bash
   ssh ubnt@192.168.1.1 'sudo mkdir -p /tmp/p1 && sudo mount -t vfat /dev/mmcblk0p1 /tmp/p1 && sudo rm -f /tmp/p1/vmlinux.er /tmp/p1/vmlinux.er.md5 && ls -la /tmp/p1 && sudo umount /tmp/p1'
   ssh ubnt@192.168.1.1 'sudo rm -f /root.dev/squashfs.er /root.dev/squashfs.er.md5 && sudo rm -rf /root.dev/w.er && sync && ls -la /root.dev'
   ```
3. Save the console log and the Phase 4 output in `work/bench/`. Summarise the results in `notes/log.md`.

## What could go wrong

| Risk | Likelihood | Effect / recovery |
|---|---|---|
| Kernel doesn't boot (FDT/bootmem mismatch) | low–medium | Hangs at boot. Power-cycle → USG. |
| Boots but no or partial Ethernet | medium | Console still works. Gather logs, power-cycle. |
| EdgeOS writes NOR | very low | The build has no path to U-Boot flashing (`start-e.e220` lacks it, `ubnt-upgrade.e220` refuses, ID is `e220` so the e200 scripts never run). Checked by the mtd hashes in Phases 4/5. If it ever happened: EJTAG recovery, with `backup-nor/` as the source. |
| EdgeOS changes USG files on p2 | very low | Only the upgrade tools touch `squashfs.img`/`w`, and they're not run. Worst case: full restore from `usgpro4-emmc.img.gz`. |
| A typo in U-Boot | low | Commands typed without `saveenv` are forgotten at power-off. |
