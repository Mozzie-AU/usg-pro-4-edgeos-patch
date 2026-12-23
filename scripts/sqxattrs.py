#!/usr/bin/env python3
"""List extended attributes (xattrs) stored in a squashfs 4.0 image, per path.

Read-only. Needed because unsquashfs 4.6.1 cannot list xattrs (its -pf export aborts on
them) and a non-root user cannot extract security.* xattrs to read them back.

Run with the project venv:  .venv/bin/python -I scripts/sqxattrs.py <image> [--json]
Output: one line per xattr:  <path>\t<name>\t<value as hex>

Format reference: squashfs-tools squashfs_fs.h / read_xattrs.c.
"""
import json
import lzma
import struct
import sys
import zlib

from PySquashfsImage import SquashFsImage

PREFIX = {0: "user.", 1: "trusted.", 2: "security."}
XATTR_VALUE_OOL = 0x100
META = 8192


def _decompress(comp_id, data):
    if comp_id == 4:  # xz
        return lzma.decompress(data, format=lzma.FORMAT_XZ)
    if comp_id == 1:  # gzip/zlib
        return zlib.decompress(data)
    if comp_id == 2:  # lzma (legacy)
        return lzma.decompress(data, format=lzma.FORMAT_ALONE)
    raise ValueError("unsupported compressor id %d" % comp_id)


class XattrReader:
    def __init__(self, path):
        self.fd = open(path, "rb")
        sb = self.fd.read(96)
        (self.magic, _inodes, _mkfs, _bs, _frags, self.comp, _blog, _flags, _ids, _maj,
         _min, _root, _bytes, _idt, self.xattr_id_table_start) = struct.unpack(
            "<IIIIIHHHHHHQQQQ", sb[:64])
        self.cache = {}

    def meta_block(self, pos):
        """Return (data, next_pos) for the metadata block at absolute pos."""
        if pos in self.cache:
            return self.cache[pos]
        self.fd.seek(pos)
        hdr = struct.unpack("<H", self.fd.read(2))[0]
        ln = hdr & 0x7FFF
        raw = self.fd.read(ln)
        data = raw if hdr & 0x8000 else _decompress(self.comp, raw)
        self.cache[pos] = (data, pos + 2 + ln)
        return self.cache[pos]

    def load(self):
        if self.xattr_id_table_start == 0xFFFFFFFFFFFFFFFF:
            self.ids = []
            return
        self.fd.seek(self.xattr_id_table_start)
        self.xattr_table_start, n_ids, _unused = struct.unpack("<QII", self.fd.read(16))
        n_blocks = (n_ids * 16 + META - 1) // META
        index = struct.unpack("<%dQ" % n_blocks, self.fd.read(8 * n_blocks))
        raw = b""
        for pos in index:
            raw += self.meta_block(pos)[0]
        self.ids = [struct.unpack_from("<QII", raw, i * 16) for i in range(n_ids)]

    def entries(self, idx):
        ref, count, _size = self.ids[idx]
        cur = _Cursor(self, self.xattr_table_start + (ref >> 16), ref & 0xFFFF)
        out = []
        for _ in range(count):
            typ, nsize = struct.unpack("<HH", cur.read(4))
            name = PREFIX.get(typ & 0xFF, "?.") + cur.read(nsize).decode()
            vsize = struct.unpack("<I", cur.read(4))[0]
            val = cur.read(vsize)
            if typ & XATTR_VALUE_OOL:
                vref = struct.unpack("<Q", val)[0]
                vc = _Cursor(self, self.xattr_table_start + (vref >> 16), vref & 0xFFFF)
                vlen = struct.unpack("<I", vc.read(4))[0]
                val = vc.read(vlen)
            out.append((name, val))
        return out


class _Cursor:
    """Sequential reader over a squashfs metadata stream; fetches blocks only as needed."""

    def __init__(self, rd, pos, offset):
        self.rd, self.pos, self.off = rd, pos, offset

    def read(self, n):
        out = b""
        while len(out) < n:
            data, nxt = self.rd.meta_block(self.pos)
            take = data[self.off:self.off + (n - len(out))]
            out += take
            self.off += len(take)
            if self.off >= len(data):
                self.pos, self.off = nxt, 0
        return out


def walk(img):
    for f in img:
        yield f


def main():
    path = sys.argv[1]
    rd = XattrReader(path)
    rd.load()
    img = SquashFsImage.from_file(path)
    rows = []
    for f in img:
        x = f.xattr
        if x is None or x == 0xFFFFFFFF:
            continue
        rel = f.path.lstrip("/")
        for name, val in rd.entries(x):
            rows.append({"path": rel, "name": name, "value_hex": val.hex()})
    img.close()
    if "--json" in sys.argv:
        print(json.dumps(rows, indent=1))
    else:
        for r in rows:
            print("%s\t%s\t%s" % (r["path"], r["name"], r["value_hex"]))
    print("# %d xattr ids in table, %d path entries" % (len(rd.ids), len(rows)),
          file=sys.stderr)


if __name__ == "__main__":
    main()
