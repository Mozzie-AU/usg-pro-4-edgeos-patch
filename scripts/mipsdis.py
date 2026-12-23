#!/usr/bin/env python3
"""Annotating disassembler for stripped MIPS32 big-endian PIC ELF binaries (o32 ABI).

Read-only static analysis: parses and disassembles the file, never runs it.
Run with the project venv:  .venv/bin/python -I scripts/mipsdis.py <elf> <command> [args]

Resolves $gp-relative GOT loads to imported function names, .rodata strings and code
addresses, so string cross-references and call targets can be followed without symbols.

Commands:
  xref <text>            instructions whose resolved value points at a string containing <text>
  xaddr <hex>            instructions whose resolved value equals <hex>
  dis <hex> [count]      annotated disassembly from address (default 120 instructions)
  func <hex>             disassemble from <hex> until `jr $ra` + delay slot (max 2000)
  str <hex>              print the C string at address
  callers <hex>          instructions that load <hex> as a code pointer / call it
"""
import struct
import sys

import capstone
from elftools.elf.elffile import ELFFile
from elftools.elf.dynamic import DynamicSection


class Bin:
    def __init__(self, path):
        self.f = ELFFile(open(path, "rb"))
        self.segs = []
        for seg in self.f.iter_segments():
            if seg["p_type"] == "PT_LOAD":
                self.segs.append((seg["p_vaddr"], seg["p_filesz"], seg.data()))
        dyn = next(s for s in self.f.iter_sections() if isinstance(s, DynamicSection))
        tags = {t.entry.d_tag: t.entry.d_val for t in dyn.iter_tags()}
        self.got_addr = tags["DT_PLTGOT"]
        self.local_gotno = tags["DT_MIPS_LOCAL_GOTNO"]
        self.gotsym = tags["DT_MIPS_GOTSYM"]
        self.gp = self.got_addr + 0x7FF0
        dynsym = self.f.get_section_by_name(".dynsym")
        self.syms = list(dynsym.iter_symbols())
        self.text = self.f.get_section_by_name(".text")
        self.tlo = self.text["sh_addr"]
        self.thi = self.tlo + self.text["sh_size"]
        ro = self.f.get_section_by_name(".rodata")
        self.rlo, self.rhi = ro["sh_addr"], ro["sh_addr"] + ro["sh_size"]
        self.md = capstone.Cs(capstone.CS_ARCH_MIPS,
                              capstone.CS_MODE_MIPS32 | capstone.CS_MODE_BIG_ENDIAN)
        self.md.detail = True
        self.md.skipdata = True
        self.insns = list(self.md.disasm(self.text.data(), self.tlo))
        self.idx = {i.address: n for n, i in enumerate(self.insns)}
        # name defined dynsyms by address too (rarely present)
        self.addr_name = {s["st_value"]: s.name for s in self.syms
                          if s.name and s["st_shndx"] != "SHN_UNDEF" and s["st_value"]}

    def read(self, addr, n):
        for va, sz, data in self.segs:
            if va <= addr < va + sz:
                return data[addr - va: addr - va + n]
        return None

    def u32(self, addr):
        b = self.read(addr, 4)
        return struct.unpack(">I", b)[0] if b and len(b) == 4 else None

    def cstr(self, addr, maxlen=200):
        b = self.read(addr, maxlen)
        if not b:
            return None
        e = b.find(b"\0")
        if e <= 0:
            return None
        s = b[:e]
        if all(32 <= c < 127 or c in (9, 10) for c in s):
            return s.decode()
        return None

    def got_entry(self, gp_off):
        """Return (kind, value) for the GOT slot at gp+gp_off."""
        addr = self.gp + gp_off
        n = (addr - self.got_addr) // 4
        if n < 0:
            return None
        if n >= self.local_gotno:
            si = self.gotsym + (n - self.local_gotno)
            if si < len(self.syms):
                return ("sym", self.syms[si].name or "?sym%d" % si)
            return None
        return ("local", self.u32(addr))

    def describe(self, val):
        if val is None:
            return ""
        if self.rlo <= val < self.rhi:
            s = self.cstr(val)
            if s is not None:
                return '"%s"' % s.replace("\n", "\\n")[:80]
            return "rodata+0x%x" % (val - self.rlo)
        if self.tlo <= val < self.thi:
            return "code:0x%x%s" % (val, " <%s>" % self.addr_name[val] if val in self.addr_name else "")
        return ""

    def annotate(self):
        """Linear pass tracking register constants within straight-line code."""
        regs = {}
        out = {}
        for ins in self.insns:
            m = ins.mnemonic
            if m == ".byte":
                out[ins.address] = ("", None)
                regs = {}
                continue
            ops = ins.operands
            note = ""
            val = None
            dst = None
            try:
                if m == "lw" and len(ops) == 2 and ops[1].type == capstone.mips.MIPS_OP_MEM:
                    base = ins.reg_name(ops[1].mem.base)
                    dst = ins.reg_name(ops[0].reg)
                    if base == "gp":
                        g = self.got_entry(ops[1].mem.disp)
                        if g and g[0] == "sym":
                            val = ("sym", g[1])
                            note = "-> %s" % g[1]
                        elif g:
                            val = ("num", g[1])
                            note = self.describe(g[1]) or ("got 0x%x" % g[1] if g[1] is not None else "")
                elif m in ("addiu", "addi") and len(ops) == 3:
                    dst = ins.reg_name(ops[0].reg)
                    src = ins.reg_name(ops[1].reg)
                    if src in regs and regs[src][0] == "num":
                        val = ("num", (regs[src][1] + ops[2].imm) & 0xFFFFFFFF)
                        note = self.describe(val[1])
                    elif src == "zero":
                        val = ("num", ops[2].imm & 0xFFFFFFFF)
                elif m == "lui":
                    dst = ins.reg_name(ops[0].reg)
                    val = ("num", (ops[1].imm << 16) & 0xFFFFFFFF)
                elif m == "ori" and len(ops) == 3:
                    dst = ins.reg_name(ops[0].reg)
                    src = ins.reg_name(ops[1].reg)
                    if src in regs and regs[src][0] == "num":
                        val = ("num", regs[src][1] | ops[2].imm)
                    elif src == "zero":
                        val = ("num", ops[2].imm)
                    if val:
                        note = self.describe(val[1]) or ("= %d" % val[1])
                elif m in ("move",) and len(ops) == 2:
                    dst = ins.reg_name(ops[0].reg)
                    src = ins.reg_name(ops[1].reg)
                    if src in regs:
                        val = regs[src]
                elif m in ("jalr", "jr") and ops:
                    r = ins.reg_name(ops[-1].reg)
                    if r in regs:
                        v = regs[r]
                        note = "CALL %s" % (v[1] if v[0] == "sym" else self.describe(v[1]))
                elif m in ("bal", "jal"):
                    note = "CALL " + self.describe(ops[0].imm)
                else:
                    if ops and ops[0].type == capstone.mips.MIPS_OP_REG and m not in (
                            "sw", "sb", "sh", "beq", "bne", "beqz", "bnez", "blez", "bgtz",
                            "bltz", "bgez", "b", "jr", "jalr", "mult", "multu", "div", "divu",
                            "mtlo", "mthi", "teq"):
                        dst = ins.reg_name(ops[0].reg)
            except Exception:
                pass
            if dst:
                if val is not None:
                    regs[dst] = val
                else:
                    regs.pop(dst, None)
            out[ins.address] = (note, val)
            # function boundaries: reset after jr ra delay slot is approximated by prologue
            if m == "lui" and ops and ins.reg_name(ops[0].reg) == "gp":
                regs = {}
        self.notes = out

    def line(self, ins):
        note = self.notes.get(ins.address, ("", None))[0]
        return "%08x: %-8s %-28s %s" % (ins.address, ins.mnemonic, ins.op_str,
                                        ("; " + note) if note else "")


def main():
    b = Bin(sys.argv[1])
    b.annotate()
    cmd = sys.argv[2]
    if cmd == "xref":
        t = sys.argv[3]
        for ins in b.insns:
            note, val = b.notes[ins.address]
            if val and val[0] == "num" and b.rlo <= val[1] < b.rhi:
                s = b.cstr(val[1])
                if s and t in s:
                    print(b.line(ins))
    elif cmd == "xaddr":
        a = int(sys.argv[3], 16)
        for ins in b.insns:
            note, val = b.notes[ins.address]
            if val and val[0] == "num" and val[1] == a:
                print(b.line(ins))
    elif cmd == "callers":
        a = int(sys.argv[3], 16)
        for ins in b.insns:
            note, val = b.notes[ins.address]
            if (val and val[0] == "num" and val[1] == a) or ("code:0x%x" % a) in note:
                print(b.line(ins))
    elif cmd in ("dis", "func"):
        a = int(sys.argv[3], 16)
        n = int(sys.argv[4]) if len(sys.argv) > 4 else (2000 if cmd == "func" else 120)
        i = b.idx[a]
        stop = None
        for ins in b.insns[i:i + n]:
            print(b.line(ins))
            if stop is not None:
                break
            if cmd == "func" and ins.mnemonic == "jr" and ins.op_str == "$ra":
                stop = True
    elif cmd == "str":
        print(b.cstr(int(sys.argv[3], 16), 400))


if __name__ == "__main__":
    main()
