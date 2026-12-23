#!/usr/bin/env python3
"""Count big-endian MIPS I-type instructions whose 16-bit immediate falls in a range.

Crude, read-only heuristic (no disassembler available): scans every 4-byte
aligned word of the given files' bytes and reports immediates for common
compare/load-constant opcodes. Executes nothing from the scanned files.
Usage: python3 -I mips_imm_scan.py LO HI file...
"""
import collections
import struct
import sys

OPS = {0x08: "addi", 0x09: "addiu", 0x0a: "slti", 0x0b: "sltiu",
       0x0d: "ori", 0x18: "daddi", 0x19: "daddiu"}


def main():
    lo, hi = int(sys.argv[1], 0), int(sys.argv[2], 0)
    for path in sys.argv[3:]:
        data = open(path, "rb").read()
        hits = collections.Counter()
        for off in range(0, len(data) - 3, 4):
            w = struct.unpack_from(">I", data, off)[0]
            op = w >> 26
            imm = w & 0xFFFF
            if op in OPS and lo <= imm <= hi:
                hits[(imm, OPS[op])] += 1
        print("== %s" % path)
        for (imm, name), n in sorted(hits.items()):
            print("   %5d (0x%04x) %-7s x%d" % (imm, imm, name, n))


if __name__ == "__main__":
    main()
