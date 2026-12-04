#!/usr/bin/env python3
"""Master Volume in Global Settings > Ins/Outs (Part E1): the App model's masterVolume, shown in %, saved, restored.

The HX Effects has the HX Stomp's App-model parameter masterVolume (HelixFx_App slot 46, linear 0..1, default 1.0),
reached as global parameter 157 (0x9d); it reaches the output (HANDOVER item 18). Stock, nothing shows it and three
writers force it to full volume. This tool, on a verified image:

Global Settings item (./src/app/fsGlobalsView.c; tables of 36 items, 4 bytes each):
  0x280a3ba0   item 1 (hidden "Input / Pad", shown on no page): its global id 0x1f -> 0x9d
  0x280a3c68   its labels -> "Master" / "Volume" (two-line, as the item's label style already is)
  0x280a3da8   its ring maximum 1 -> 10: the ring of a float item is drawn from value x 10 (0x28088030)
  0x280a3c34   Ins/Outs row 2, second place (after Send/Retrn2, empty stock): item 0 -> 1
Turning the knob is the firmware's own code: a 0..1 float with no display type steps by 0.01 (0x280f6604), so 1 %
steps, 0..100. Pressing the knob resets it to the default, 100 %.

Four hooks, each one instruction (4 bytes) replaced by a call into a new Entry 0 segment at SEG_VA (code + one data
word, the stash), in SDRAM the running unit never touches (read over the memory window: power-up noise):
  0x280a7558   value text (0x280a7544): stock, ids above 0x87 are an error; now 157 shows "NN%" (round(value x 100))
  0x280e94c0   the setter (0x280e9234) skipped the save flag for 157; now it saves 157 when the change comes from
               the Global Settings knob (source 1) and still skips it for the start-up writes (sources 0 and 8)
  0x280c74ac   start-up restore of the DSP globals (0x280c744c): stock gave 157 a fixed 1.0; now the saved value if
               it is a float from 0.01 to 1.0, else 1.0 (missing, corrupt or 0: full volume, never silence), kept in
               the stash too
  0x280a6ae8   end of start-up (0x280a6914): stock unmuted to 1.0; now to the stash. The start-up mute (0.0 at
               0x280a693c) is unchanged.
The value is saved in the DSP globals file with the other 150..164 globals (a MessagePack array, 0x280c6fcc kind 2),
which stock already writes 157 into whenever another of them changes.

usage: .venv/bin/python tools/mastervol_patch.py BASE.hxf
Writes build/<base>_MasterVol.hxf and checks it: Entry 0 differs from the base only at the listed words, its header
and the appended segment; every other entry is identical; the sites hold the stock code before; each hook is run in
an ARM emulator (unicorn) on all 101 steps and the edge cases; every archive checksum holds (tools/l6ia_verify.py).
"""
import hashlib
import os
import struct
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import capstone  # noqa: E402
import l6ia  # noqa: E402
import patch_amp as pa  # noqa: E402
from amps_group import add_segment  # noqa: E402
from thumb1 import Asm, bl_bytes  # noqa: E402

STOCK = os.path.join(ROOT, 'firmware', 'HX_Effects_v3.80.0_0xd97239907.hxf')
SEG_VA = 0x29040000              # the amps build's segment is at 0x29000000 (0x53ac bytes)
ONE, FLOOR = 0x3F800000, 0x3C23D70A          # 1.0f and 0.01f (one knob step)
GLOBAL_ID = 0x9D

FMT_SITE, FMT_STOCK, FMT_ERR = 0x280A7558, bytes.fromhex('00f28a80'), 0x280A7670     # bhi.w 0x280a7670
SAVE_SITE, SAVE_STOCK = 0x280E94C0, bytes.fromhex('9d2d02d0')                         # cmp r5, #0x9d; beq 0x280e94ca
REST_SITE, REST_STOCK = 0x280C74AC, bytes.fromhex('cdf80490')                         # str.w sb, [sp, #4]
UNMUTE_SITE, UNMUTE_STOCK = 0x280A6AE8, bytes.fromhex('4ff07e53')                     # mov.w r3, #0x3f800000
ITEM, ITEM_STOCK = 0x280A3BA0, 0x0001001F
LABELS, LABELS_STOCK = 0x280A3C68, (0x2811129C, 0x280A3950)                          # "Input", "Pad"
RING_MAX, LIST_SLOT = 0x280A3DA8, 0x280A3C34
LABEL_TEXT = (b'Master', b'Volume')


def segment():
    """(bytes, {name: address}) of the new segment."""
    a = Asm(SEG_VA)
    a.word('stash', ONE)

    # value text: called from 0x280a7558 with the flags of `cmp r0, #0x87` (r0 id, r1 -> {type, value}, ip buffer,
    # r2 its length, at most 0x14); the formatter has pushed {r4, lr} and taken 0x10 of stack.
    a.label('fmt')
    a.bcc('ls', 'fmt_stock')                 # ids up to 0x87: back to the stock table jump
    a.cmp_i(0, GLOBAL_ID)
    a.bcc('ne', 'fmt_err')
    a.ldr(3, 1, 4)                            # r3 = the value's bits
    a.mov(1, 12)                              # r1 = buffer
    a.cmp_i(2, 5)
    a.bcc('lo', 'fmt_end')                    # no room for "100%": leave it
    a.movs_i(0, 0)
    a.lsrs_i(4, 3, 31)
    a.bcc('ne', 'fmt_digits')                 # negative: 0
    a.lsrs_i(4, 3, 23)                        # r4 = exponent
    a.movs_i(0, 100)
    a.cmp_i(4, 127)
    a.bcc('hs', 'fmt_digits')                 # 1.0 and above (and NaN, inf): 100
    a.movs_i(0, 150)
    a.subs_r(0, 0, 4)                         # r0 = shift = 150 - exponent (24..150)
    a.lsls_i(3, 3, 9)
    a.lsrs_i(3, 3, 9)                         # mantissa
    a.movs_i(4, 1)
    a.lsls_i(4, 4, 23)
    a.orrs(3, 4)                              # | implicit 1
    a.movs_i(4, 100)
    a.muls(3, 4)                              # m x 100 < 2^31
    a.subs_i(0, 1)
    a.movs_i(4, 1)
    a.lsls_r(4, 0)                            # half = 1 << (shift - 1)
    a.adds_i(0, 1)
    a.adds_r(3, 3, 4)
    a.lsrs_r(3, 0)                            # round(value x 100): a shift of 32 or more gives 0
    a.movs_r(0, 3)
    a.label('fmt_digits')                     # r0 = 0..100, r1 = buffer
    a.cmp_i(0, 100)
    a.bcc('lo', 'fmt_tens')
    a.movs_i(3, ord('1'))
    a.strb(3, 1, 0)
    a.movs_i(3, ord('0'))
    a.strb(3, 1, 1)
    a.strb(3, 1, 2)
    a.adds_i(1, 3)
    a.b('fmt_pct')
    a.label('fmt_tens')
    a.movs_i(3, 0)
    a.label('fmt_tens_loop')
    a.cmp_i(0, 10)
    a.bcc('lo', 'fmt_units')
    a.subs_i(0, 10)
    a.adds_i(3, 1)
    a.b('fmt_tens_loop')
    a.label('fmt_units')
    a.cmp_i(3, 0)
    a.bcc('eq', 'fmt_one')
    a.adds_i(3, ord('0'))
    a.strb(3, 1, 0)
    a.adds_i(1, 1)
    a.label('fmt_one')
    a.adds_i(0, ord('0'))
    a.strb(0, 1, 0)
    a.adds_i(1, 1)
    a.label('fmt_pct')
    a.movs_i(3, ord('%'))
    a.strb(3, 1, 0)
    a.adds_i(1, 1)
    a.label('fmt_end')
    a.movs_i(3, 0)
    a.strb(3, 1, 0)
    a.movs_i(0, 0)                            # return 0 from the formatter itself
    a.add_sp(0x10)
    a.pop(4, 'pc')
    a.label('fmt_stock')
    a.bx(14)
    a.label('fmt_err')
    a.ldr_lit(3, 'fmt_err_addr')
    a.bx(3)

    # save flag: called from 0x280e94c0 (r5 id, r7 source); returning normally sets the flag (0x280e94c4),
    # returning 6 bytes on skips it (0x280e94ca), as stock did for every write of 157.
    a.label('save')
    a.cmp_i(5, GLOBAL_ID)
    a.bcc('ne', 'save_flag')
    a.cmp_i(7, 1)
    a.bcc('eq', 'save_flag')                  # the Global Settings knob: save it
    a.push(0)
    a.mov(0, 14)
    a.adds_i(0, 6)
    a.mov(14, 0)
    a.pop(0)
    a.label('save_flag')
    a.bx(14)

    # restore: called from 0x280c74ac instead of `str.w sb, [sp, #4]` (r0..r3 the setter's arguments, kept);
    # the caller's [sp] holds {type, value} of 157 as loaded.
    a.label('restore')
    a.push(0, 1, 4, 'lr')                     # the caller's sp is now sp + 16
    a.ldr_sp(0, 20)
    a.mov(1, 13)
    a.ldrb(4, 1, 16)
    a.cmp_i(4, 3)
    a.bcc('ne', 'rest_full')                  # not a float
    a.ldr_lit(1, 'floor')
    a.cmp_r(0, 1)
    a.bcc('lo', 'rest_full')                  # below 1 % (0, or tiny)
    a.ldr_lit(1, 'one')
    a.cmp_r(0, 1)
    a.bcc('ls', 'rest_keep')                  # up to 1.0 (negatives and NaN are above as unsigned)
    a.label('rest_full')
    a.ldr_lit(0, 'one')
    a.label('rest_keep')
    a.str_sp(0, 20)
    a.mov(1, 13)
    a.movs_i(4, 3)
    a.strb(4, 1, 16)
    a.ldr_lit(1, 'stash_addr')
    a.str(0, 1, 0)
    a.pop(0, 1, 4, 'pc')

    # unmute: called from 0x280a6ae8 instead of `mov.w r3, #0x3f800000`
    a.label('unmute')
    a.ldr_lit(3, 'stash_addr')
    a.ldr(3, 3, 0)
    a.bx(14)

    a.align4()
    a.word('fmt_err_addr', FMT_ERR | 1)
    a.word('floor', FLOOR)
    a.word('one', ONE)
    a.word('stash_addr', SEG_VA)
    a.label('master')
    a.data(LABEL_TEXT[0] + b'\0')
    a.label('volume')
    a.data(LABEL_TEXT[1] + b'\0')
    a.align4()
    return a.bytes(), dict(a.labels)


def changes(e0):
    """[(address, stock bytes, new bytes, what)] for Entry 0, and the segment."""
    seg, lab = segment()
    u32 = lambda v: struct.pack('<I', v)                                 # noqa: E731
    ch = [(FMT_SITE, FMT_STOCK, bl_bytes(FMT_SITE, lab['fmt']), 'value text: call the formatter hook'),
          (SAVE_SITE, SAVE_STOCK, bl_bytes(SAVE_SITE, lab['save']), 'setter: save 157 when the knob changes it'),
          (REST_SITE, REST_STOCK, bl_bytes(REST_SITE, lab['restore']), 'start-up restore: the saved value, checked'),
          (UNMUTE_SITE, UNMUTE_STOCK, bl_bytes(UNMUTE_SITE, lab['unmute']), 'end of start-up: unmute to the saved value'),
          (ITEM, u32(ITEM_STOCK), u32(ITEM_STOCK & 0xFFFF0000 | GLOBAL_ID), 'item 1: global id 0x9d'),
          (LABELS, u32(LABELS_STOCK[0]) + u32(LABELS_STOCK[1]), u32(lab['master']) + u32(lab['volume']),
           'item 1: labels "Master" / "Volume"'),
          (RING_MAX, u32(1), u32(10), 'item 1: ring maximum 10 (a float ring reads value x 10)'),
          (LIST_SLOT, b'\0', b'\1', 'Ins/Outs row 2, second place: item 1')]
    return ch, seg, lab


def patch_e0(e0):
    e0 = bytearray(e0)
    segs = pa._parse_e0_segments_any(e0)
    ch, seg, lab = changes(e0)
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(segs, va, len(old))
        if bytes(e0[o:o + len(old)]) != old:
            sys.exit(f'mastervol_patch: unexpected bytes at {va:#x} ({what}): {bytes(e0[o:o + len(old)]).hex()}')
        e0[o:o + len(new)] = new
    return add_segment(bytes(e0), SEG_VA, seg), ch, seg, lab


# ---- checks --------------------------------------------------------------------------------------------------------

def emulate(seg, lab):
    """Run the hooks on an emulated Cortex-M (unicorn): [(ok, message)]."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R7, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR,
                                   UC_ARM_REG_PC)
    H, STACK, BUF, REC = SEG_VA + 0x8000, 0x80000, 0x60000, 0x61000     # the harness within reach of a bl
    END = H + 0x800
    out = []

    def machine():
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(SEG_VA, 0x10000)
        mu.mem_write(SEG_VA, seg)
        mu.mem_map(0, 0x100000)
        mu.mem_map(FMT_ERR & ~0xFFF, 0x1000)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        return mu

    def harness(build):
        a = Asm(H)
        build(a)
        a.label('end')
        return a

    # value text
    def fmt_run(gid, bits, length=8):
        mu = machine()
        a = harness(lambda a: (a.push(4, 'lr'), a.sub_sp(0x10), a.cmp_i(0, 0x87),
                               a.bl(lab['fmt']), a.movs_i(0, 0x55), a.add_sp(0x10), a.pop(4, 'pc')))
        mu.mem_write(H, a.bytes())
        mu.hook_add(UC_HOOK_CODE, lambda uc, addr, size, d: uc.emu_stop(), begin=FMT_ERR, end=FMT_ERR)
        mu.mem_write(REC, struct.pack('<BxxxI', 3, bits))
        mu.mem_write(BUF, b'\xee' * 16)
        mu.reg_write(UC_ARM_REG_R0, gid)
        mu.reg_write(UC_ARM_REG_R1, REC)
        mu.reg_write(UC_ARM_REG_R2, length)
        mu.reg_write(UC_ARM_REG_R12, BUF)
        mu.reg_write(UC_ARM_REG_R4, 0x4444)
        mu.reg_write(UC_ARM_REG_LR, END | 1)
        mu.emu_start(H | 1, END, count=2000)
        return (mu.reg_read(UC_ARM_REG_PC), mu.reg_read(UC_ARM_REG_R0), bytes(mu.mem_read(BUF, 16)).split(b'\0')[0],
                mu.reg_read(UC_ARM_REG_R4), mu.reg_read(UC_ARM_REG_SP))

    f32 = lambda x: struct.unpack('<I', struct.pack('<f', x))[0]          # noqa: E731
    bad = []
    v = 0.0
    for k in range(101):
        for x in (k / 100, v):                    # exact, and the knob's float steps added up from 0
            pc, r0, txt, r4, sp = fmt_run(GLOBAL_ID, f32(x))
            if (pc, r0, txt, r4, sp) != (END, 0, f'{k}%'.encode(), 0x4444, STACK):
                bad.append((k, x, txt))
        v = struct.unpack('<f', struct.pack('<f', v + 0.01))[0] if k < 99 else 1.0
    out.append((not bad, f'value text: all 101 steps read 0% .. 100% (exact and added-up floats){bad[:3] if bad else ""}'))
    edge = {f32(-0.5): b'0%', 0x80000000: b'0%', f32(1e-9): b'0%', f32(0.0049): b'0%', f32(0.0051): b'1%',
            f32(0.994): b'99%', f32(0.996): b'100%', f32(1.5): b'100%', 0x7FC00000: b'100%', 0x7F800000: b'100%'}
    res = {b: fmt_run(GLOBAL_ID, b)[2] for b in edge}
    out.append((res == edge, 'value text: negatives, tiny, rounding at .5 %, above 1, NaN and inf: ' +
                ', '.join(t.decode() for t in res.values())))
    pc, r0, txt, r4, sp = fmt_run(GLOBAL_ID, ONE, length=4)
    out.append((pc == END and txt == b'', 'value text: a buffer under 5 bytes gets an empty string'))
    ok = all(fmt_run(g, ONE)[:2] == (END, 0x55) for g in (0, 0x1F, 0x51, 0x87))
    out.append((ok, 'ids 0..0x87 go back to the stock code unchanged (flags of the stock compare)'))
    ok = all(fmt_run(g, ONE)[0] == FMT_ERR for g in (0x88, 0x96, 0x9C, 0x9E, 0x17D))
    out.append((ok, 'other ids above 0x87 go to the stock error path (0x280a7670)'))

    # save flag
    def save_run(gid, source):
        mu = machine()
        a = harness(lambda a: (a.bl(lab['save']), a.movs_i(0, 1), a.b('end'), a.movs_i(0, 9), a.movs_i(0, 2), a.b('end')))
        mu.mem_write(H, a.bytes())
        regs = {UC_ARM_REG_R0: 0x1000, UC_ARM_REG_R1: 0x1111, UC_ARM_REG_R2: 0x2222, UC_ARM_REG_R3: 0x3333}
        for r, x in regs.items():
            mu.reg_write(r, x)
        mu.reg_write(UC_ARM_REG_R5, gid)
        mu.reg_write(UC_ARM_REG_R7, source)
        mu.emu_start(H | 1, END, count=100)
        kept = all(mu.reg_read(r) == x for r, x in regs.items() if r != UC_ARM_REG_R0)
        return mu.reg_read(UC_ARM_REG_R0), kept and mu.reg_read(UC_ARM_REG_SP) == STACK
    res = {(g, s): save_run(g, s) for g in (GLOBAL_ID, 0x96, 0xA4) for s in (0, 1, 5, 8)}
    ok = all(r[1] for r in res.values()) and all(r[0] == (2 if g == GLOBAL_ID and s != 1 else 1) for (g, s), r in res.items())
    out.append((ok, 'save: 157 is saved when the knob (source 1) changes it, not on start-up writes (0, 8); '
                    'other ids as stock (always); registers kept'))

    # restore and unmute
    def rest_run(typ, bits):
        mu = machine()
        a = harness(lambda a: (a.bl(lab['restore']), a.bl(lab['unmute']), a.b('end')))
        mu.mem_write(H, a.bytes())
        mu.mem_write(STACK, struct.pack('<BxxxI', typ, bits))
        regs = {UC_ARM_REG_R0: 0x1000, UC_ARM_REG_R1: 0x9D, UC_ARM_REG_R2: STACK, UC_ARM_REG_R4: 0x4444}
        for r, x in regs.items():
            mu.reg_write(r, x)
        mu.reg_write(UC_ARM_REG_R3, 8)
        mu.emu_start(H | 1, H + 4, count=100)       # the restore call alone, then check the registers
        kept = all(mu.reg_read(r) == x for r, x in regs.items()) and mu.reg_read(UC_ARM_REG_R3) == 8 \
            and mu.reg_read(UC_ARM_REG_SP) == STACK
        mu.emu_start(H + 4 | 1, END, count=100)
        t, val = struct.unpack('<BxxxI', bytes(mu.mem_read(STACK, 8)))
        stash = struct.unpack('<I', bytes(mu.mem_read(SEG_VA, 4)))[0]
        return t, val, stash, mu.reg_read(UC_ARM_REG_R3), kept
    cases = [(3, f32(0.5), f32(0.5)), (3, f32(0.01), f32(0.01)), (3, ONE, ONE), (3, f32(0.37), f32(0.37)),
             (3, 0, ONE), (3, f32(0.005), ONE), (3, f32(-0.5), ONE), (3, 0x80000000, ONE), (3, f32(1.01), ONE),
             (3, 0x7FC00000, ONE), (3, 0x7F800000, ONE), (1, f32(0.5), ONE), (0, 0, ONE)]
    res = [rest_run(t, b) for t, b, _ in cases]
    ok = all(r == (3, want, want, want, True) for r, (_, _, want) in zip(res, cases))
    out.append((ok, 'restore: a saved 1 %..100 % comes back; 0, below 1 %, negative, above 1, NaN, inf, not a float '
                    '-> 100 %; the stash and the unmute value follow; the setter arguments r0..r3 are kept'))
    mu = machine()
    out.append((struct.unpack('<I', bytes(mu.mem_read(SEG_VA, 4)))[0] == ONE,
                'the stash starts at 1.0 (unmute to full volume if the restore never ran)'))
    return out


def check_image(base_arc, new_arc, ch, seg, lab):
    ok = True
    msgs = []

    def check(c, m):
        nonlocal ok
        ok &= bool(c)
        msgs.append(('  ok   ' if c else '  FAIL ') + m)
    po, pn = l6ia.parse(base_arc), l6ia.parse(new_arc)
    raw = lambda img, p, k: img[p[k]['payload_off']: p[k]['payload_off'] + p[k]['payload_len']]   # noqa: E731
    check(len(po) == len(pn) and [k for k in range(len(po)) if raw(base_arc, po, k) != raw(new_arc, pn, k)] == [0],
          'only Entry 0 differs from the base')
    e0b, e0n = bytes(pa.get_entry_swapped(base_arc, 0)), bytes(pa.get_entry_swapped(new_arc, 0))
    sb, sn = pa._parse_e0_segments_any(e0b), pa._parse_e0_segments_any(e0n)
    check(len(sn) == len(sb) + 1 and sn[:-1] == [s for s in sb] and sn[-1][3] == SEG_VA and e0n[sn[-1][1]:] == seg,
          f'Entry 0: the base\'s segments in place, plus one at {SEG_VA:#x} ({len(seg)} bytes) holding the hooks')
    allowed = set(range(0, 0x34))
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sb, va, len(old))
        allowed |= set(range(o, o + len(old)))
    diff = [i for i in range(len(e0b)) if e0b[i] != e0n[i]]
    check(set(diff) <= allowed, f'Entry 0: outside the header, only the {len(ch)} listed places differ ({len(diff)} bytes)')
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sn, va, len(new))
        got = e0n[o:o + len(new)]
        txt = ''
        if len(new) == 4 and va not in (ITEM, RING_MAX):
            ins = list(md.disasm(got, va))
            txt = f'  ({ins[0].mnemonic} {ins[0].op_str})' if ins else ''
        check(got == new and pa._e0_vaddr_to_foff(sb, va, len(old)) is not None, f'{va:#x}: {what}{txt}')
    for name, text in zip(('master', 'volume'), LABEL_TEXT):
        o = sn[-1][1] + lab[name] - SEG_VA
        check(e0n[o:o + len(text) + 1] == text + b'\0', f'label "{text.decode()}" at {lab[name]:#x}')
    code = list(md.disasm(seg[4:lab['fmt_err_addr'] - SEG_VA], SEG_VA + 4))
    check(sum(i.size for i in code) == lab['fmt_err_addr'] - SEG_VA - 4,
          f'the hooks disassemble cleanly ({len(code)} Thumb instructions)')
    for c, m in emulate(seg, lab):
        check(c, m)
    return ok, msgs


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ('-h', '--help'):
        sys.exit(__doc__)
    base = os.path.abspath(sys.argv[1])
    arc, _ = pa.load_l6ia_from_any(base)
    assert pa.select_device(arc) is pa.EFFECTS_DSP, 'not an HX Effects image'
    e0n, ch, seg, lab = patch_e0(bytes(pa.get_entry_swapped(arc, 0)))
    out_arc, _, _ = l6ia.rebuild_archive(arc, {0: e0n})
    stem = os.path.splitext(os.path.basename(base))[0]
    image = os.path.join(ROOT, 'build', f'{stem}_MasterVol.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}_MasterVol.hxf')
    open(image, 'wb').write(out_arc)
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'hxf.py'), 'pack', image, out, '--donor', STOCK],
                   check=True, capture_output=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'l6ia_verify.py'), image], capture_output=True, text=True)
    ok, msgs = check_image(arc, pa.load_l6ia_from_any(out)[0], ch, seg, lab)
    ok &= 'ALL OK' in r.stdout
    print(('  ok   ' if 'ALL OK' in r.stdout else '  FAIL ') + 'every archive checksum holds (l6ia_verify)')
    print('\n'.join(msgs))
    print(f'\n{os.path.relpath(out, ROOT)}\nMD5 {hashlib.md5(open(out, "rb").read()).hexdigest()}\n' + ('ALL OK' if ok else 'PROBLEMS'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
