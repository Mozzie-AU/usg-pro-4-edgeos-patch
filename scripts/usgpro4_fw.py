#!/usr/bin/env python3
"""usgpro4_fw: convert an EdgeOS ER-e200 (ER-8/ERPro-8/EP-R8) firmware tarball so it installs and
runs on a UniFi Security Gateway Pro 4 (Octeon board_type 20005, ubnt_r1 = 1, "UGW4").

Commands (run with the project venv; fakeroot and squashfs-tools 4.6 must be installed):

  .venv/bin/python -I scripts/usgpro4_fw.py inspect <ER-e200.tar>
  .venv/bin/python -I scripts/usgpro4_fw.py build   <ER-e200.tar> [-o OUT.tar] [--workdir DIR]
                                                     [--no-version-suffix] [--keep-work]
  .venv/bin/python -I scripts/usgpro4_fw.py verify  <OUT.tar> <ER-e200.tar> [--workdir DIR]

What `build` changes (and nothing else; `verify` proves it):
  * kernel (vmlinux.tmp): untouched, byte-identical.
  * compat: "20003:<lvl>" -> "20005:<lvl>" so `add system image` on the USG and on patched EdgeOS
    accept it.
  * version.tmp: "-usgpro4" appended to the version (unless --no-version-suffix).
  * squashfs, rebuilt under fakeroot with the original compression/block size, preserving every
    owner, mode, device node, symlink and security.capability xattr:
      - HAL binaries that embed hal::HwAccess (ubnt-hal-e, ubnt-util, ubnt-adk, ubnt-infctld,
        ubnt-ifctl in 3.0.1; found by code pattern, not fixed offsets): in the board_type 20005
        branch, ignore ubnt_r1 (bnez -> nop), combo ports 6/7 -> 2/3, port count 8 -> 4.
      - kernel module ubnt_platform.ko: name the ports eth0-3 (not eth4-7), accept board 20005
        revision 1, 4 ports, SFP combo ports 2/3 (matches what the USG's own module does)
      - + etc/ubnt/ubnt-rcS/start-e.e220   (start-e.e200 without the U-Boot auto-flash block)
      - + usr/bin/ubnt-upgrade.e220         (ubnt-upgrade.e200 with bootloader functions disabled)
      - + opt/vyatta/etc/config.boot.default-e220 (USG-Pro-4 port layout)
      - + usr/sbin/usgpro4-led, usgpro4-led.service, etc/ubnt/post-config.e220
                                            (front panel LED, same patterns as the USG firmware)
      - + etc/ubnt/usgpro4-build.json       (build record)
      - web UI devices.json: an entry for this board (otherwise "unknown device", 1 port)

Safety: this tool only reads the vendor tarball and writes new files under the work/output
directories. It never runs anything from the firmware and never talks to a device.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # our own scripts dir only (mipsdis, sqxattrs)

TOOL_VERSION = "0.3.0"
SRC_BOARD = 20003          # ER-e200 family
DST_BOARD = 20005          # USG-Pro-4 (UBNT_E220)
MEMBERS = ["vmlinux.tmp", "vmlinux.tmp.md5", "squashfs.tmp", "squashfs.tmp.md5",
           "version.tmp", "compat"]
HAL_SEARCH_DIRS = ["usr/sbin", "usr/bin", "sbin", "bin", "opt/vyatta/sbin", "opt/vyatta/bin"]
HAL_MARKER = b"UBNT ER-e220\x00"
COMBO_FROM_TO = {6: 2, 7: 3}
PORTS_FROM_TO = {8: 4}
SQ_OPTS = ["-comp", "xz", "-b", "131072", "-noappend", "-no-progress", "-quiet"]
NEW_FILES = {
    "start": "etc/ubnt/ubnt-rcS/start-e.e220",
    "upgrade": "usr/bin/ubnt-upgrade.e220",
    "defcfg": "opt/vyatta/etc/config.boot.default-e220",
    "led": "usr/sbin/usgpro4-led",
    "ledunit": "lib/systemd/system/usgpro4-led.service",
    "postcfg": "etc/ubnt/post-config.e220",
    "record": "etc/ubnt/usgpro4-build.json",
}
LED_SOURCE = os.path.join(HERE, "usgpro4_led.pl")
DEVICES_JSON = "var/www/python/edgeos_gui/data/devices.json"
UI_MODEL = "ER-e220"       # what the patched HAL reports in /tmp/device_model
UI_ENTRY = {"name": "UniFi Security Gateway Pro", "features": {
    "ports": 4, "poe": False, "sfp": {"ports": ["eth2", "eth3"]}}}


class Refuse(Exception):
    """The input does not look exactly as expected: stop rather than guess."""


# ----------------------------------------------------------------------------- helpers

def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError("command failed (%d): %s\n%s%s" % (
            r.returncode, " ".join(cmd), r.stdout[-2000:], r.stderr[-2000:]))
    return r.stdout


def need_tools():
    for t in ("fakeroot", "unsquashfs", "mksquashfs"):
        if not shutil.which(t):
            raise Refuse("required tool not found: %s" % t)


def read_tar(path, dest):
    """Extract exactly the six expected regular members; refuse anything else."""
    with tarfile.open(path, "r:") as t:
        infos = t.getmembers()
        names = [i.name for i in infos]
        if sorted(names) != sorted(MEMBERS):
            raise Refuse("unexpected tar members: %s" % names)
        for i in infos:
            if not i.isreg() or "/" in i.name or i.name.startswith("."):
                raise Refuse("unsafe or non-regular member: %s" % i.name)
        os.makedirs(dest, exist_ok=True)
        for i in infos:
            with t.extractfile(i) as src, open(os.path.join(dest, i.name), "wb") as dst:
                shutil.copyfileobj(src, dst)
        return infos, t.format if hasattr(t, "format") else tarfile.GNU_FORMAT


def check_md5s(d):
    for f in ("vmlinux.tmp", "squashfs.tmp"):
        want = open(os.path.join(d, f + ".md5")).read().split()[0].lower()
        got = md5(os.path.join(d, f))
        if want != got:
            raise Refuse("%s md5 mismatch: file %s, .md5 says %s" % (f, got, want))


def parse_compat(d):
    raw = open(os.path.join(d, "compat")).read().strip()
    try:
        board, level = raw.split(":")
        return int(board), int(level), raw
    except ValueError:
        raise Refuse("unparseable compat %r" % raw)


def read_version(d):
    raw = open(os.path.join(d, "version.tmp")).read()
    if not raw.startswith("Version:"):
        raise Refuse("unexpected version.tmp: %r" % raw[:60])
    return raw.split()[-1], raw


# ----------------------------------------------------------------------------- HAL patch finder

def find_hal_sites(path):
    """Locate the board_type 20005 naming branch in a HAL binary and return the patch list.

    Pattern (EdgeOS 2.x/3.x, MIPS32 PIC):
        lw    Rr1, <off>(base)        ; ubnt_r1
        bnez  Rr1, T                  ; skip naming unless r1 == 0     -> nop
        ... assign "e220", "ER-e220", "UBNT ER-e220"
        addiu Rx, $zero, 6  ; addiu Ry, $zero, 7   (combo-port set)   -> 2, 3
      T:
        addiu Rp, $zero, 8 ... sb Rp, <portcount>(...)               -> 4
    Exactly one such site must exist; anything else is refused.
    """
    import mipsdis  # noqa: E402  (our scripts dir)
    b = mipsdis.Bin(path)
    b.annotate()
    sites = []
    for i, ins in enumerate(b.insns):
        _note, val = b.notes[ins.address]
        if not (val and val[0] == "num" and b.cstr(val[1]) == "e220"):
            continue
        bn = None
        for j in range(i, max(0, i - 14), -1):
            x = b.insns[j]
            if x.mnemonic == "bnez" and b.insns[j - 1].mnemonic == "lw":
                bn = j
                break
        if bn is None:
            raise Refuse("%s: 'e220' assignment without preceding lw/bnez" % path)
        bnez = b.insns[bn]
        lw = b.insns[bn - 1]
        if lw.op_str.split(",")[0] != bnez.op_str.split(",")[0]:
            raise Refuse("%s: lw/bnez register mismatch at 0x%x" % (path, bnez.address))
        target = bnez.operands[1].imm
        combo = {}
        for x in b.insns[bn + 1:b.idx[target]]:
            if x.mnemonic == "addiu" and x.op_str.split(", ")[1:2] == ["$zero"]:
                imm = x.operands[2].imm
                if imm in COMBO_FROM_TO:
                    if imm in combo:
                        raise Refuse("%s: duplicate combo immediate %d" % (path, imm))
                    combo[imm] = x
        if sorted(combo) != sorted(COMBO_FROM_TO):
            raise Refuse("%s: combo-port immediates not found as expected (%s)"
                         % (path, sorted(combo)))
        port = None
        t = b.idx[target]
        for k, x in enumerate(b.insns[t:t + 6]):
            if x.mnemonic == "addiu" and x.op_str.endswith("$zero, 8"):
                reg = x.op_str.split(",")[0]
                for y in b.insns[t + k + 1:t + k + 14]:
                    if y.mnemonic == "sb" and y.op_str.split(",")[0] == reg:
                        port = (x, y)
                        break
                break
        if port is None:
            raise Refuse("%s: port-count store not found at branch target 0x%x" % (path, target))
        sites.append({"lw": lw, "bnez": bnez, "combo": combo, "port": port, "target": target})
    if len(sites) != 1:
        raise Refuse("%s: expected exactly one board-20005 naming site, found %d"
                     % (path, len(sites)))

    s = sites[0]

    def foff(va):
        for seg in b.f.iter_segments():
            if seg["p_type"] == "PT_LOAD" and seg["p_vaddr"] <= va < seg["p_vaddr"] + seg["p_filesz"]:
                return va - seg["p_vaddr"] + seg["p_offset"]
        raise Refuse("%s: VA 0x%x not in a loadable segment" % (path, va))

    def word(va):
        return b.read(va, 4)

    patches = []
    bz = s["bnez"]
    patches.append({"what": "ignore ubnt_r1 (%s; bnez %s)" % (s["lw"].op_str, bz.op_str),
                    "va": bz.address, "off": foff(bz.address),
                    "old": word(bz.address).hex(), "new": "00000000"})
    for imm, x in sorted(s["combo"].items()):
        old = word(x.address)
        new = old[:2] + COMBO_FROM_TO[imm].to_bytes(2, "big")
        patches.append({"what": "combo port %d -> %d" % (imm, COMBO_FROM_TO[imm]),
                        "va": x.address, "off": foff(x.address), "old": old.hex(), "new": new.hex()})
    x, y = s["port"]
    old = word(x.address)
    new = old[:2] + PORTS_FROM_TO[8].to_bytes(2, "big")
    patches.append({"what": "port count 8 -> 4 (stored by sb %s)" % y.op_str,
                    "va": x.address, "off": foff(x.address), "old": old.hex(), "new": new.hex()})
    return patches


def find_kmod_patches(path):
    """Patch list for ubnt_platform.ko (symbols and relocations are present, so match by function).

    The USG's own build of this module special-cases board 20005 rev 1; the EdgeOS one does not.
    Every patched word must match exactly and must not carry a relocation.
    """
    import kodis  # noqa: E402  (our scripts dir)
    k = kodis.Ko(path)

    def func(name):
        s = k.find(name)
        sec = k.secs[s["st_shndx"]]
        a, n = s["st_value"], s["st_size"]
        d = sec.data()[a:a + n]
        rel = {o - a: r for o, r in k.rel.get(s["st_shndx"], {}).items() if a <= o < a + n}
        return name, a, sec["sh_offset"] + a, [d[i:i + 4].hex() for i in range(0, n, 4)], rel

    patches = []

    def add(fn, i, old, new, what):
        name, a, off, words, rel = fn
        if words[i] != old or i * 4 in rel:
            raise Refuse("%s: %s+0x%x is %s (relocated: %s), expected %s"
                         % (path, name, i * 4, words[i], i * 4 in rel, old))
        patches.append({"what": "%s: %s" % (name, what), "va": a + i * 4, "off": off + i * 4,
                        "old": old, "new": new})

    def only(fn, seq, what):
        words = fn[3]
        hits = [i for i in range(len(words) - len(seq) + 1)
                if all(w is None or words[i + j] == w for j, w in enumerate(seq))]
        if len(hits) != 1:
            raise Refuse("%s: %s: %s matched %d times" % (path, fn[0], what, len(hits)))
        return hits[0]

    f = func("netdev_name_hook")
    i = only(f, ["03200008", "24e70004"], "interface 0 name offset")       # jr t9; addiu a3,a3,4
    add(f, i + 1, "24e70004", "24e70000", "interface 0 ports are eth0-3, not eth4-7")

    f = func("ubnt_bcm_phy_init")
    # li a0,20005; bne v1,a0,fail; nop; j <20005 branch>; nop
    i = only(f, ["24044e25", None, "00000000", None, "00000000"], "board 20005 test")
    sym, _typ, addend = f[4].get((i + 3) * 4, (None, None, None))
    if sym is None or f[3][i + 3] != "08000000":
        raise Refuse("%s: board 20005 branch is not a relocated jump" % path)
    t = (k.syms[sym]["st_value"] + addend - f[1]) // 4
    if not 0 < t < len(f[3]) - 2 or not f[3][t].startswith("1440") or f[3][t + 1] != "24020001":
        raise Refuse("%s: board 20005 revision check not found" % path)
    # The vendor 20005 path never sets up i2c_sfp1 (NULL adapter when an SFP with diagnostics is
    # read) or the global sysfs attributes (temp, fan). The ER-e200 rev 0 path does both, on the
    # same I2C bus, then joins the same common code. Send every 20005 revision there.
    e = only(f, ["24030001", None, None, "10400006", "24040001"], "ER-e200 revision 0 branch")
    dst = e + 3 + 1 + 6
    end = next((n for n in range(dst, len(f[3])) if f[3][n] == "08000000"), None)
    names = {k.target(r).split("+")[0] for o, r in f[4].items()
             if end is not None and dst * 4 <= o <= (end + 1) * 4}
    if not {"i2c_sfp", "i2c_sfp1", "_glb_def_attrs", "_glb_kobj_type"} <= names:
        raise Refuse("%s: ER-e200 rev 0 path does not set up what we need: %s" % (path, names))
    br = "1000%04x" % ((dst - (t + 1)) & 0xFFFF)
    add(f, t, f[3][t], br, "board 20005: use the ER-e200 rev 0 setup path")  # was bnez v0,fail
    add(f, t + 1, "24020001", "24040001", "I2C bus 1 argument for that path")
    hits = [i for i, w in enumerate(f[3][:-2]) if w == "24030008"
            and (i + 1) * 4 in f[4] and k.target(f[4][(i + 1) * 4]) == "_ubnt_num_intf"
            and f[3][i + 2] == "ac430000"]
    if len(hits) != 1 or hits[0] < t:
        raise Refuse("%s: port count store not found after the board branch" % path)
    add(f, hits[0], "24030008", "24030004", "port count 8 -> 4")

    f = func("bcm5482s_config_init")
    i = only(f, ["24050006", "90440040", "10850012", "24060007", "1486ffee", None, "24040002",
                 "0000182d", "a0440057", "2404000a", "a0440059", "2404000d", "a0450058",
                 "a044005a", "0060102d"], "combo port GPIO setup")
    add(f, i, "24050006", "24050002", "combo port 6 -> 2")
    add(f, i + 3, "24060007", "24060003", "combo port 7 -> 3")
    # $a1 (was 6) is also stored as a GPIO number for the second combo port. Rebuild the 6 in
    # place of `move v1,zero`, and return 0 directly instead of through v1.
    add(f, i + 7, "0000182d", "24050006", "keep GPIO 6 for the second combo port")
    add(f, i + 14, "0060102d", "0000102d", "return 0 for the second combo port")
    return patches


def kmod_candidates(root):
    out = []
    base = os.path.join(root, "lib/modules")
    for dp, _dns, fns in os.walk(base):
        for n in fns:
            if n == "ubnt_platform.ko":
                out.append(os.path.relpath(os.path.join(dp, n), root))
    return sorted(out)


def hal_candidates(root):
    out = []
    for d in HAL_SEARCH_DIRS:
        p = os.path.join(root, d)
        if not os.path.isdir(p):
            continue
        for name in sorted(os.listdir(p)):
            fp = os.path.join(p, name)
            if os.path.islink(fp) or not os.path.isfile(fp):
                continue
            with open(fp, "rb") as f:
                head = f.read(4)
                if head != b"\x7fELF":
                    continue
                if HAL_MARKER in head + f.read():
                    out.append(os.path.relpath(fp, root))
    return out


def apply_patches(path, patches):
    st = os.stat(path)
    if not st.st_mode & stat.S_IWUSR:
        os.chmod(path, st.st_mode | stat.S_IWUSR)
    with open(path, "r+b") as f:
        for p in patches:
            f.seek(p["off"])
            cur = f.read(4).hex()
            if cur != p["old"]:
                raise Refuse("%s @0x%x: expected %s, found %s" % (path, p["off"], p["old"], cur))
        for p in patches:
            f.seek(p["off"])
            f.write(bytes.fromhex(p["new"]))
    os.chmod(path, stat.S_IMODE(st.st_mode))


# ----------------------------------------------------------------------------- added files

def make_start_e(src_text):
    marker = "# Update bootloader if available"
    if src_text.count(marker) == 1:
        out = src_text[:src_text.index(marker)].rstrip() + "\n"
    elif marker not in src_text and "upgrade-boot" not in src_text and "mtd" not in src_text:
        out = src_text
    else:
        raise Refuse("start-e.e200: bootloader block not where expected; review by hand")
    for bad in ("mtd", "flash", "upgrade-boot", "bootloader"):
        if bad in out:
            raise Refuse("start-e.e220 would still mention %r" % bad)
    if "modprobe octeon-ethernet" not in out:
        raise Refuse("start-e.e200 no longer loads octeon-ethernet; review by hand")
    hdr = ("# usgpro4: generated from start-e.e200 by usgpro4_fw %s.\n"
           "# The bootloader auto-upgrade block has been removed: never flash U-Boot on USG-Pro-4.\n"
           % TOOL_VERSION)
    lines = out.split("\n", 1)
    return (lines[0] + "\n" + hdr + "systemctl --no-block start usgpro4-led.service\n"
            + (lines[1] if len(lines) > 1 else ""))


LED_UNIT = """[Unit]
Description=USG-Pro-4 front panel LED
DefaultDependencies=no
Conflicts=shutdown.target
Before=shutdown.target

[Service]
ExecStart=/usr/sbin/usgpro4-led daemon
Restart=on-failure
RestartSec=5
"""


def make_post_config(src_text):
    if not src_text.startswith("#!/bin/bash") or "mtd" in src_text or "exit" in src_text:
        raise Refuse("post-config.e200 layout changed; review by hand")
    return (src_text.rstrip() + "\n\n# usgpro4: the boot configuration has loaded (read by usgpro4-led)\n"
            "touch /run/usgpro4-config-loaded\n")


def add_ui_device(root):
    """Insert the board into the web UI's device list, leaving the rest of the text as it is."""
    path = os.path.join(root, DEVICES_JSON)
    text = open(path).read()
    data = json.loads(text)
    if UI_MODEL in data:
        raise Refuse("%s already lists %s; review by hand" % (DEVICES_JSON, UI_MODEL))
    mark = '    "unknown": {'
    if text.count(mark) != 1:
        raise Refuse("%s: 'unknown' entry not where expected" % DEVICES_JSON)
    body = json.dumps({UI_MODEL: UI_ENTRY}, indent=4).split("\n")[1:-1]
    new = text.replace(mark, "\n".join(body) + ",\n" + mark)
    if json.loads(new) != {**data, UI_MODEL: UI_ENTRY}:
        raise Refuse("%s: edit did not produce the expected data" % DEVICES_JSON)
    with open(path, "w") as f:
        f.write(new)


def make_upgrade_plat(src_text):
    if "platform_upgrade_boot" not in src_text or "mount_kern_part" not in src_text:
        raise Refuse("ubnt-upgrade.e200 layout changed; review by hand")
    return src_text.rstrip() + """

# --- usgpro4 (usgpro4_fw %s) -------------------------------------------------------------
# USG-Pro-4 keeps its own U-Boot (e221_*) on NOR /dev/mtd1. Never erase or write it.
platform_get_boot_dev ()
{
    echo ""
}

platform_upgrade_boot ()
{
    echo "Bootloader upgrade is disabled on USG-Pro-4 (usgpro4 build)."
    exit 1
}
""" % TOOL_VERSION


USG4_INTERFACES = """interfaces {
    ethernet eth0 {
        address 192.168.1.1/24
        description LAN1
    }
    ethernet eth1 {
        description LAN2
    }
    ethernet eth2 {
        address dhcp
        description WAN1
        firewall {
            in {
                ipv6-name WANv6_IN
                name WAN_IN
            }
            local {
                ipv6-name WANv6_LOCAL
                name WAN_LOCAL
            }
        }
    }
    ethernet eth3 {
        description WAN2
    }
    loopback lo {
    }
}
"""


def make_default_config(src_text):
    lines = src_text.split("\n")
    try:
        a = lines.index("interfaces {")
        b = lines.index("}", a)
    except ValueError:
        raise Refuse("config.boot.default-e200: top-level interfaces block not found")
    out = lines[:a] + USG4_INTERFACES.rstrip("\n").split("\n") + lines[b + 1:]
    text = "\n".join(out)
    n = text.count("host-name EdgeRouter-Pro-8-Port")
    if n != 1:
        raise Refuse("config.boot.default-e200: host-name line not found")
    text = text.replace("host-name EdgeRouter-Pro-8-Port", "host-name USG-Pro-4")
    for need in ("WAN_IN", "WAN_LOCAL", "WANv6_IN", "WANv6_LOCAL", "vyatta-config-version"):
        if need not in text:
            raise Refuse("default config lost %s" % need)
    return text


def add_file(root, rel, text, like):
    """Create root/rel with text, copying owner/mode from root/like (run under fakeroot)."""
    dst = os.path.join(root, rel)
    if os.path.lexists(dst):
        raise Refuse("%s already exists in this firmware: it may support this board already; "
                     "review by hand" % rel)
    st = os.lstat(os.path.join(root, like))
    with open(dst, "w") as f:
        f.write(text)
    os.chown(dst, st.st_uid, st.st_gid)
    os.chmod(dst, stat.S_IMODE(st.st_mode))


# ----------------------------------------------------------------------------- modify (runs under fakeroot)

def cmd_modify(root, record_path):
    rec = json.load(open(record_path))
    cands = hal_candidates(root)
    if not cands:
        raise Refuse("no HAL binaries containing the board table were found")
    rec["hal"] = {}
    for rel in cands:
        patches = find_hal_sites(os.path.join(root, rel))
        apply_patches(os.path.join(root, rel), patches)
        rec["hal"][rel] = patches
    kmods = kmod_candidates(root)
    if len(kmods) != 1:
        raise Refuse("expected one ubnt_platform.ko, found %s" % kmods)
    rec["kmod"] = {}
    for rel in kmods:
        patches = find_kmod_patches(os.path.join(root, rel))
        apply_patches(os.path.join(root, rel), patches)
        rec["kmod"][rel] = patches
    j = os.path.join
    add_file(root, NEW_FILES["start"],
             make_start_e(open(j(root, "etc/ubnt/ubnt-rcS/start-e.e200")).read()),
             "etc/ubnt/ubnt-rcS/start-e.e200")
    add_file(root, NEW_FILES["upgrade"],
             make_upgrade_plat(open(j(root, "usr/bin/ubnt-upgrade.e200")).read()),
             "usr/bin/ubnt-upgrade.e200")
    add_file(root, NEW_FILES["defcfg"],
             make_default_config(open(j(root, "opt/vyatta/etc/config.boot.default-e200")).read()),
             "opt/vyatta/etc/config.boot.default-e200")
    add_file(root, NEW_FILES["led"], open(LED_SOURCE).read(), "usr/bin/ubnt-upgrade")
    add_file(root, NEW_FILES["ledunit"], LED_UNIT, "lib/systemd/system/ubnt-rcS.service")
    add_file(root, NEW_FILES["postcfg"],
             make_post_config(open(j(root, "etc/ubnt/post-config.e200")).read()),
             "etc/ubnt/post-config.e200")
    add_ui_device(root)
    rec["edited"] = [DEVICES_JSON]
    rec["added"] = list(NEW_FILES.values())
    add_file(root, NEW_FILES["record"], json.dumps(rec, indent=1) + "\n", "etc/ubnt-compat")
    json.dump(rec, open(record_path, "w"), indent=1)


# ----------------------------------------------------------------------------- inspect

def cmd_inspect(args):
    import tempfile
    with tempfile.TemporaryDirectory(dir=args.workdir) as tmp:
        infos, _fmt = read_tar(args.tar, tmp)
        check_md5s(tmp)
        board, level, raw = parse_compat(tmp)
        ver, _ = read_version(tmp)
        print("tarball   : %s" % args.tar)
        print("sha256    : %s" % sha256(args.tar))
        print("version   : %s" % ver)
        print("compat    : %s  (board %d %s)" % (raw, board, {
            SRC_BOARD: "= ER-e200 family", DST_BOARD: "= already USG-Pro-4"}.get(board, "UNKNOWN")))
        print("md5s      : OK")
        sq = os.path.join(tmp, "squashfs.tmp")
        root = os.path.join(tmp, "root")
        run(["unsquashfs", "-n", "-no-xattrs", "-d", root, sq] + HAL_SEARCH_DIRS
            + ["lib/modules"])
        for rel in hal_candidates(root):
            try:
                ps = find_hal_sites(os.path.join(root, rel))
                print("HAL       : %-28s %s" % (rel, ", ".join(
                    "0x%x %s->%s" % (p["off"], p["old"], p["new"]) for p in ps)))
            except Refuse as e:
                print("HAL       : %-28s NOT PATCHABLE: %s" % (rel, e))
        for rel in kmod_candidates(root):
            try:
                ps = find_kmod_patches(os.path.join(root, rel))
                print("module    : %s\n            %s" % (rel, ", ".join(
                    "0x%x %s->%s" % (p["off"], p["old"], p["new"]) for p in ps)))
            except (Refuse, SystemExit) as e:
                print("module    : %s NOT PATCHABLE: %s" % (rel, e))
        import sqxattrs
        rd = sqxattrs.XattrReader(sq)
        rd.load()
        print("xattr ids : %d" % len(rd.ids))
    return 0


# ----------------------------------------------------------------------------- build

def xattr_rows(sq):
    out = run([os.path.join(sys.prefix, "bin", "python"), "-I",
               os.path.join(HERE, "sqxattrs.py"), sq, "--json"])
    return json.loads(out)


def cmd_build(args):
    need_tools()
    src = os.path.abspath(args.tar)
    base = os.path.basename(src)
    if not base.endswith(".tar"):
        raise Refuse("input must be a .tar")
    stem = base[:-4]
    workdir = os.path.abspath(args.workdir or os.path.join("work", "build-" + stem))
    if os.path.exists(workdir):
        raise Refuse("work directory exists, remove it first: %s" % workdir)
    out = os.path.abspath(args.output or os.path.join("build", stem.replace("ER-e200", "USGPRO4-e220", 1)
                                                      + ".usgpro4.tar"))
    if os.path.exists(out):
        raise Refuse("output exists: %s" % out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    indir = os.path.join(workdir, "in")
    infos, fmt = read_tar(src, indir)
    check_md5s(indir)
    board, level, raw_compat = parse_compat(indir)
    if board != SRC_BOARD:
        raise Refuse("compat %s is not the ER-e200 family (%d)" % (raw_compat, SRC_BOARD))
    ver, raw_ver = read_version(indir)
    print("source  %s  version %s  compat %s" % (base, ver, raw_compat))

    sq = os.path.join(indir, "squashfs.tmp")
    xrows = xattr_rows(sq)
    for r in xrows:
        if any(c.isspace() for c in r["path"]) or not r["name"].startswith("security.capability"):
            raise Refuse("unexpected xattr entry, review by hand: %s" % r)
    pf = os.path.join(workdir, "xattrs.pf")
    with open(pf, "w") as f:
        for r in xrows:
            f.write("%s x %s=0x%s\n" % (r["path"], r["name"], r["value_hex"]))
    print("xattrs  %d security.capability entries recorded" % len(xrows))

    state = os.path.join(workdir, "fakeroot.state")
    root = os.path.join(workdir, "root")
    run(["fakeroot", "-s", state, "--", "unsquashfs", "-n", "-no-xattrs", "-d", root, sq])

    record = {
        "tool": "usgpro4_fw", "tool_version": TOOL_VERSION,
        "built": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "source_tar": base, "source_sha256": sha256(src), "source_version": ver,
        "source_compat": raw_compat, "target_board_type": DST_BOARD,
    }
    rec_path = os.path.join(workdir, "record.json")
    json.dump(record, open(rec_path, "w"), indent=1)
    run(["fakeroot", "-i", state, "-s", state, "--",
         os.path.join(sys.prefix, "bin", "python"), "-I", os.path.abspath(__file__),
         "_modify", root, rec_path])
    record = json.load(open(rec_path))
    for rel, ps in {**record["hal"], **record["kmod"]}.items():
        print("patched %-26s %s" % (rel, ", ".join("0x%x" % p["off"] for p in ps)))
    for rel in record["edited"]:
        print("edited  %s" % rel)
    for rel in record["added"]:
        print("added   %s" % rel)

    outdir = os.path.join(workdir, "out")
    os.makedirs(outdir)
    new_sq = os.path.join(outdir, "squashfs.tmp")
    run(["fakeroot", "-i", state, "--", "mksquashfs", root, new_sq] + SQ_OPTS + ["-pf", pf])
    shutil.copy2(os.path.join(indir, "vmlinux.tmp"), os.path.join(outdir, "vmlinux.tmp"))
    shutil.copy2(os.path.join(indir, "vmlinux.tmp.md5"), os.path.join(outdir, "vmlinux.tmp.md5"))
    with open(os.path.join(outdir, "squashfs.tmp.md5"), "w") as f:
        f.write(md5(new_sq) + "\n")
    new_ver = ver if args.no_version_suffix else ver + "-usgpro4"
    with open(os.path.join(outdir, "version.tmp"), "w") as f:
        f.write(raw_ver.replace(ver, new_ver))
    with open(os.path.join(outdir, "compat"), "w") as f:
        f.write("%d:%d\n" % (DST_BOARD, level))

    now = int(datetime.datetime.now().timestamp())
    with tarfile.open(out, "w:", format=fmt) as t:
        for info in infos:
            p = os.path.join(outdir, info.name)
            ni = tarfile.TarInfo(info.name)
            ni.size = os.path.getsize(p)
            ni.mode, ni.uid, ni.gid = info.mode, info.uid, info.gid
            ni.uname, ni.gname = info.uname, info.gname
            ni.mtime = info.mtime if info.name.startswith("vmlinux") else now
            with open(p, "rb") as f:
                t.addfile(ni, f)
    record["output_tar"] = os.path.basename(out)
    record["output_sha256"] = sha256(out)
    record["output_version"] = new_ver
    record["output_compat"] = "%d:%d" % (DST_BOARD, level)
    with open(out + ".json", "w") as f:
        json.dump(record, f, indent=1)
    with open(out + ".sha256", "w") as f:
        f.write("%s  %s\n" % (record["output_sha256"], os.path.basename(out)))
    print("output  %s" % out)
    print("sha256  %s" % record["output_sha256"])

    print("verify  ...")
    rc = verify(out, src, os.path.join(workdir, "verify"))
    if not args.keep_work and rc == 0:
        shutil.rmtree(workdir)
    return rc


# ----------------------------------------------------------------------------- verify

def listing(sq):
    """Map path -> (mode, uid/gid, size-or-device, symlink target) from unsquashfs -lln.

    Directory sizes are ignored (they change whenever an entry is added)."""
    import re
    rx = re.compile(r"^(\S+)\s+(\d+/\d+)\s+(\d+,\s*\d+|\d+)\s+\S+\s+\S+\s(.*)$")
    out = run(["unsquashfs", "-lln", sq])
    res = {}
    for line in out.splitlines():
        if not line[:1] in "-dlcbps":
            continue
        m = rx.match(line)
        if not m:
            raise Refuse("cannot parse listing line: %r" % line)
        mode, owner, size, rest = m.groups()
        size = size.replace(" ", "")
        name, _, target = rest.partition(" -> ")
        res[name] = (mode, owner, "" if mode[0] == "d" else size, target)
    return res


def tree_hashes(root):
    h = {}
    for dp, dns, fns in os.walk(root):
        for n in fns:
            p = os.path.join(dp, n)
            if os.path.isfile(p) and not os.path.islink(p):
                h[os.path.relpath(p, root)] = md5(p)
    return h


def verify(new_tar, src_tar, workdir):
    import sqxattrs  # noqa: F401
    if os.path.exists(workdir):
        shutil.rmtree(workdir)
    a, b = os.path.join(workdir, "orig"), os.path.join(workdir, "new")
    read_tar(src_tar, a)
    read_tar(new_tar, b)
    problems = []

    def bad(msg):
        problems.append(msg)
        print("  FAIL  " + msg)

    def ok(msg):
        print("  ok    " + msg)

    check_md5s(b)
    ok("md5 files match their contents")
    if md5(os.path.join(a, "vmlinux.tmp")) == md5(os.path.join(b, "vmlinux.tmp")):
        ok("kernel byte-identical")
    else:
        bad("kernel differs")
    ob, ol, _ = parse_compat(a)
    nb, nl, nraw = parse_compat(b)
    if (nb, nl) == (DST_BOARD, ol):
        ok("compat %s" % nraw)
    else:
        bad("compat %s" % nraw)

    osq, nsq = os.path.join(a, "squashfs.tmp"), os.path.join(b, "squashfs.tmp")
    so, sn = run(["unsquashfs", "-s", osq]), run(["unsquashfs", "-s", nsq])
    for key in ("Compression", "Block size"):
        lo = [l for l in so.splitlines() if l.startswith(key)]
        ln = [l for l in sn.splitlines() if l.startswith(key)]
        (ok if lo == ln else bad)("squashfs %s: %s" % (key.lower(), ln))

    lo, ln = listing(osq), listing(nsq)
    added = sorted(set(ln) - set(lo))
    removed = sorted(set(lo) - set(ln))
    exp_added = sorted("squashfs-root/" + NEW_FILES[k] for k in NEW_FILES)
    (ok if added == exp_added else bad)("added paths: %s" % [x.split("root/", 1)[1] for x in added])
    (ok if not removed else bad)("removed paths: %d" % len(removed))
    meta_diff = [p for p in lo if p in ln and lo[p] != ln[p]]
    # the one edited text file may change size, nothing else
    ui = "squashfs-root/" + DEVICES_JSON
    if ui in meta_diff and [x for i, x in enumerate(lo[ui]) if i != 2] == \
            [x for i, x in enumerate(ln[ui]) if i != 2]:
        meta_diff.remove(ui)
    (ok if not meta_diff else bad)("owner/mode/size/link/device changes on existing entries: %d %s"
                                   % (len(meta_diff), meta_diff[:5]))
    for p in added:
        mode, owner = ln[p][0], ln[p][1]
        (ok if owner == "0/0" else bad)("%s %s %s" % (p.split("root/", 1)[1], mode, owner))

    import sqxattrs as sx
    xo = json.loads(run([os.path.join(sys.prefix, "bin", "python"), "-I",
                         os.path.join(HERE, "sqxattrs.py"), osq, "--json"]))
    xn = json.loads(run([os.path.join(sys.prefix, "bin", "python"), "-I",
                         os.path.join(HERE, "sqxattrs.py"), nsq, "--json"]))
    key = lambda r: (r["path"], r["name"], r["value_hex"])  # noqa: E731
    (ok if sorted(map(key, xo)) == sorted(map(key, xn)) else bad)(
        "xattrs identical (%d entries)" % len(xn))

    ro, rn = os.path.join(workdir, "root-orig"), os.path.join(workdir, "root-new")
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        list(ex.map(lambda t: run(["fakeroot", "--", "unsquashfs", "-n", "-no-xattrs", "-d", *t]),
                    [(ro, osq), (rn, nsq)]))
    ho, hn = tree_hashes(ro), tree_hashes(rn)
    changed = sorted(p for p in ho if p in hn and ho[p] != hn[p])
    rec = json.load(open(os.path.join(rn, NEW_FILES["record"])))
    patched = {**rec["hal"], **rec["kmod"]}
    exp_changed = sorted(list(patched) + [DEVICES_JSON])
    (ok if changed == exp_changed else bad)("content changes only in patched files: %s"
                                            % changed)
    for rel, ps in patched.items():
        fo = open(os.path.join(ro, rel), "rb").read()
        fn = open(os.path.join(rn, rel), "rb").read()
        diffs = [i for i in range(len(fo)) if fo[i] != fn[i]] if len(fo) == len(fn) else None
        allowed = set()
        for p in ps:
            allowed.update(range(p["off"], p["off"] + 4))
            if fn[p["off"]:p["off"] + 4].hex() != p["new"] or fo[p["off"]:p["off"] + 4].hex() != p["old"]:
                bad("%s @0x%x not %s->%s" % (rel, p["off"], p["old"], p["new"]))
        if diffs is None or not set(diffs) <= allowed:
            bad("%s: bytes differ outside the patch words" % rel)
        else:
            ok("%s: %d bytes changed, all inside %d patch words" % (rel, len(diffs), len(ps)))
    se = open(os.path.join(rn, NEW_FILES["start"])).read()
    (ok if "octeon-ethernet" in se and "mtd" not in se and "upgrade-boot" not in se else bad)(
        "start-e.e220 loads octeon-ethernet and has no bootloader code")
    uo, un = (json.load(open(os.path.join(r, DEVICES_JSON))) for r in (ro, rn))
    (ok if un == {**uo, UI_MODEL: UI_ENTRY} else bad)("web UI device list: only %s added" % UI_MODEL)
    (ok if open(os.path.join(rn, NEW_FILES["led"])).read() == open(LED_SOURCE).read()
     and ln["squashfs-root/" + NEW_FILES["led"]][0] == "-rwxr-xr-x"
     and ln["squashfs-root/" + NEW_FILES["postcfg"]][0] == "-rwxr-xr-x"
     and "usgpro4-led.service" in se else bad)("LED service installed, executable and started by start-e.e220")
    for rel in (NEW_FILES["start"], NEW_FILES["upgrade"], NEW_FILES["postcfg"]):
        r = subprocess.run(["bash", "-n", os.path.join(rn, rel)], capture_output=True, text=True)
        (ok if r.returncode == 0 else bad)("%s: shell syntax %s" % (rel, r.stderr.strip() or "OK"))
    shutil.rmtree(workdir)
    print("RESULT  %s" % ("PASS" if not problems else "FAIL (%d)" % len(problems)))
    return 0 if not problems else 1


def cmd_verify(args):
    wd = os.path.abspath(args.workdir or os.path.join("work", "verify-tmp"))
    return verify(os.path.abspath(args.new), os.path.abspath(args.orig), wd)


# ----------------------------------------------------------------------------- main

def main():
    if len(sys.argv) == 4 and sys.argv[1] == "_modify":
        try:
            cmd_modify(sys.argv[2], sys.argv[3])
        except Refuse as e:
            print("REFUSED: %s" % e, file=sys.stderr)
            return 2
        return 0
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("tar")
    p.add_argument("--workdir", default=None)
    p = sub.add_parser("build")
    p.add_argument("tar")
    p.add_argument("-o", "--output")
    p.add_argument("--workdir")
    p.add_argument("--no-version-suffix", action="store_true")
    p.add_argument("--keep-work", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("new")
    p.add_argument("orig")
    p.add_argument("--workdir")
    args = ap.parse_args()
    try:
        return {"inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except Refuse as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
