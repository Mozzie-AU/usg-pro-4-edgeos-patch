# 02 — Disassembly of `getBoardIdE` and `compatLevelSupported` (EdgeOS 3.0.1)

Date: 18 Dec 2026. Static analysis only (`scripts/mipsdis.py`, capstone). Nothing was run or
written on the device. Working dumps are in `work/*.txt`.

## Summary

1. **On this USG-Pro-4, EdgeOS's `getBoardIdE` would print an empty string, not `e220`.**
   EdgeOS knows board_type 20005 only when `ubnt_r1 == 0` (the unreleased 8-port UGW8). This
   unit reports `ubnt_r1: 1` (UGW4). The USG firmware handles both (`0` → e220/UGW8,
   `1` → e221/UGW4). EdgeOS dropped the r1 = 1 branch.
2. Effects of the empty ID under EdgeOS:
   - `ubnt-rcS.sh` looks for `start-e.` (empty suffix), finds none, so **no Ethernet** (as
     already expected).
   - `ubnt-upgrade` stops at *"Can not get board ID."*
   - The U-Boot auto-flash in `start-e.e200` can't trigger (good).
   - The HAL still sets 8 ports and kernel partition `/dev/mmcblk0p1`, but no model name and
     **no combo-port set**.
3. **`compatLevelSupported` is a simple board and level match** (logic in the `ubnt-util` daemon).
   Under EdgeOS on this board, a tarball with compat `20005:N` where N ≥ 2 would pass. The USG
   firmware itself requires `20005:` with N ≥ 5 (tested on the device).
4. **A 4-byte patch per binary makes EdgeOS identify the board as `e220`:** replace the
   `bnez $v0, …` after the `ubnt_r1` load with `nop` in the five binaries that embed
   `hal::HwAccess` (table below).

## How the HAL is built

- `hal::HwAccess` is statically linked into several binaries (C++, boost). Exported symbols
  include `hal::HwAccess::HwAccess(bool)`, `hal::HwAccess::get(bool)` and
  `hal::HwAccess::refresh()`. `ubnt-util` additionally exports
  `hal::HwAccess::compatLevelSupported(std::string const&) const`.
- `ubnt-util` is the platform daemon (`sockd::SockD<plat::PlatSession>`, Unix stream socket).
  `ubnt-hal` is a thin client: `compatLevelSupported X` sends `{"compat": X}` through
  `plat::PlatClient`, and its exit status is 0 if the reply is `"1"`.
- `ubnt-hal-e` answers `getBoardIdE` itself, from its own `HwAccess` instance.

### Object fields (EdgeOS 3.0.1 `HwAccess`)

| Offset | Meaning | Source |
|---|---|---|
| `+0x20` | board_type | `/proc/octeon_info` `board_type` (store at `ubnt-hal-e:0x17224`) |
| `+0x3c` | ubnt_r1 (board sub-variant) | `ubnt_r1` (store at `0x17200`) |
| `+0x40` | ubnt_r2 | `ubnt_r2` (store at `0x171dc`) |
| `+0x4b` | port count (byte) | set per board in `refresh()` |
| `+0x5c`, `+0x60` | minimum compat levels | set per board (`+0x60 = 2` for 20005) |
| `+0x84` | combo-port set (`boost::unordered_set<int>`) | e220 r1=0 path inserts 6, 7 |
| `+0xec` | "valid" flag | `compatLevelSupported` returns false if 0 |
| `+0xf8` | board ID string (`getBoardIdE`) | ctor: empty; `refresh()` assigns |
| `+0x110` / `+0x128` | short / long model name | `refresh()` |
| `+0x140` | kernel partition | ctor `"NOT_SET"`, then `/dev/mmcblk0p1` |

## `getBoardIdE` (ubnt-hal-e)

The dispatcher in `main` compares `argv[1]` against command names. `getBoardIdE` (`0x9334`) →
`printf("%s", HwAccess::get(false)->boardId /* +0xf8 */)`.

`HwAccess::refresh()` (`0x15130`) parses `/proc/octeon_info` line by line (`key: value`,
`strtoull`), then switches on board_type (`0x15370`):

```
board_type == 20005 (0x4e25) → 0x16354:
    if (ubnt_r1 /* +0x3c */ != 0) goto 0x163fc;      // bnez $v0 @ 0x16358
    boardId = "e220"; shortName = "ER-e220"; longName = "UBNT ER-e220";
    hasCombo = 1; comboPorts += {6, 7};
0x163fc:
    portCount = 8; minCompat(+0x60) = 2; kernPart = "/dev/mmcblk0p1"; ...
```

The e200 case (board 20003) uses the same field: r1 = 0 → e200 (ERPro-8), 1 → e201 (ER-8),
2 → e202 (EP-R8).

USG 4.4.57 `ubnt-hal-e`, for comparison (`0x40c49c`): board 20005, `ubnt_r1` (`+0x28`) = 0 →
`e220`/`UGW8`; = 1 → `e221`/`UGW4` (`0x40d780`).

## `compatLevelSupported` (ubnt-util `0x1c4884`)

```c
bool HwAccess::compatLevelSupported(const std::string &s) const {
    if (!valid)                       /* +0xec */  return false;
    pos = s.find(':');
    if (pos == npos) { board = 20002; level = 0; }
    else {
        board = strtoul(s.substr(0, pos), 10);  if (board == 0) board = 20002;
        level = strtoul(s.substr(pos + 1), 10);
    }
    return board == board_type        /* +0x20 */
        && level >= min_a             /* +0x5c */
        && level >= min_b;            /* +0x60, = 2 for 20005 */
}
```

This matches the on-device USG results (`20005:4` refused, `20005:5..7` accepted, any
other board refused). The USG's minimum for 20005 is 5.

## Proposed binary patch

Change `bnez $v0, <skip>` (`14 40 00 28`) to `nop` (`00 00 00 00`). The following delay-slot
instruction is harmless either way.

| Binary (EdgeOS 3.0.1) | VA = file offset | Bytes now | Branch target |
|---|---|---|---|
| `usr/sbin/ubnt-hal-e` | `0x16358` | `14400028` | `0x163fc` |
| `usr/sbin/ubnt-util` | `0x1cb748` | `14400028` | `0x1cb7ec` |
| `usr/sbin/ubnt-adk` | `0x16ef8` | `14400028` | `0x16f9c` |
| `usr/sbin/ubnt-infctld` | `0x1dbc8` | `14400028` | `0x1dc6c` |
| `usr/sbin/ubnt-ifctl` | `0x896e8` | `14400028` | `0x8978c` |

`ubnt-hal` and `ubnt-cfgd` have no board table and need no patch.

Result: board ID `e220` and the model names are set on this unit too. Then the overlay files
from report 01 (`start-e.e220`, `ubnt-upgrade.e220`) apply as planned, with no `.e221`
variants needed.

### Still to decide or check before building

- **Port count 8 and combo ports {6, 7}** are UGW8 values. This unit has 4 ports with combo
  ports {2, 3} (eth2/eth3). Look at what consumes `+0x4b` and `+0x84` (`ubnt-ifctl`
  `list-sys-intfs`, SFP handling in `ubnt-infctld`) and decide whether to also patch the
  immediates (`addiu $v0, $zero, 6/7/8`) to 2/3/4.
- The `+0xec` "valid" flag: confirm it is set in the daemon on real hardware (it must be, since
  ERPro-8 upgrades work), but verify on the bench with `ubnt-hal compatLevelSupported 20005:5`.
- Everything here is static analysis. First bench boot (Route B) should check
  `ubnt-hal-e getBoardIdE`, `ubnt-hal getBoardId`, `show version`, `ip link`.

## Port count and combo-port usage (follow-up, 18 Dec 2026)

### Who uses the port count (`+0x4b`)

I scanned every read of `+0x4b` in the five binaries:

| Consumer | Effect of 8 instead of 4 on this unit |
|---|---|
| `check_port_idx(i)` = `0 <= i < portCount` (used by every `pport*`/`bport*` getter and setter) | eth4–7 pass validation, then the `/sys/module/ubnt_platform/eth%d/...` file doesn't exist → read/write fails, getter returns false. Harmless. |
| `getPortIdx("ethN")` (name → index) | Accepts eth4–7 names. Harmless. |
| PoE / power loops (`allPortsPoeOff`, `pportPowerOff`, `pportSetPoe`) | Gated by the PoE flags, which are 0 for 20005. Not reached. |
| `ubnt-ifctl show-switch` | Gated by `hasSwitch` (`+0x4e`), which is 0 for 20005. Not reached. |
| `ubnt-ifctl list-sys-intfs` (used by ~40 config templates for interface completion) | **Does not use the port count.** It calls `IntfMgr::listAllIntfs`, which lists real interfaces. |
| `ubnt-hal-e getPortCountE` | Prints 8. Only `start.e101` uses it (ER-Lite), so not relevant. |

Conclusion: a wrong port count is cosmetic or harmless, but setting it to 4 is cleaner and costs one word.

### Combo / SFP ports (`+0x80` flag, set at `+0x84`)

`pportIsSfpPresent(i)` (`ubnt-util 0x1c5db4`): if `hasCombo` (`+0x80`) and `i` is in the combo set,
read `/sys/module/ubnt_platform/eth<i>/sfp_present`. Otherwise check the SFP-only set (`+0xa0…`).
`pportIsSfpPort(i)` and `pportGetSfpData` use the same sets.

- Unpatched (r1 = 1 path): `hasCombo = 0`, sets empty → EdgeOS's tools never report an SFP on any port.
- `bnez` patch only: combo set {6, 7} → EdgeOS's tools check eth6/eth7 (absent) and ignore eth2/eth3.
- `bnez` patch + 6→2, 7→3: checks `eth2/sfp_present` and `eth3/sfp_present`, which exist on this
  hardware under the USG kernel (`/sys/module/ubnt_platform/eth2/sfp_present`, seen on the device).

These only affect userspace reporting (web UI, `show interfaces`, SFP data). Link and media
selection happen in the kernel PHY driver and `ubnt_platform.ko`.

### Full patch set (EdgeOS 3.0.1; VA = file offset in all five)

| Binary | r1 `bnez` → `nop` | combo 6 → 2 | combo 7 → 3 | ports 8 → 4 |
|---|---|---|---|---|
| `ubnt-hal-e` | `0x16358` | `0x163b8` | `0x163d8` | `0x163fc` |
| `ubnt-util` | `0x1cb748` | `0x1cb7a8` | `0x1cb7c8` | `0x1cb7ec` |
| `ubnt-adk` | `0x16ef8` | `0x16f58` | `0x16f78` | `0x16f9c` |
| `ubnt-infctld` | `0x1dbc8` | `0x1dc28` | `0x1dc48` | `0x1dc6c` |
| `ubnt-ifctl` | `0x896e8` | `0x89748` | `0x89768` | `0x8978c` |

Byte changes: `14400028` → `00000000`, `24020006` → `24020002`, `24020007` → `24020003`,
`24020008` → `24020004`. All four sit inside the board_type 20005 branch, so no other board is
affected. A patch script should check the existing bytes before writing, and refuse if they differ.

### Bench checks this adds

- Does EdgeOS's `ubnt_platform.ko` create `/sys/module/ubnt_platform/eth{0..3}/` (with
  `sfp_present`, `sfp_data` on eth2/eth3) for board 20005, as the USG module does?
- After patching: `ubnt-hal-e getPortCountE` = 4, SFP shown on eth2/eth3 in the web UI with a
  module inserted.
