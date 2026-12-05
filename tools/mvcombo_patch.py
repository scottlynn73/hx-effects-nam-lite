#!/usr/bin/env python3
"""MODE + FS3 opens Master Volume (Part E2), on an image that already has Master Volume (tools/mastervol_patch.py).

User's choice (2026-12-04): MODE works as a shift key. Hold MODE, press FS3: Global Settings opens at Ins/Outs, row 2,
where Master Volume is on the second knob. FS3's own action is held back (its block does not toggle) and MODE's own
release action (stomp <-> preset mode) is cancelled, as stock MODE + TAP does. In Global Settings opened this way,
MODE (alone or with FS3) goes back to the screen the combo was pressed on; in Global Settings opened from the menu,
MODE goes home as stock and FS3 pressed with it is held back. No delay is added to any switch: MODE must land first;
FS3 first is a normal FS3 press and no combo.

How (study: HANDOVER "2026-12-04: Part E2"): every switch event goes through the dispatcher 0x280989b4, which calls
every switch listener (the screen's own first, the always-on app listener last). Its first two instructions
(push {r3-r7, lr}; mov r5, r0) become a branch (b.w, lr kept) into a new Entry 0 segment at SEG_VA. The hook passes
every event on unchanged (the two instructions, then back to 0x280989b8) except:
  MODE press        in Global Settings opened by the combo: held back, back to the saved screen (0x280a65d8)
                    otherwise passed on, and the current screen (0x2812f184) saved
  FS3 press         with MODE down: held back; the first time, the MODE-down flags of the stomp view (0x28130414 +
                    0x7b), the preset view (0x2812f5e0 + 0x93) and the app (0x28130778, MODE + TAP) are cleared,
                    Global Settings is set to page 0, row 1, not editing (0x2812f354 + 0x5c..0x5e, kept between
                    visits by the firmware), and view 8 is asked for (0x280a65d8); not when the saved screen is
                    Global Settings itself (MODE has already gone home)
  FS3, after that   its release and hold are held back too
  MODE, after that  its hold (Pedal Edit) and release are held back; the release clears the app's MODE-down flag
Switch events the firmware drops anyway (0x2812568c set) are passed on untouched. State: 5 bytes at the start of the
segment (MODE down, combo used, FS3 held back, Global Settings opened by the combo, saved screen).

usage: .venv/bin/python tools/mvcombo_patch.py BASE_MasterVol.hxf
Writes build/<base>_Combo.hxf and checks it: only Entry 0 differs, only the dispatcher's 4 bytes outside its header
and the new segment; the base already has Master Volume; the hook runs in an ARM emulator (unicorn) through every
case above; every archive checksum holds (tools/l6ia_verify.py).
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
from thumb1 import Asm  # noqa: E402

STOCK = os.path.join(ROOT, 'firmware', 'HX_Effects_v3.80.0_0xd97239907.hxf')
SEG_VA = 0x29041000                  # Master Volume's segment is at 0x29040000 (232 bytes), the amps' at 0x29000000
DISPATCH, DISPATCH_STOCK = 0x280989B4, bytes.fromhex('f8b50546')    # push {r3, r4, r5, r6, r7, lr}; mov r5, r0
DISPATCH_CONT = 0x280989B8
GOTO_VIEW = 0x280A65D8               # r0 = view: asks the app for that screen
INPUT_OFF = 0x2812568C               # switch and encoder events dropped while set
CUR_VIEW = 0x2812F184
APP_MODE_DOWN = 0x28130778           # app listener: MODE down (MODE + TAP = bypass)
STOMP_MODE_DOWN = 0x28130414 + 0x7B  # stomp view: MODE pressed (its release changes mode)
PRESET_MODE_DOWN = 0x2812F5E0 + 0x93  # preset view: the same
GS_STATE = 0x2812F354                # Global Settings: + 0x5c page, + 0x5d row, + 0x5e edit state
VIEW_GS = 8
ID_MODE, ID_FS3 = 21, 20
PRESS, RELEASE = 1, 2
MV_ITEM, MV_ITEM_WANT = 0x280A3BA0, 0x0001009D                      # Master Volume's item (tools/mastervol_patch.py)
MV_SLOT = 0x280A3C34                                                 # Ins/Outs row 2, second place: item 1
# state bytes
S_DOWN, S_USED, S_EATEN, S_OPENED, S_ORIGIN = range(5)


def b_w(at, target):
    """Thumb-2 B.W (T4): a branch that keeps lr."""
    off = target - (at + 4)
    assert off % 2 == 0 and -(1 << 24) <= off < (1 << 24)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    return struct.pack('<HH', 0xF000 | s << 10 | (off >> 12) & 0x3FF, 0x9000 | j1 << 13 | j2 << 11 | (off >> 1) & 0x7FF)


def segment():
    """(bytes, {name: address}) of the new segment."""
    a = Asm(SEG_VA)
    a.word('state', 0)                         # 5 bytes of state, then 3 spare
    a.word('state_hi', 0)

    a.label('hook')                            # entered by b.w from 0x280989b4: r0 = event, lr = the caller's
    a.push(4, 5, 6, 7, 'lr')
    a.movs_r(4, 0)                             # r4 = event: byte 0 kind, byte 1 control id, word 4 type
    a.ldr_lit(1, 'input_off')
    a.ldrb(1, 1, 0)
    a.cmp_i(1, 0)
    a.bcc('ne', 'pass')                        # dropped by the dispatcher anyway
    a.ldrb(1, 4, 0)
    a.cmp_i(1, 1)
    a.bcc('ne', 'pass')                        # not a switch
    a.ldr_lit(5, 'state_addr')
    a.ldr_lit(6, 'cur_view')
    a.ldrb(6, 6, 0)                            # r6 = the screen showing
    a.ldr(7, 4, 4)                             # r7 = type
    a.ldrb(1, 4, 1)                            # r1 = control id
    a.cmp_i(7, PRESS)                          # any press outside Global Settings: it was left, forget "opened"
    a.bcc('ne', 'ids')
    a.cmp_i(6, VIEW_GS)
    a.bcc('eq', 'ids')
    a.movs_i(0, 0)
    a.strb(0, 5, S_OPENED)
    a.label('ids')
    a.cmp_i(1, ID_MODE)
    a.bcc('eq', 'mode')
    a.cmp_i(1, ID_FS3)
    a.bcc('eq', 'fs3')
    a.b('pass')

    a.label('mode')
    a.cmp_i(7, PRESS)
    a.bcc('ne', 'mode_other')
    a.movs_i(0, 1)
    a.strb(0, 5, S_DOWN)
    a.movs_i(0, 0)
    a.strb(0, 5, S_USED)
    a.ldrb(0, 5, S_OPENED)
    a.cmp_i(0, 0)
    a.bcc('eq', 'mode_save')
    a.cmp_i(6, VIEW_GS)
    a.bcc('ne', 'mode_save')
    a.movs_i(0, 1)                             # in Global Settings opened by the combo: back where it was pressed
    a.strb(0, 5, S_USED)
    a.movs_i(0, 0)
    a.strb(0, 5, S_OPENED)
    a.ldrb(0, 5, S_ORIGIN)
    a.bl(GOTO_VIEW)
    a.b('eat')
    a.label('mode_save')
    a.strb(6, 5, S_ORIGIN)
    a.b('pass')
    a.label('mode_other')
    a.ldrb(0, 5, S_USED)
    a.cmp_i(7, RELEASE)
    a.bcc('ne', 'mode_hold')
    a.movs_i(2, 0)
    a.strb(2, 5, S_DOWN)
    a.strb(2, 5, S_USED)
    a.cmp_i(0, 0)
    a.bcc('eq', 'pass')
    a.ldr_lit(3, 'app_mode_down')              # the app listener will not see this release
    a.strb(2, 3, 0)
    a.b('eat')
    a.label('mode_hold')
    a.cmp_i(0, 0)
    a.bcc('eq', 'pass')
    a.b('eat')

    a.label('fs3')
    a.ldrb(0, 5, S_EATEN)
    a.cmp_i(0, 0)
    a.bcc('eq', 'fs3_new')
    a.cmp_i(7, RELEASE)                        # held back since its press: hold it back to its release
    a.bcc('ne', 'eat')
    a.movs_i(0, 0)
    a.strb(0, 5, S_EATEN)
    a.b('eat')
    a.label('fs3_new')
    a.cmp_i(7, PRESS)
    a.bcc('ne', 'pass')
    a.ldrb(0, 5, S_DOWN)
    a.cmp_i(0, 0)
    a.bcc('eq', 'pass')                        # FS3 alone
    a.movs_i(0, 1)
    a.strb(0, 5, S_EATEN)
    a.ldrb(0, 5, S_USED)
    a.cmp_i(0, 0)
    a.bcc('ne', 'eat')                         # the way back: already done by MODE
    a.movs_i(0, 1)
    a.strb(0, 5, S_USED)
    a.movs_i(0, 0)                             # MODE's own release action off, MODE + TAP off
    a.ldr_lit(3, 'app_mode_down')
    a.strb(0, 3, 0)
    a.ldr_lit(3, 'stomp_mode_down')
    a.strb(0, 3, 0)
    a.ldr_lit(3, 'preset_mode_down')
    a.strb(0, 3, 0)
    a.ldrb(1, 5, S_ORIGIN)
    a.cmp_i(1, VIEW_GS)
    a.bcc('eq', 'eat')                         # pressed in Global Settings: MODE has gone home
    a.ldr_lit(3, 'gs_page')
    a.strb(0, 3, 0)                            # page 0, Ins/Outs
    a.strb(0, 3, 2)                            # not editing
    a.movs_i(0, 1)
    a.strb(0, 3, 1)                            # row 1: Master Volume on the second knob
    a.strb(0, 5, S_OPENED)
    a.movs_i(0, VIEW_GS)
    a.bl(GOTO_VIEW)

    a.label('eat')                             # held back: back to the dispatcher's caller
    a.pop(4, 5, 6, 7, 'pc')

    a.label('pass')                            # passed on: the two replaced instructions, then the dispatcher
    a.movs_r(0, 4)
    a.pop(4, 5, 6, 7)
    a.pop(1)
    a.mov(14, 1)
    a.push(3, 4, 5, 6, 7, 'lr')
    a.mov(5, 0)
    a.ldr_lit(1, 'cont')
    a.bx(1)

    a.align4()
    a.word('input_off', INPUT_OFF)
    a.word('state_addr', SEG_VA)
    a.word('cur_view', CUR_VIEW)
    a.word('app_mode_down', APP_MODE_DOWN)
    a.word('stomp_mode_down', STOMP_MODE_DOWN)
    a.word('preset_mode_down', PRESET_MODE_DOWN)
    a.word('gs_page', GS_STATE + 0x5C)
    a.word('cont', DISPATCH_CONT | 1)
    return a.bytes(), dict(a.labels)


def changes():
    seg, lab = segment()
    return [(DISPATCH, DISPATCH_STOCK, b_w(DISPATCH, lab['hook']), 'switch dispatcher: branch to the combo hook')], seg, lab


def patch_e0(e0):
    e0 = bytearray(e0)
    segs = pa._parse_e0_segments_any(e0)
    item = struct.unpack('<I', e0[pa._e0_vaddr_to_foff(segs, MV_ITEM, 4):][:4])[0]
    slot = e0[pa._e0_vaddr_to_foff(segs, MV_SLOT, 1)]
    if item != MV_ITEM_WANT or slot != 1:
        sys.exit('mvcombo_patch: the base has no Master Volume item (apply tools/mastervol_patch.py first)')
    ch, seg, lab = changes()
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(segs, va, len(old))
        if bytes(e0[o:o + len(old)]) != old:
            sys.exit(f'mvcombo_patch: unexpected bytes at {va:#x} ({what}): {bytes(e0[o:o + len(old)]).hex()}')
        e0[o:o + len(new)] = new
    return add_segment(bytes(e0), SEG_VA, seg), ch, seg, lab


# ---- checks --------------------------------------------------------------------------------------------------------

def emulate(seg, lab):
    """Run the hook on an emulated Cortex-M (unicorn) through event sequences: [(ok, message)]."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                                   UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
                                   UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
    STACK, EV, CALLER = 0x80000, 0x70000, 0x60000
    pages = {a & ~0xFFF for a in (DISPATCH_CONT, GOTO_VIEW, INPUT_OFF, CUR_VIEW, APP_MODE_DOWN, STOMP_MODE_DOWN,
                                  PRESET_MODE_DOWN, GS_STATE + 0x5C, GS_STATE + 0x5E)}

    class M:
        def __init__(self):
            mu = self.mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
            mu.mem_map(SEG_VA, 0x1000)
            mu.mem_write(SEG_VA, seg)
            mu.mem_map(0, 0x100000)
            for p in sorted(pages):
                mu.mem_map(p, 0x1000)
            mu.mem_write(GOTO_VIEW, struct.pack('<H', 0x4770))          # bx lr; calls are logged by the hook below
            mu.mem_write(CALLER, struct.pack('<H', 0xE7FE))
            mu.mem_write(DISPATCH_CONT, struct.pack('<H', 0xE7FE))
            self.views = []
            mu.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: self.views.append(uc.reg_read(UC_ARM_REG_R0)),
                        begin=GOTO_VIEW, end=GOTO_VIEW)
            self.view = 1

        def b(self, addr, v=None):
            if v is not None:
                self.mu.mem_write(addr, bytes([v]))
            return self.mu.mem_read(addr, 1)[0]

        def ev(self, cid, typ, kind=1):
            """One event through the hook: 'pass' or 'eat' (and checks the registers either way)."""
            mu = self.mu
            self.b(CUR_VIEW, self.view)
            mu.mem_write(EV, struct.pack('<BBxxI', kind, cid, typ))
            regs = {UC_ARM_REG_R8: 0x88, UC_ARM_REG_R9: 0x99, UC_ARM_REG_R10: 0xAA, UC_ARM_REG_R11: 0xBB,
                    UC_ARM_REG_R3: 0x33, UC_ARM_REG_R4: 0x44, UC_ARM_REG_R5: 0x55, UC_ARM_REG_R6: 0x66,
                    UC_ARM_REG_R7: 0x77}
            for r, x in regs.items():
                mu.reg_write(r, x)
            mu.reg_write(UC_ARM_REG_SP, STACK)
            mu.reg_write(UC_ARM_REG_R0, EV)
            mu.reg_write(UC_ARM_REG_LR, CALLER | 1)
            mu.emu_start(lab['hook'] | 1, 0xFFFFFFFF, count=400)
            pc = mu.reg_read(UC_ARM_REG_PC)
            if pc == CALLER:          # held back: returned to the caller with the callee-saved registers kept
                ok = mu.reg_read(UC_ARM_REG_SP) == STACK and all(
                    mu.reg_read(r) == x for r, x in regs.items() if r not in (UC_ARM_REG_R3,))
                return 'eat' if ok else 'eat-BAD'
            if pc == DISPATCH_CONT:   # passed on: as if push {r3-r7, lr}; mov r5, r0 had run at 0x280989b4
                frame = struct.unpack('<6I', bytes(mu.mem_read(STACK - 24, 24)))
                ok = (mu.reg_read(UC_ARM_REG_SP) == STACK - 24 and frame == (0x33, 0x44, 0x55, 0x66, 0x77, CALLER | 1)
                      and mu.reg_read(UC_ARM_REG_R5) == EV and mu.reg_read(UC_ARM_REG_R0) == EV
                      and mu.reg_read(UC_ARM_REG_LR) == CALLER | 1
                      and all(mu.reg_read(r) == x for r, x in regs.items() if r in
                              (UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                               UC_ARM_REG_R10, UC_ARM_REG_R11)))
                return 'pass' if ok else 'pass-BAD'
            return f'stuck at {pc:#x}'

        def gs(self):
            return bytes(self.mu.mem_read(GS_STATE + 0x5C, 3))

    out = []
    F = ID_FS3

    # 1. Home (stomp view): MODE, FS3, release both; then MODE (+ FS3) in Global Settings goes back
    m = M()
    m.b(GS_STATE + 0x5C, 3), m.b(GS_STATE + 0x5D, 2), m.b(GS_STATE + 0x5E, 1)        # left on another page
    seq = [m.ev(ID_MODE, PRESS)]
    m.b(APP_MODE_DOWN, 1), m.b(STOMP_MODE_DOWN, 1), m.b(PRESET_MODE_DOWN, 1)         # as the listeners would
    seq += [m.ev(F, PRESS)]
    flags = (m.b(APP_MODE_DOWN), m.b(STOMP_MODE_DOWN), m.b(PRESET_MODE_DOWN))
    seq += [m.ev(F, 5), m.ev(F, RELEASE), m.ev(ID_MODE, 5)]
    m.b(APP_MODE_DOWN, 1)
    seq += [m.ev(ID_MODE, RELEASE)]
    ok = (seq == ['pass', 'eat', 'eat', 'eat', 'eat', 'eat'] and m.views == [VIEW_GS] and m.gs() == b'\0\1\0'
          and flags == (0, 0, 0) and m.b(APP_MODE_DOWN) == 0)
    out.append((ok, f'Home: MODE + FS3 opens Global Settings at Ins/Outs row 2 (page 0, row 1), FS3 and MODE\'s '
                    f'hold and release held back, the MODE-down flags cleared {seq} {m.views}'))
    m.view = VIEW_GS
    seq = [m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, RELEASE)]
    ok = seq == ['eat'] * 4 and m.views == [VIEW_GS, 1]
    out.append((ok, f'in Global Settings opened this way, MODE + FS3 goes back to the Home screen it came from {seq}'))
    m.view = 1
    m.views.clear()
    seq = [m.ev(ID_MODE, PRESS), m.ev(ID_MODE, RELEASE), m.ev(F, PRESS), m.ev(F, RELEASE)]
    out.append((seq == ['pass'] * 4 and m.views == [], f'afterwards MODE alone and FS3 alone are passed on {seq}'))

    # 2. MODE alone in Global Settings opened by the combo also goes back; from a block edit screen (view 2)
    m = M()
    m.view = 2
    m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, RELEASE)
    m.view = VIEW_GS
    seq = [m.ev(ID_MODE, PRESS), m.ev(ID_MODE, RELEASE)]
    out.append((seq == ['eat', 'eat'] and m.views == [VIEW_GS, 2],
                f'from a block edit screen: the combo opens Global Settings, MODE goes back to the edit screen {seq}'))

    # 3. FS3 first: no combo; FS3 alone; MODE alone; MODE + TAP; other switches; encoders; input off
    m = M()
    seq = [m.ev(F, PRESS), m.ev(ID_MODE, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, RELEASE)]
    out.append((seq == ['pass'] * 4 and m.views == [], f'FS3 landing first: a normal FS3 press, no combo {seq}'))
    seq = [m.ev(ID_MODE, PRESS), m.ev(25, PRESS), m.ev(25, RELEASE), m.ev(ID_MODE, RELEASE), m.ev(ID_MODE, PRESS),
           m.ev(ID_MODE, 5), m.ev(ID_MODE, RELEASE)]
    out.append((seq == ['pass'] * 7 and m.views == [], f'MODE + TAP and MODE held alone (Pedal Edit) unchanged {seq}'))
    others = [m.ev(i, t) for i in (0, 3, 7, 10, 12, 13, 17, 18, 19, 22, 23, 24, 25) for t in (PRESS, 5, RELEASE)]
    m.ev(ID_MODE, PRESS)
    others += [m.ev(i, t) for i in (18, 19, 22, 23, 24, 25, 12) for t in (PRESS, RELEASE)]
    m.ev(ID_MODE, RELEASE)
    out.append((set(others) == {'pass'} and m.views == [],
                f'every other switch (FS1, FS2, FS4..FS6, TAP, touches, buttons, knob pushes) passed on, with MODE down too'))
    enc = [m.ev(ID_FS3, PRESS, kind=k) for k in (2, 3, 6)]
    m.b(INPUT_OFF, 1)
    off = [m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, RELEASE)]
    out.append((enc == ['pass'] * 3 and off == ['pass'] * 4 and m.views == [],
                'other kinds of event (encoders, ticks, pedals) and events the firmware drops (input off) passed on'))

    # 4. Global Settings from the menu: MODE goes home as stock, FS3 with it is held back, nothing opened
    m = M()
    m.view = VIEW_GS
    seq = [m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, 5)]
    m.b(APP_MODE_DOWN, 1)
    seq += [m.ev(ID_MODE, RELEASE)]
    ok = seq == ['pass', 'eat', 'eat', 'eat', 'eat'] and m.views == [] and m.b(APP_MODE_DOWN) == 0
    out.append((ok, f'Global Settings from the menu: MODE passed on (goes home as stock), FS3 and MODE\'s hold and '
                    f'release held back, nothing opened {seq}'))

    # 5. "opened" is forgotten once Global Settings is left another way
    m = M()
    m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(F, RELEASE), m.ev(ID_MODE, RELEASE)
    m.view = VIEW_GS
    m.ev(5, PRESS), m.ev(5, RELEASE)              # a front button in Global Settings
    m.view = 1
    m.ev(18, PRESS), m.ev(18, RELEASE)            # FS1 on the Home screen
    m.view = VIEW_GS                              # Global Settings again, from the menu
    m.views.clear()
    seq = [m.ev(ID_MODE, PRESS), m.ev(ID_MODE, RELEASE)]
    out.append((seq == ['pass', 'pass'] and m.views == [],
                f'Global Settings left another way and opened from the menu: MODE is stock again {seq}'))

    # 6. MODE released before FS3: FS3's release still held back, and the next FS3 press is normal
    m = M()
    seq = [m.ev(ID_MODE, PRESS), m.ev(F, PRESS), m.ev(ID_MODE, RELEASE), m.ev(F, 5), m.ev(F, RELEASE), m.ev(F, PRESS),
           m.ev(F, RELEASE)]
    out.append((seq == ['pass', 'eat', 'eat', 'eat', 'eat', 'pass', 'pass'],
                f'MODE let go before FS3: FS3 held back to its release, then normal {seq}'))
    m = M()
    out.append((bytes(m.mu.mem_read(SEG_VA, 8)) == bytes(8), 'the state starts at zero'))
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
          f'Entry 0: the base\'s segments in place, plus one at {SEG_VA:#x} ({len(seg)} bytes) holding the hook')
    check(any(s[3] == 0x29040000 for s in sb), 'the base has Master Volume\'s segment (0x29040000)')
    allowed = set(range(0, 0x34))
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sb, va, len(old))
        allowed |= set(range(o, o + len(old)))
    diff = [i for i in range(len(e0b)) if e0b[i] != e0n[i]]
    check(set(diff) <= allowed, f'Entry 0: outside the header, only the dispatcher\'s 4 bytes differ ({len(diff)} bytes)')
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sn, va, len(new))
        ins = list(md.disasm(e0n[o:o + len(new)], va))
        check(e0n[o:o + len(new)] == new and ins and ins[0].mnemonic == 'b.w' and int(ins[0].op_str[1:], 0) == lab['hook'],
              f'{va:#x}: {what}  ({ins[0].mnemonic} {ins[0].op_str})')
    code = list(md.disasm(seg[lab['hook'] - SEG_VA:lab['input_off'] - SEG_VA], lab['hook']))
    check(sum(i.size for i in code) == lab['input_off'] - lab['hook'],
          f'the hook disassembles cleanly ({len(code)} Thumb instructions)')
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
    image = os.path.join(ROOT, 'build', f'{stem}_Combo.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}_Combo.hxf')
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
