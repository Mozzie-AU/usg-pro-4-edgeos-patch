#!/usr/bin/env python3
"""Annotating disassembler for MIPS64 big-endian kernel modules (.ko, relocatable, n64).

Read-only static analysis. Relocations name every symbol, string and call target.
  .venv/bin/python -I scripts/kodis.py <file.ko> syms [filter]
  .venv/bin/python -I scripts/kodis.py <file.ko> dis <function>...
  .venv/bin/python -I scripts/kodis.py <file.ko> data <object>...
"""
import struct
import sys

import capstone
from elftools.elf.elffile import ELFFile


class Ko:
    def __init__(self, path):
        self.e = ELFFile(open(path, "rb"))
        self.secs = list(self.e.iter_sections())
        self.symtab = self.e.get_section_by_name(".symtab")
        self.syms = list(self.symtab.iter_symbols())
        self.rel = {}
        for s in self.secs:
            if s["sh_type"] != "SHT_RELA":
                continue
            d, t = s.data(), self.rel.setdefault(s["sh_info"], {})
            for o in range(0, len(d), 24):
                # MIPS64 r_info: sym(32) ssym(8) type3(8) type2(8) type(8)
                off, sym, _ss, _t3, _t2, typ, add = struct.unpack(">QIBBBBq", d[o:o + 24])
                t[off] = (sym, typ, add)

    def target(self, r):
        sym, typ, add = r
        s = self.syms[sym]
        name, shn = s.name, s["st_shndx"]
        if isinstance(shn, int):
            sec = self.secs[shn]
            a = s["st_value"] + add
            if ".str" in sec.name:
                b = sec.data()[a:a + 100].split(b"\0")[0]
                return '"%s"' % b.decode("latin1").replace("\n", "\\n")
            if not name:
                for q in self.syms:
                    if q["st_shndx"] == shn and q.name and q["st_info"]["type"] != "STT_SECTION" \
                            and q["st_value"] <= a < q["st_value"] + max(q["st_size"], 1):
                        d = a - q["st_value"]
                        return q.name + ("+0x%x" % d if d else "")
                return "%s+0x%x" % (sec.name, a)
        return name + ("+0x%x" % add if add else "")

    def find(self, name):
        for s in self.syms:
            if s.name == name and isinstance(s["st_shndx"], int):
                return s
        raise SystemExit("no defined symbol " + name)

    def dis(self, name):
        s = self.find(name)
        sec = self.secs[s["st_shndx"]]
        a, n = s["st_value"], s["st_size"]
        md = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS64 | capstone.CS_MODE_BIG_ENDIAN)
        md.skipdata = True
        rel = self.rel.get(s["st_shndx"], {})
        print("== %s  %s+0x%x size 0x%x file 0x%x" % (name, sec.name, a, n, sec["sh_offset"] + a))
        for i in md.disasm(sec.data()[a:a + n], a):
            r = rel.get(i.address)
            print("%06x: %s %-8s %-26s %s" % (i.address, i.bytes.hex(), i.mnemonic, i.op_str,
                                             "; " + self.target(r) if r else ""))

    def data(self, name):
        s = self.find(name)
        sec = self.secs[s["st_shndx"]]
        a, n = s["st_value"], s["st_size"]
        rel = self.rel.get(s["st_shndx"], {})
        b = sec.data()[a:a + n]
        print("== %s  %s+0x%x size 0x%x file 0x%x" % (name, sec.name, a, n, sec["sh_offset"] + a))
        for o in range(0, n, 8):
            r = rel.get(a + o)
            print("  +%03x %s %s" % (o, b[o:o + 8].hex(), "-> " + self.target(r) if r else ""))


if __name__ == "__main__":
    k = Ko(sys.argv[1])
    if sys.argv[2] == "syms":
        f = sys.argv[3] if len(sys.argv) > 3 else ""
        for s in k.syms:
            if s.name and f in s.name:
                print("%08x %6x %-12s %-10s %s" % (s["st_value"], s["st_size"], s["st_info"]["type"], s["st_shndx"], s.name))
    else:
        for n in sys.argv[3:]:
            getattr(k, sys.argv[2])(n)
