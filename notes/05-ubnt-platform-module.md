# 05 — `ubnt_platform.ko`: port names, sysfs and SFP on the USG-Pro-4

Written 20 Dec 2026, after the first bench boot (`work/bench/boot1.log`).

## First boot result (build r1, tool 0.1.0)
- The kernel, root filesystem, eMMC, overlay, our default config (host name) and all services came up.
- Ethernet hardware works (gigabit link and received packets on two ports), but the ports were named
  **eth4–eth7**. The config for eth0–eth3 did not apply, so there was no IP address and no SSH.
- `ubnt_platform: init suspiciously returned 1`. No `global/` or `ethN/` entries under
  `/sys/module/ubnt_platform` (temperature, fan, carrier, speed, SFP).

## Cause (disassembled with `scripts/kodis.py`, module has symbols)
| Function | EdgeOS module | USG's own module |
|---|---|---|
| `netdev_name_hook` | interface 0 ports are always `eth(port+4)` | board 20005 rev 1 is exempt: `eth(port)` |
| `ubnt_bcm_phy_init` | board 20005: only revision 0 accepted, otherwise returns 1 | rev 0 = 8 ports, rev 1 = 4 ports |
| `bcm5482s_config_init` | SFP combo ports fixed at 6 and 7 | last two ports (so 2 and 3) |

The PHY setup tables are identical in both modules, as are the combo GPIO numbers
(1/5/9/12 and 2/6/10/13).

The EdgeOS path for board 20005 has two more gaps, found by reading the code (not seen on the bench):
- `i2c_sfp1` (address 0x51, SFP diagnostics) is never set up, but `bcm5482s_read_status` uses it for any
  SFP with diagnostics. That is a NULL adapter, so probably a kernel crash.
- The `global/` attribute list is never set, so temperature and fan would be missing.

The ER-e200 rev 0 path sets up both, on the same I2C bus, then joins the same common code.

## Patch (8 words, tool 0.2.0; offsets are file offsets, same in v3.0.1 and v2.0.9-hotfix.7)
| Offset | Old | New | Effect |
|---|---|---|---|
| 0x3da4 | 24e70004 | 24e70000 | interface 0 ports are eth0–3 |
| 0x13b38 | 14400179 | 1000ff51 | board 20005: branch to the ER-e200 rev 0 setup path |
| 0x13b3c | 24020001 | 24040001 | I2C bus 1 argument for that path |
| 0x13ba4 | 24030008 | 24030004 | port count 8 → 4 |
| 0x3c08 | 24050006 | 24050002 | combo port 6 → 2 |
| 0x3c14 | 24060007 | 24060003 | combo port 7 → 3 |
| 0x3c24 | 0000182d | 24050006 | keep GPIO 6 for the second combo port (the old code reused the 6) |
| 0x3c40 | 0060102d | 0000102d | return 0 directly for the second combo port |

The module is unsigned. The builder matches by function and code pattern and refuses anything else.
**Tested on the device 20 Dec 2026:** port names, temperature, fan and per-port entries are correct.
Still to test: SFP modules, with and without diagnostics.
