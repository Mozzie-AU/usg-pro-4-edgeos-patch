#!/usr/bin/env python3
"""Find flattened device trees (FDT) embedded in a binary and print them as text.

Read-only: parses the bytes of the given file, executes nothing from it.
Usage: python3 -I dtb_dump.py <binary> [outdir]
Writes each DTB as <outdir>/dtb_<offset>.dtb and .dts-like text.
"""
import os
import struct
import sys

MAGIC = b"\xd0\x0d\xfe\xed"


def printable(b):
    if not b:
        return False
    if b[-1] != 0:
        return False
    parts = b[:-1].split(b"\0")
    return all(p and all(32 <= c < 127 for c in p) for p in parts)


def fmt_prop(val):
    if printable(val):
        return " ".join('"%s"' % p.decode() for p in val[:-1].split(b"\0"))
    if len(val) % 4 == 0 and val:
        cells = struct.unpack(">%dI" % (len(val) // 4), val)
        return "<" + " ".join("0x%x" % c for c in cells) + ">"
    return "[" + val.hex() + "]"


def dump(blob):
    (magic, totalsize, off_struct, off_strings, _off_rsv, version, _lc,
     _boot_cpu, size_strings, size_struct) = struct.unpack(">10I", blob[:40])
    strings = blob[off_strings:off_strings + size_strings]
    p = off_struct
    end = off_struct + size_struct
    depth = 0
    out = []
    while p < end:
        tok = struct.unpack(">I", blob[p:p + 4])[0]
        p += 4
        if tok == 1:  # BEGIN_NODE
            e = blob.index(b"\0", p)
            name = blob[p:e].decode(errors="replace") or "/"
            p = (e + 4) & ~3
            out.append("  " * depth + name + " {")
            depth += 1
        elif tok == 2:  # END_NODE
            depth -= 1
            out.append("  " * depth + "};")
        elif tok == 3:  # PROP
            ln, nameoff = struct.unpack(">II", blob[p:p + 8])
            p += 8
            val = blob[p:p + ln]
            p = (p + ln + 3) & ~3
            pname = strings[nameoff:strings.index(b"\0", nameoff)].decode()
            out.append("  " * depth + "%s = %s;" % (pname, fmt_prop(val)))
        elif tok == 4:  # NOP
            continue
        elif tok == 9:  # END
            break
        else:
            out.append("!! bad token 0x%x at %d" % (tok, p - 4))
            break
    return "\n".join(out)


def main():
    path = sys.argv[1]
    outdir = sys.argv[2] if len(sys.argv) > 2 else None
    data = open(path, "rb").read()
    i = 0
    while True:
        i = data.find(MAGIC, i)
        if i < 0:
            break
        try:
            totalsize, off_struct = struct.unpack(">II", data[i + 4:i + 12])
            if not (64 < totalsize < 4 << 20) or off_struct >= totalsize:
                raise ValueError
            blob = data[i:i + totalsize]
            text = dump(blob)
        except Exception:
            i += 4
            continue
        print("### DTB at offset 0x%x size %d" % (i, totalsize))
        if outdir:
            os.makedirs(outdir, exist_ok=True)
            base = os.path.join(outdir, "dtb_%08x" % i)
            open(base + ".dtb", "wb").write(blob)
            open(base + ".txt", "w").write(text + "\n")
        else:
            print(text)
        i += totalsize


if __name__ == "__main__":
    main()
