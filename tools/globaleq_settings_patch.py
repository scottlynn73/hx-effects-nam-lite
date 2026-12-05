#!/usr/bin/env python3
"""Global EQ with its settings (Part E3, settings stage): the hidden Parametric EQ (Stereo) at the end of the chain
(tools/hiddeneq_patch.py, test image 2 on the unit 2026-12-05) plus its 12 values and an On/Off as five rows on
Global Settings > Ins/Outs straight after Master Volume, in the HX Stomp's band order, saved over power cycles.

  Ins/Outs   row 1  Input Level | Output Level | Send/Retrn1          (stock)
             row 2  Send/Retrn2 | Master Volume | -                    (Part E1)
             row 3  EQ On/Off   | Low Cut      | High Cut
             row 4  Low Freq    | Low Q        | Low Gain
             row 5  Mid Freq    | Mid Q        | Mid Gain
             row 6  High Freq   | High Q       | High Gain
             row 7  EQ Level    | Reset EQ     | -

Where the values live: the DSP globals, ids 150..164, 15 records of 0x2c bytes at 0x2819eda4 ({+0 App param symbol,
+4 type, +8 value, +0xc the parameter's 32-byte info: +0x14 symbol, +0x18 type, +0x1c DSP handle, +0x20 min, +0x24
max, +0x28 default}). The stock code saves all 15 {type, value} as one MessagePack array (0x280c6fcc kind 2, when
the dirty flag 0x2819f040 + 6 is set), loads them back into the records by position (0x280c71c0, no other check),
and re-applies them at boot through get + set (0x280c744c, source 8). On the HX Effects only 157 (masterVolume) has
an App parameter; the other 14 are unused. This uses 150..156 and 158..163 for the 13 values and 164 for Reset EQ.
Range (0x280e99a0: record + 0xc), display type (0x280e9964: 1 for these ids), stepping and get are the stock code.

Entry 0 changes (base: an image with Master Volume, tools/mastervol_patch.py):
  0x280f93f2   end of DSP set-up: `bl` into the segment (the stock store of the context, then the EQ set-up below)
  0x280e9234   the inner global setter: `b.w` into the segment; ids 150..164 except 157 are handled there, every
               other id runs the stock `push.w` and goes on at 0x280e9238
  Master Volume's segment word fmt_err_addr (0x290400c8, 0x280a7671): -> the new value-text code, which handles
               150..164 and passes every other id to 0x280a7671 as before
  Global Settings: Ins/Outs rows (0x280a3f00) 2 -> 7; the Ins/Outs item list (refs 0x28087d38, 0x280a3b8c) and the
               five item tables (ids: 0x28087cc8, 0x28087dc8, 0x28088154, 0x28088780, 0x280a3b80; labels
               0x2808814c; label style 0x2808813c; ring max 0x28088144; ring min 0x28088140) moved to the segment
               with 14 new items (36..49)

EQ set-up (for flow 0, at the end of the DSP set-up), the app's DSP API wrappers as in hiddeneq_patch:
  getChild(root, fx.9) -> slot; create + bind HD2_AppFxHarnessStereo; getChild(slot, modelSlot) -> ms; create +
  bind HD2_EQParametricStereo; getParam(slot, bypassMode); count = 0x280ecc08(ms); for every parameter index
  0x280ecc10(ms, &info, i), and the info of the 12 EQ parameters (by name) is copied into their records; On/Off and
  Reset get a fixed bool info; a record whose value isn't of its info's type (nothing saved yet) gets its default
  (on, flat); every value is sent to the EQ; link post.8 to fx.9 and enable post.8. Progress at SEG_VA + 4 (step,
  result), readable with `tools/memwin.py peek 0x29042000 12`.

Set (any source): the value is stored only if its type is the info's (otherwise ignored, return 0, so the boot
restore loop goes on); source 1 (the knob, a knob press) sets the dirty flag; the value goes to the EQ (EQ params:
set(ms, handle, value); On/Off: bypassMode 0 on, 3 off); 0x28107130(0, id, value) as the stock setter does. Reset
EQ: a press (the reset path, return address 0x280e9941) sets all 13 to their defaults; turning it does nothing.
Value text: EQ params through the block-value formatter 0x280f75b8(ctx, info, value, buffer, length, 1), as a
block's knobs; On/Off "On" / "Off"; Reset EQ "Press".

usage: .venv/bin/python tools/globaleq_settings_patch.py BASE.hxf     (BASE: d07ffeb3, the Combo build)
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
import mastervol_patch as mv  # noqa: E402
from amps_group import add_segment  # noqa: E402
from thumb1 import Asm, bl_bytes  # noqa: E402

STOCK = os.path.join(ROOT, 'firmware', 'HX_Effects_v3.80.0_0xd97239907.hxf')
SEG_VA = 0x29042000
SUFFIX = '_GlobalEQ'
MAGIC = 0x51454c47                                   # 'GLEQ'

# DSP API wrappers (they ignore r0) and the app
GET_CHILD, GET_PARAM, CREATE, BIND, LINK, SET = 0x280ECBF4, 0x280ECC3C, 0x280ECC30, 0x280ECC74, 0x280ECC7C, 0x280ECC84
COUNT, INFO = 0x280ECC08, 0x280ECC10
API = {GET_CHILD: 'getChild', GET_PARAM: 'getParam', CREATE: 'create', BIND: 'bind', LINK: 'link', SET: 'set',
       COUNT: 'count', INFO: 'info'}
NOTIFY, FORMAT = 0x28107130, 0x280F75B8
CTX_GLOBAL = 0x281A1708
FLOW_COUNT, ROOT_OFF, POST8 = 0x6EE8, 0xB18, 0x968 + 4 + 8 * 20
SYM_FX9, SYM_HARNESS, SYM_MODELSLOT, SYM_BYPASS, SYM_EQ = 0xFB6, 0xC5A, 0x915, 0x918, 0x93F
T_BOOL, T_INT, T_FLOAT = 1, 2, 3

# hooks
SETUP_SITE, SETUP_STOCK = 0x280F93F2, bytes.fromhex('214b1d60')          # ldr r3, [pc, #0x84]; str r5, [r3]
SET_SITE, SET_STOCK = 0x280E9234, bytes.fromhex('2de9f047')               # push.w {r4..sl, lr}
SET_RESUME, RESET_RET = 0x280E9238, 0x280E9941
RESTORE_SITE, RESTORE_STOCK, RESTORE_RESUME = 0x280C744C, bytes.fromhex('2de9f043'), 0x280C7450   # push.w {r4..sb, lr}
FMT_ERR = 0x280A7671
D, REC = 0x2819EDA4, 0x2C                                                 # DSP global records (id 150 first)
DIRTY = 0x2819F040                                                        # + 6: the DSP globals file is dirty
ID_ONOFF, ID_RESET, ID_MV = 150, 164, 157

# Global Settings tables (stock 3.80)
ROWS, LIST_INSOUTS = 0x280A3F00, 0x280A3C30
T_IDS, T_LABELS, T_STYLE, T_RMAX, T_RMIN = 0x280A3B9C, 0x280A3C60, 0x280A3D80, 0x280A3DA4, 0x280A3E34
N_ITEMS = 36
REFS = {'ids': (T_IDS, [0x28087CC8, 0x28087DC8, 0x28088154, 0x28088780, 0x280A3B80]),
        'labels': (T_LABELS, [0x2808814C]), 'style': (T_STYLE, [0x2808813C]),
        'rmax': (T_RMAX, [0x28088144]), 'rmin': (T_RMIN, [0x28088140]),
        'list': (LIST_INSOUTS, [0x28087D38, 0x280A3B8C])}

# the page, in the Stomp's band order: (id, Entry 3 parameter name or None, label 1, label 2)
EQ_ITEMS = [(150, None, 'EQ', 'On/Off'), (151, 'LowCut', 'Low', 'Cut'), (152, 'HighCut', 'High', 'Cut'),
            (153, 'LowFreq', 'Low', 'Freq'), (154, 'LowQ', 'Low', 'Q'), (155, 'LowGain', 'Low', 'Gain'),
            (156, 'MidFreq', 'Mid', 'Freq'), (158, 'MidQ', 'Mid', 'Q'), (159, 'MidGain', 'Mid', 'Gain'),
            (160, 'HighFreq', 'High', 'Freq'), (161, 'HighQ', 'High', 'Q'), (162, 'HighGain', 'High', 'Gain'),
            (163, 'Level', 'EQ', 'Level'), (164, None, 'Reset', 'EQ')]
VALUE_IDS = [i for i, *_ in EQ_ITEMS if i != ID_RESET]
FRAME = 56                       # [0] create's 5th arg, [4] out, [8] slot, [12] modelSlot, [16] count, [20] index,
                                 # [24..55] a parameter's info


def rec(i):
    return D + REC * (i - 150)


def bw_bytes(at, target):
    """Thumb-2 b.w (T4) at `at` to `target`."""
    off = target - (at + 4)
    assert off % 2 == 0 and -(1 << 24) <= off < (1 << 24), hex(target)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    return struct.pack('<HH', 0xF000 | s << 10 | (off >> 12) & 0x3FF, 0x9000 | j1 << 13 | j2 << 11 | (off >> 1) & 0x7FF)


class Asm2(Asm):
    def bw(self, target):
        self._add(4, lambda pc, target=target: bw_bytes(pc, target))

    def raw(self, b):
        self._add(len(b), lambda pc, b=bytes(b): b)

    def far(self, cond, name):
        """A conditional branch to a label of any distance: b<!cond> over a b."""
        inv = {'eq': 'ne', 'ne': 'eq', 'lt': 'ge', 'ge': 'lt', 'lo': 'hs', 'hs': 'lo', 'hi': 'ls', 'ls': 'hi'}[cond]
        nxt = f'_far{self.size}'
        self.bcc(inv, nxt)
        self.b(name)
        self.label(nxt)


def eq_params(info3):
    """{name: (symbol, min, max, default)} of HD2_EQParametricStereo from Entry 3."""
    m = [m for m in info3['models'] if m['name'] == 'HD2_EQParametricStereo'][0]
    strings = info3['strings']
    return {p['name']: (strings.index(p['name']), p['min'], p['max'], p['default']) for p in m['params']}


def segment(base_tables, params):
    """(bytes, labels). base_tables: the stock/base item tables (lists), params: eq_params()."""
    a = Asm2(SEG_VA)
    a.word('magic', MAGIC)
    a.word('step', 0)
    a.word('result', 0)
    a.word('slot', 0)
    a.word('ms', 0)
    a.word('bypass_h', 0)

    # ---- EQ set-up: bl from 0x280f93f2 (r5 = the context; r4 the caller's status, kept) ----
    a.label('setup')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(FRAME)
    a.ldr_lit(3, 'ctx_global')
    a.str(5, 3, 0)                         # the stock store
    a.ldr(6, 5, 0)                         # flow 0
    a.movs_i(4, 0)
    a.ldr_lit(0, 'flow_count')
    a.adds_r(0, 6, 0)
    a.ldrb(0, 0, 0)
    a.cmp_i(0, 0)
    a.far('eq', 'setup_out')
    a.ldr(7, 5, 0xC)
    a.adds_i(7, 4)                         # r7 = api

    def call(fn, r1, r2, r3_sp, stack0=False):
        a.adds_i(4, 1)
        if stack0:
            a.movs_i(0, 0)
            a.str_sp(0, 0)
        for reg, (kind, v) in ((1, r1), (2, r2)):
            if kind == 'sp':
                a.ldr_sp(reg, v)
            elif kind == 'lit':
                a.ldr_lit(reg, v)
            elif kind == 'root':
                a.ldr_lit(reg, 'root_off')
                a.adds_r(reg, 6, reg)
                a.ldr(reg, reg, 0)
            elif kind == 'post8':
                a.ldr_lit(reg, 'post8')
                a.adds_r(reg, 6, reg)
                a.ldr(reg, reg, v)
            elif kind == 'none':
                pass
        if r3_sp is not None:
            a.mov(3, 13)
            a.adds_i(3, r3_sp)
        a.mov(0, 7)
        a.bl(fn)
        a.cmp_i(0, 0)
        a.far('lt', 'setup_out')

    call(GET_CHILD, ('root', 0), ('lit', 'sym_fx9'), 8)                     # 1
    call(CREATE, ('sp', 8), ('lit', 'sym_harness'), 4, stack0=True)          # 2
    call(BIND, ('sp', 8), ('sp', 4), None)                                   # 3
    call(GET_CHILD, ('sp', 8), ('lit', 'sym_modelslot'), 12)                 # 4
    call(CREATE, ('sp', 12), ('lit', 'sym_eq'), 4, stack0=True)              # 5
    call(BIND, ('sp', 12), ('sp', 4), None)                                  # 6
    call(GET_PARAM, ('sp', 8), ('lit', 'sym_bypass'), 4)                     # 7
    a.ldr_lit(1, 'slot_addr')              # keep slot, modelSlot, bypassMode's handle for the setter
    a.ldr_sp(0, 8)
    a.str(0, 1, 0)
    a.ldr_sp(0, 12)
    a.str(0, 1, 4)
    a.ldr_sp(0, 4)
    a.str(0, 1, 8)
    a.movs_i(0, 1)                         # infos, defaults, every value to the EQ
    a.bl(SEG_VA + 2)                       # placeholder: bl fill
    call(LINK, ('post8', 0), ('sp', 8), None)                                # 8
    a.movs_i(0, T_BOOL)                    # 9: post.8 enabled
    a.mov(1, 13)
    a.strb(0, 1, 24)
    a.movs_i(0, 0)
    a.str_sp(0, 28)
    call(SET, ('root', 0), ('post8', 0xC), 24)
    a.label('setup_out')                   # r4 = step reached, r0 = its result
    a.ldr_lit(1, 'step_addr')
    a.str(4, 1, 0)
    a.str(0, 1, 4)
    a.add_sp(FRAME)
    a.pop(4, 5, 6, 7, 'pc')

    # ---- fill(r0 = 1: also send every value to the EQ): the 12 EQ parameters' infos from the DSP into their
    # records, On/Off's and Reset's fixed infos, the default for every record without a value of its type.
    # The boot clears the records (0x280eaee6) after the DSP set-up, so the restore loop's start runs it again.
    a.label('fill')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(40)                           # [0] count, [4] index, [8..39] info
    a.mov(6, 0)
    a.ldr_lit(5, 'slot_addr')
    a.ldr(1, 5, 4)                         # modelSlot
    a.cmp_i(1, 0)
    a.far('eq', 'fill_out')                # no EQ: nothing to read
    a.ldr_lit(7, 'ctx_global')
    a.ldr(7, 7, 0)
    a.ldr(7, 7, 0xC)
    a.adds_i(7, 4)                         # api
    a.mov(0, 7)
    a.bl(COUNT)
    a.str_sp(0, 0)
    a.movs_i(0, 0)
    a.str_sp(0, 4)
    a.label('info_loop')
    a.ldr_sp(0, 4)
    a.ldr_sp(1, 0)
    a.cmp_r(0, 1)
    a.far('ge', 'info_done')               # (a negative count: none)
    a.ldr_sp(3, 4)
    a.mov(2, 13)
    a.adds_i(2, 8)
    a.ldr(1, 5, 4)
    a.mov(0, 7)
    a.bl(INFO)
    a.cmp_i(0, 0)
    a.bcc('lt', 'info_next')
    a.ldr_sp(0, 16)                        # info + 8: the parameter's symbol
    a.ldr_lit(1, 'ptab_addr')              # {symbol, record} x 12, ended by 0
    a.label('ptab_loop')
    a.ldr(2, 1, 0)
    a.cmp_i(2, 0)
    a.bcc('eq', 'info_next')
    a.cmp_r(2, 0)
    a.bcc('eq', 'ptab_hit')
    a.adds_i(1, 8)
    a.b('ptab_loop')
    a.label('ptab_hit')
    a.ldr(1, 1, 4)
    a.adds_i(1, 0xC)                       # record + 0xc
    a.mov(2, 13)
    a.adds_i(2, 8)
    a.movs_i(3, 0)
    a.label('copy_loop')                   # 32 bytes
    a.ldr(0, 2, 0)
    a.str(0, 1, 0)
    a.adds_i(2, 4)
    a.adds_i(1, 4)
    a.adds_i(3, 4)
    a.cmp_i(3, 32)
    a.bcc('lo', 'copy_loop')
    a.label('info_next')
    a.ldr_sp(0, 4)
    a.adds_i(0, 1)
    a.str_sp(0, 4)
    a.b('info_loop')
    a.label('info_done')
    a.ldr_lit(1, 'rec_onoff')
    for r, default in ((1, 1), (2, 0)):    # r1 = On/Off's record, then Reset's
        if r == 2:
            a.ldr_lit(1, 'rec_reset')
        a.movs_i(0, T_BOOL)
        a.strb(0, 1, 0x18)                 # info type
        a.movs_i(0, 0)
        a.str(0, 1, 0x1C)                  # handle (unused)
        a.str(0, 1, 0x20)                  # min 0
        a.movs_i(0, 1)
        a.str(0, 1, 0x24)                  # max 1
        a.movs_i(0, default)
        a.str(0, 1, 0x28)                  # default
    a.ldr_lit(0, 'rec_reset')              # Reset's own value: always bool 0
    a.movs_i(1, T_BOOL)
    a.strb(1, 0, 4)
    a.movs_i(1, 0)
    a.str(1, 0, 8)
    a.ldr_lit(5, 'vtab_addr')              # {record, id} x 13, ended by 0
    a.label('fix_loop')
    a.ldr(0, 5, 0)
    a.cmp_i(0, 0)
    a.bcc('eq', 'fill_out')
    a.ldrb(1, 0, 0x18)                     # the info's type
    a.cmp_i(1, 0)
    a.bcc('eq', 'fix_next')                # no info: leave it
    a.ldrb(2, 0, 4)
    a.cmp_r(2, 1)
    a.bcc('eq', 'fix_apply')
    a.strb(1, 0, 4)                        # nothing saved (or a wrong type): the default
    a.ldr(2, 0, 0x28)
    a.str(2, 0, 8)
    a.label('fix_apply')
    a.cmp_i(6, 0)
    a.bcc('eq', 'fix_next')
    a.bl(SEG_VA)                           # placeholder, fixed below: bl apply
    a.label('fix_next')
    a.adds_i(5, 8)
    a.b('fix_loop')
    a.label('fill_out')
    a.add_sp(40)
    a.pop(4, 5, 6, 7, 'pc')

    # ---- the restore loop's start 0x280c744c (r0 source), reached by b.w: fill (no sending: the loop's sets do
    # it), then the stock push.w and on at 0x280c7450 ----
    a.label('restore')
    a.push(0, 1, 2, 3, 4, 'lr')
    a.movs_i(0, 0)
    a.bl(SEG_VA + 2)                       # placeholder: bl fill
    a.ldr_sp(4, 20)
    a.mov(14, 4)                           # lr back
    a.pop(0, 1, 2, 3, 4)
    a.add_sp(4)
    a.raw(RESTORE_STOCK)
    a.bw(RESTORE_RESUME)

    # ---- apply(r0 = record): the record's value to the EQ; keeps r4..r7 ----
    a.label('apply')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(8)
    a.mov(4, 0)
    a.ldr_lit(5, 'slot_addr')
    a.ldr(1, 5, 4)
    a.cmp_i(1, 0)
    a.bcc('eq', 'apply_out')               # no EQ (yet)
    a.ldr_lit(0, 'ctx_global')
    a.ldr(0, 0, 0)
    a.ldr(0, 0, 0xC)
    a.adds_i(0, 4)                         # api
    a.ldr_lit(2, 'rec_onoff')
    a.cmp_r(4, 2)
    a.bcc('eq', 'apply_onoff')
    a.ldr(2, 4, 0x1C)                      # the parameter's handle
    a.mov(3, 4)
    a.adds_i(3, 4)                         # {type, value}
    a.bl(SET)
    a.b('apply_out')
    a.label('apply_onoff')                 # bypassMode {int, on ? 0 : 3}
    a.movs_i(3, T_INT)
    a.mov(1, 13)
    a.strb(3, 1, 0)
    a.ldr(3, 4, 8)
    a.movs_i(2, 0)
    a.cmp_i(3, 0)
    a.bcc('ne', 'apply_on')
    a.movs_i(2, 3)
    a.label('apply_on')
    a.str_sp(2, 4)
    a.ldr(1, 5, 0)                         # slot
    a.ldr(2, 5, 8)                         # bypassMode's handle
    a.mov(3, 13)
    a.bl(SET)
    a.label('apply_out')
    a.add_sp(8)
    a.pop(4, 5, 6, 7, 'pc')

    # ---- the inner setter 0x280e9234 (r0 ctx, r1 id, r2 -> {type, value}, r3 source), reached by b.w ----
    a.label('set')
    a.cmp_i(1, 150)
    a.bcc('lo', 'set_stock')
    a.cmp_i(1, 164)
    a.bcc('hi', 'set_stock')
    a.cmp_i(1, ID_MV)
    a.bcc('ne', 'set_ours')
    a.label('set_stock')
    a.raw(SET_STOCK)                       # push.w {r4..sl, lr}
    a.bw(SET_RESUME)
    a.label('set_ours')
    a.push(4, 5, 6, 7, 'lr')
    a.mov(5, 1)                            # id
    a.mov(6, 3)                            # source
    a.mov(7, 2)                            # -> value
    a.mov(4, 1)
    a.subs_i(4, 150)
    a.movs_i(0, REC)
    a.muls(4, 0)
    a.ldr_lit(0, 'dtab')
    a.adds_r(4, 4, 0)                      # r4 = record
    a.cmp_i(5, ID_RESET)
    a.bcc('ne', 'set_value')
    a.ldr_sp(0, 16)                        # the caller's return address
    a.ldr_lit(1, 'reset_ret')
    a.cmp_r(0, 1)
    a.bcc('ne', 'set_ret')                 # turning Reset: nothing
    a.ldr_lit(5, 'vtab_addr')              # a press: every value to its default
    a.label('reset_loop')
    a.ldr(0, 5, 0)
    a.cmp_i(0, 0)
    a.bcc('eq', 'reset_done')
    a.ldrb(1, 0, 0x18)
    a.cmp_i(1, 0)
    a.bcc('eq', 'reset_next')
    a.strb(1, 0, 4)
    a.ldr(2, 0, 0x28)
    a.str(2, 0, 8)
    a.bl(SEG_VA)                           # placeholder: bl apply
    a.ldr(0, 5, 0)
    a.adds_i(0, 4)
    a.mov(2, 0)
    a.ldr(1, 5, 4)
    a.movs_i(0, 0)
    a.bl(NOTIFY)
    a.label('reset_next')
    a.adds_i(5, 8)
    a.b('reset_loop')
    a.label('reset_done')
    a.movs_i(6, 1)
    a.b('set_dirty')
    a.label('set_value')
    a.ldrb(1, 4, 0x18)                     # the info's type
    a.cmp_i(1, 0)
    a.bcc('eq', 'set_ret')                 # no info: ignore
    a.ldrb(2, 7, 0)
    a.cmp_r(2, 1)
    a.bcc('ne', 'set_ret')                 # wrong type (e.g. nothing saved): ignore
    a.strb(2, 4, 4)
    a.ldr(2, 7, 4)
    a.str(2, 4, 8)
    a.mov(0, 4)
    a.bl(SEG_VA)                           # placeholder: bl apply
    a.mov(2, 4)
    a.adds_i(2, 4)
    a.mov(1, 5)
    a.movs_i(0, 0)
    a.bl(NOTIFY)
    a.label('set_dirty')
    a.cmp_i(6, 1)
    a.bcc('ne', 'set_ret')                 # only the knob (and a press) saves
    a.ldr_lit(0, 'dirty')
    a.movs_i(1, 1)
    a.strb(1, 0, 6)
    a.label('set_ret')
    a.movs_i(0, 0)
    a.pop(4, 5, 6, 7, 'pc')

    # ---- value text: from Master Volume's formatter hook (r0 id, r1 -> value, r2 length, ip buffer; the
    # formatter's frame: push {r4, lr}, sub sp, #0x10) ----
    a.label('fmt')
    a.cmp_i(0, 150)
    a.bcc('lo', 'fmt_stock')
    a.cmp_i(0, 164)
    a.bcc('hi', 'fmt_stock')
    a.cmp_i(0, ID_MV)
    a.bcc('ne', 'fmt_ours')
    a.label('fmt_stock')
    a.ldr_lit(3, 'fmt_err')
    a.bx(3)
    a.label('fmt_ours')
    a.cmp_i(0, ID_ONOFF)
    a.bcc('eq', 'fmt_onoff')
    a.cmp_i(0, ID_RESET)
    a.bcc('eq', 'fmt_reset')
    a.subs_i(0, 150)                       # the block-value formatter with the parameter's info
    a.movs_i(3, REC)
    a.muls(0, 3)
    a.ldr_lit(3, 'dtab')
    a.adds_r(0, 0, 3)
    a.adds_i(0, 0xC)
    a.ldrb(3, 0, 0xC)                      # only a float info and a float value go to the formatter: it loops
    a.cmp_i(3, T_FLOAT)                    # for ever (b .) on a type it doesn't know (frozen unit, 2026-12-05)
    a.bcc('ne', 'fmt_dash')
    a.ldrb(3, 1, 0)
    a.cmp_i(3, T_FLOAT)
    a.bcc('ne', 'fmt_dash')
    a.sub_sp(8)
    a.str_sp(2, 0)                         # length
    a.movs_i(2, 1)
    a.str_sp(2, 4)                         # by display type
    a.mov(2, 1)                            # -> value
    a.mov(1, 0)                            # info
    a.mov(3, 12)                           # buffer
    a.ldr_lit(0, 'ctx_global')
    a.ldr(0, 0, 0)
    a.bl(FORMAT)
    a.add_sp(8)
    a.b('fmt_end')
    a.label('fmt_onoff')
    a.ldr(3, 1, 4)
    a.ldr_lit(1, 'txt_on')
    a.cmp_i(3, 0)
    a.bcc('ne', 'fmt_copy')
    a.ldr_lit(1, 'txt_off')
    a.b('fmt_copy')
    a.label('fmt_dash')
    a.ldr_lit(1, 'txt_dash')
    a.b('fmt_copy')
    a.label('fmt_reset')
    a.ldr_lit(1, 'txt_press')
    a.label('fmt_copy')                    # r1 -> text, r2 length, ip buffer
    a.mov(0, 12)
    a.subs_i(2, 1)
    a.far('lt', 'fmt_end')                 # no room
    a.label('fmt_copy_loop')
    a.ldrb(3, 1, 0)
    a.cmp_i(2, 0)
    a.bcc('ne', 'fmt_copy_ok')
    a.movs_i(3, 0)                         # the last byte is always the end
    a.label('fmt_copy_ok')
    a.strb(3, 0, 0)
    a.cmp_i(3, 0)
    a.bcc('eq', 'fmt_end')
    a.adds_i(0, 1)
    a.adds_i(1, 1)
    a.subs_i(2, 1)
    a.b('fmt_copy_loop')
    a.label('fmt_end')
    a.movs_i(0, 0)
    a.add_sp(0x10)
    a.pop(4, 'pc')

    # ---- data ----
    a.align4()
    for name, v in (('ctx_global', CTX_GLOBAL), ('flow_count', FLOW_COUNT), ('root_off', ROOT_OFF), ('post8', POST8),
                    ('sym_fx9', SYM_FX9), ('sym_harness', SYM_HARNESS), ('sym_modelslot', SYM_MODELSLOT),
                    ('sym_eq', SYM_EQ), ('sym_bypass', SYM_BYPASS), ('step_addr', SEG_VA + 4),
                    ('slot_addr', SEG_VA + 12), ('rec_onoff', rec(ID_ONOFF)), ('rec_reset', rec(ID_RESET)),
                    ('dtab', D), ('reset_ret', RESET_RET), ('dirty', DIRTY), ('fmt_err', FMT_ERR)):
        a.word(name, v)
    a.word('ptab_addr', 0)                 # fixed below
    a.word('vtab_addr', 0)
    a.word('txt_on', 0)
    a.word('txt_off', 0)
    a.word('txt_press', 0)
    a.word('txt_dash', 0)
    a.label('ptab')
    for i, name, *_ in EQ_ITEMS:
        if name:
            a.data(struct.pack('<2I', params[name][0], rec(i)))
    a.data(struct.pack('<2I', 0, 0))
    a.label('vtab')
    for i in VALUE_IDS:
        a.data(struct.pack('<2I', rec(i), i))
    a.data(struct.pack('<2I', 0, 0))

    # Global Settings: the Ins/Outs list, the item tables with 14 new items, the labels
    first = N_ITEMS
    new_items = list(range(first, first + len(EQ_ITEMS)))
    ins = list(base_tables['list'][:6]) + new_items + [0]
    assert len(ins) == 21
    a.label('t_list')
    a.data(bytes(ins) + b'\0' * 3)
    texts = {}
    for k, (i, name, l1, l2) in enumerate(EQ_ITEMS):
        for t in (l1, l2):
            texts.setdefault(t, None)
    for t in list(texts) + ['On', 'Off', 'Press', '-']:
        a.align4()
        lab = 's_' + ''.join(ch if ch.isalnum() else '_' for ch in t)
        if lab in a.labels:
            continue
        a.label(lab)
        a.data(t.encode() + b'\0')
    a.align4()

    def ring(i, name):
        if name is None:
            return 0, 1
        _, lo, hi, _ = params[name]
        return round(lo * 10) & 0xFFFFFFFF, round(hi * 10) & 0xFFFFFFFF

    a.label('t_ids')
    for v in base_tables['ids']:
        a.data(struct.pack('<I', v))
    for i, name, *_ in EQ_ITEMS:
        a.data(struct.pack('<I', (T_FLOAT if name else T_BOOL) << 16 | i))
    a.label('t_labels')
    lab_of = lambda t: 's_' + ''.join(ch if ch.isalnum() else '_' for ch in t)    # noqa: E731
    for l1, l2 in base_tables['labels']:
        a.data(struct.pack('<2I', l1, l2))
    for i, name, l1, l2 in EQ_ITEMS:
        a.data(struct.pack('<2I', 0, 0))   # fixed below (label addresses)
    a.label('t_rmax')
    for v in base_tables['rmax']:
        a.data(struct.pack('<I', v))
    for i, name, *_ in EQ_ITEMS:
        a.data(struct.pack('<I', ring(i, name)[1]))
    a.label('t_rmin')
    for v in base_tables['rmin']:
        a.data(struct.pack('<I', v))
    for i, name, *_ in EQ_ITEMS:
        a.data(struct.pack('<I', ring(i, name)[0]))
    a.label('t_style')
    a.data(bytes(base_tables['style']) + bytes([2] * len(EQ_ITEMS)))
    a.align4()
    lab = dict(a.labels)

    # second pass: the placeholders (bl apply, data addresses) now that every label is known
    b = bytearray(a.bytes())
    put = lambda name, v: struct.pack_into('<I', b, lab[name] - SEG_VA, v)                     # noqa: E731
    put('ptab_addr', lab['ptab'])
    put('vtab_addr', lab['vtab'])
    put('txt_on', lab[lab_of('On')])
    put('txt_off', lab[lab_of('Off')])
    put('txt_press', lab[lab_of('Press')])
    put('txt_dash', lab['s__'])
    for k, (i, name, l1, l2) in enumerate(EQ_ITEMS):
        struct.pack_into('<2I', b, lab['t_labels'] - SEG_VA + 8 * (N_ITEMS + k), lab[lab_of(l1)], lab[lab_of(l2)])
    n_fix = 0
    for pc, n, fn in a.items:              # the placeholders: bl(SEG_VA) -> apply, bl(SEG_VA + 2) -> fill
        for ph, target in ((SEG_VA, 'apply'), (SEG_VA + 2, 'fill')):
            if n == 4 and pc < lab['ctx_global'] and fn(pc) == bl_bytes(pc, ph):
                b[pc - SEG_VA:pc - SEG_VA + 4] = bl_bytes(pc, lab[target])
                n_fix += 1
    assert n_fix == 5, n_fix
    return bytes(b), lab


def base_tables(e0, segs):
    fo = lambda va, n=4: pa._e0_vaddr_to_foff(segs, va, n)                                      # noqa: E731
    u32 = lambda va: struct.unpack_from('<I', e0, fo(va))[0]                                     # noqa: E731
    return {'ids': [u32(T_IDS + 4 * k) for k in range(N_ITEMS)],
            'labels': [(u32(T_LABELS + 8 * k), u32(T_LABELS + 8 * k + 4)) for k in range(N_ITEMS)],
            'style': list(e0[fo(T_STYLE, N_ITEMS):fo(T_STYLE, N_ITEMS) + N_ITEMS]),
            'rmax': [u32(T_RMAX + 4 * k) for k in range(N_ITEMS)],
            'rmin': [u32(T_RMIN + 4 * k) for k in range(N_ITEMS)],
            'list': list(e0[fo(LIST_INSOUTS, 6):fo(LIST_INSOUTS, 6) + 6])}


def changes(e0, segs, params):
    bt = base_tables(e0, segs)
    seg, lab = segment(bt, params)
    u32 = lambda v: struct.pack('<I', v)                                                         # noqa: E731
    mvseg, mvlab = mv.segment()
    ch = [(SETUP_SITE, SETUP_STOCK, bl_bytes(SETUP_SITE, lab['setup']), 'end of DSP set-up: the EQ and its values'),
          (SET_SITE, SET_STOCK, bw_bytes(SET_SITE, lab['set']), 'inner global setter: ids 150..164 but 157 to the hook'),
          (RESTORE_SITE, RESTORE_STOCK, bw_bytes(RESTORE_SITE, lab['restore']),
           'restore loop start: the infos and defaults again (the boot cleared the records)'),
          (mvlab['fmt_err_addr'], u32(FMT_ERR), u32(lab['fmt'] | 1),
           "Master Volume's value text: other ids to the new value text (then 0x280a7671 as before)"),
          (ROWS, b'\x02', b'\x07', 'Ins/Outs rows 2 -> 7')]
    new = {'ids': lab['t_ids'], 'labels': lab['t_labels'], 'style': lab['t_style'], 'rmax': lab['t_rmax'],
           'rmin': lab['t_rmin'], 'list': lab['t_list']}
    for key, (old, refs) in REFS.items():
        for r in refs:
            ch.append((r, u32(old), u32(new[key]), f'{key} table reference -> the segment'))
    return ch, seg, lab, bt


def patch_e0(e0, params):
    e0 = bytearray(e0)
    segs = pa._parse_e0_segments_any(e0)
    if any(s[3] <= SEG_VA < s[3] + s[2] for s in segs):
        sys.exit(f'globaleq_settings_patch: {SEG_VA:#x} is already used by a segment')
    ch, seg, lab, bt = changes(bytes(e0), segs, params)
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(segs, va, len(old))
        if o is None or bytes(e0[o:o + len(old)]) != old:
            sys.exit(f'globaleq_settings_patch: unexpected bytes at {va:#x} ({what})')
        e0[o:o + len(new)] = new
    return add_segment(bytes(e0), SEG_VA, seg), ch, seg, lab, bt


# ---- checks --------------------------------------------------------------------------------------------------------

def f32(x):
    return struct.unpack('<I', struct.pack('<f', x))[0]


def emulate(seg, lab, params):
    """Run the hooks on an emulated Cortex-M4 (unicorn) against stand-ins for the app: [(ok, message)]."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R10,
                                   UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
    H, STACK, CTX, FLOWS = SEG_VA + 0x8000, 0x80000, 0x40000, 0x100000
    END = H + 0x200
    API_CTX = 0x7770
    HD = {'root': 0x1001, 'slot': 0x2002, 'harness': 0x3003, 'ms': 0x4004, 'eq': 0x5005, 'bypass': 0x6006,
          'pos': 0x8008, 'dis': 0x9009}
    names = [n for _, n, *_ in EQ_ITEMS if n]
    order = names[::-1] + ['Spare']               # the DSP's parameter order (not ours), one unknown parameter
    infos = []
    for j, n in enumerate(order):
        sym, lo, hi, de = params.get(n, (0x7777, 0.0, 1.0, 0.5))
        infos.append(struct.pack('<2I2I4I', 0x11, 0x790E8, sym, T_FLOAT, 0x100 + j, f32(lo), f32(hi), f32(de)))
    handle = {n: 0x100 + j for j, n in enumerate(order)}
    out = []

    def machine(saved=None, slot_ready=True):
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(SEG_VA, 0x10000)
        mu.mem_write(SEG_VA, seg)
        mu.mem_map(0, 0x200000)
        for page in (0x280EC000, 0x28107000, 0x280F7000, 0x280E9000, 0x280A7000, 0x280C7000, CTX_GLOBAL & ~0xFFF, 0x2819E000,
                     0x2819F000):
            mu.mem_map(page, 0x1000)
        mu.mem_write(0x280EC000, b'\x70\x47' * 0x800)
        mu.mem_write(CTX, struct.pack('<4I', FLOWS, 0, 0, API_CTX))
        mu.mem_write(CTX_GLOBAL, struct.pack('<I', CTX))
        mu.mem_write(FLOWS + ROOT_OFF, struct.pack('<I', HD['root']))
        mu.mem_write(FLOWS + POST8, struct.pack('<5I', HD['pos'], 0, FLOWS + 0x968, HD['dis'], 0))
        mu.mem_write(FLOWS + FLOW_COUNT, b'\x01')
        for k in range(15):                       # the records as at boot: -1 symbol, nothing else
            mu.mem_write(D + REC * k, struct.pack('<I', 0xFFFFFFFF))
        for i, (t, v) in (saved or {}).items():
            mu.mem_write(rec(i) + 4, struct.pack('<BxxxI', t, v))
        if slot_ready is False:
            pass
        return mu

    def install(mu, calls, fail=None):
        def stub(uc, addr, size, d):
            r = [uc.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            sp = uc.reg_read(UC_ARM_REG_SP)
            st = struct.unpack('<2I', bytes(uc.mem_read(sp, 8)))
            res, val = 0, None
            if addr in (SET,):
                val = tuple(struct.unpack('<BxxxI', bytes(uc.mem_read(r[3], 8))))
            if addr == NOTIFY:
                val = tuple(struct.unpack('<BxxxI', bytes(uc.mem_read(r[2], 8))))
            calls.append((addr, r[0], r[1], r[2], val, st))
            outs = {(GET_CHILD, SYM_FX9): 'slot', (GET_CHILD, SYM_MODELSLOT): 'ms', (CREATE, SYM_HARNESS): 'harness',
                    (CREATE, SYM_EQ): 'eq', (GET_PARAM, SYM_BYPASS): 'bypass'}
            if fail is not None and len(calls) == fail:
                res = 0xFFFFFFFB
            elif addr == COUNT:
                res = len(infos)
            elif addr == INFO:
                uc.mem_write(r[2], infos[r[3]])
            elif addr == FORMAT:
                uc.mem_write(r[3], b'FMT\0')
            elif (addr, r[2]) in outs:
                uc.mem_write(r[3], struct.pack('<I', HD[outs[(addr, r[2])]]))
            uc.reg_write(UC_ARM_REG_R0, res)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        for fn in list(API) + [NOTIFY, FORMAT]:
            mu.hook_add(UC_HOOK_CODE, stub, begin=fn, end=fn)

    def record(mu, i):
        return struct.unpack('<IBxxxI32s', bytes(mu.mem_read(rec(i), REC)))

    keep = {UC_ARM_REG_R4: 0x4444, UC_ARM_REG_R5: CTX, UC_ARM_REG_R6: 0x6666, UC_ARM_REG_R7: 0x7777,
            UC_ARM_REG_R8: 0x8888, UC_ARM_REG_R10: 0xAAAA, UC_ARM_REG_R11: 0xBBBB}

    def setup(saved=None, fail=None):
        mu = machine(saved)
        calls = []
        install(mu, calls, fail)
        a = Asm(H)
        a.bl(lab['setup'])
        mu.mem_write(H, a.bytes())
        for r, x in keep.items():
            mu.reg_write(r, x)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        mu.emu_start(H | 1, H + 4, count=200000)
        kept = all(mu.reg_read(r) == x for r, x in keep.items()) and mu.reg_read(UC_ARM_REG_SP) == STACK
        st = struct.unpack('<6I', bytes(mu.mem_read(SEG_VA, 24)))
        return mu, calls, kept, st

    api = API_CTX + 4
    mu, calls, kept, st = setup()
    seq = [API[c[0]] for c in calls]
    want = ['getChild', 'create', 'bind', 'getChild', 'create', 'bind', 'getParam', 'count'] + ['info'] * len(infos)
    ok = seq[:len(want)] == want and all(c[1] == api for c in calls if c[0] in API)
    out.append((ok, f'set-up: the EQ built in fx.9 with the stereo harness, then the {len(infos)} parameter infos read'))
    ok = (calls[0][2:4] == (HD['root'], SYM_FX9) and calls[1][2:4] == (HD['slot'], SYM_HARNESS) and
          calls[3][2:4] == (HD['slot'], SYM_MODELSLOT) and calls[4][2:4] == (HD['ms'], SYM_EQ) and
          calls[6][2:4] == (HD['slot'], SYM_BYPASS) and calls[1][5][0] == 0 and calls[4][5][0] == 0)
    out.append((ok, 'set-up: the right objects and symbols, create gets 0 as its fifth argument'))
    bad = []
    for i, n, *_ in EQ_ITEMS:
        r = record(mu, i)
        if n:
            sym, lo, hi, de = params[n]
            if r[3][8:12] != struct.pack('<I', sym) or r[1] != T_FLOAT or r[2] != f32(de) or \
               struct.unpack('<I', r[3][16:20])[0] != handle[n]:
                bad.append(i)
        elif i == ID_ONOFF and (r[1], r[2], r[3][12], struct.unpack('<3I', r[3][20:32])) != (T_BOOL, 1, T_BOOL, (0, 1, 1)):
            bad.append(i)
        elif i == ID_RESET and (r[1], r[2], r[3][12]) != (T_BOOL, 0, T_BOOL):
            bad.append(i)
    r157, r164 = record(mu, ID_MV), record(mu, 165 - 1)
    out.append((not bad and r157[0] == 0xFFFFFFFF and r157[1] == 0,
                f'nothing saved: every record gets its parameter\'s info and default (on, flat); 157 untouched{bad or ""}'))
    sets = [(c[2], c[3], c[4]) for c in calls if c[0] == SET]
    want_sets = [(HD['slot'], HD['bypass'], (T_INT, 0))] + \
                [(HD['ms'], handle[n], (T_FLOAT, f32(params[n][3]))) for _, n, *_ in EQ_ITEMS if n] + \
                [(HD['root'], HD['dis'], (T_BOOL, 0))]
    out.append((sorted(sets) == sorted(want_sets) and sets[-1] == want_sets[-1],
                'every value sent to the EQ (On via bypassMode 0, each EQ value by its handle), then post.8 enabled'))
    link = [c for c in calls if c[0] == LINK]
    out.append((len(link) == 1 and link[0][2:4] == (HD['pos'], HD['slot']) and calls.index(link[0]) > len(want),
                'post.8 linked to fx.9 after the values are in'))
    out.append((kept and st[:3] == (MAGIC, 9, 0) and st[3:] == (HD['slot'], HD['ms'], HD['bypass']),
                f'progress step 9, result 0; slot, modelSlot, bypassMode kept for the setter; registers kept'))
    saved = {ID_ONOFF: (T_BOOL, 0), 155: (T_FLOAT, f32(3.5)), 151: (T_INT, 5)}
    mu, calls, kept, st = setup(saved)
    r = {i: record(mu, i)[1:3] for i in (ID_ONOFF, 155, 151)}
    sets = {(c[2], c[3]): c[4] for c in calls if c[0] == SET}
    ok = (r == {ID_ONOFF: (T_BOOL, 0), 155: (T_FLOAT, f32(3.5)), 151: (T_FLOAT, f32(params['LowCut'][3]))} and
          sets[(HD['slot'], HD['bypass'])] == (T_INT, 3) and sets[(HD['ms'], handle['LowGain'])] == (T_FLOAT, f32(3.5)))
    out.append((ok and kept, 'saved values come back (Off -> bypassMode 3, Low Gain 3.5); a wrong-typed one gets its default'))
    bad = []
    for k in range(1, 8):
        mu, calls, kept, st = setup(fail=k)
        if not (len(calls) == k and kept and st[1:3] == (k, 0xFFFFFFFB)):
            bad.append(k)
    out.append((not bad, f'a failure in any of the 7 EQ-building calls stops the set-up there, recorded; registers kept{bad or ""}'))

    # the restore loop's start: after the boot cleared the records and loaded the file
    def restore_run(saved=None, ready=True):
        mu = machine(saved)
        calls = []
        install(mu, calls)
        if ready:
            mu.mem_write(SEG_VA + 12, struct.pack('<3I', HD['slot'], HD['ms'], HD['bypass']))
        stop = []
        mu.hook_add(UC_HOOK_CODE, lambda uc, a_, s_, d: (stop.append(a_), uc.emu_stop()), begin=RESTORE_RESUME,
                    end=RESTORE_RESUME)
        regs = {UC_ARM_REG_R0: 8, UC_ARM_REG_R1: 0x1111, UC_ARM_REG_R2: 0x2222, UC_ARM_REG_R3: 0x3333}
        for r_, x in list(keep.items()) + list(regs.items()):
            mu.reg_write(r_, x)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        mu.reg_write(UC_ARM_REG_LR, 0x55555 | 1)
        mu.emu_start(lab['restore'] | 1, 0, count=200000)
        sp = mu.reg_read(UC_ARM_REG_SP)
        pushed = struct.unpack('<7I', bytes(mu.mem_read(sp, 28)))
        ok_regs = (all(mu.reg_read(r_) == x for r_, x in list(keep.items()) + list(regs.items())) and sp == STACK - 28
                   and pushed == (0x4444, CTX, 0x6666, 0x7777, 0x8888, 0, 0x55555 | 1) and stop == [RESTORE_RESUME])
        return mu, calls, ok_regs
    mu, calls, ok_regs = restore_run(saved={155: (T_FLOAT, f32(-2.0)), ID_ONOFF: (T_BOOL, 0)})
    vals = {i: record(mu, i)[1:3] for i in VALUE_IDS}
    want_v = {i: ((T_FLOAT, f32(params[n][3])) if n else (T_BOOL, 1)) for i, n, *_ in EQ_ITEMS if i != ID_RESET}
    want_v.update({155: (T_FLOAT, f32(-2.0)), ID_ONOFF: (T_BOOL, 0)})
    infos_ok = all(record(mu, i)[3][8:12] == struct.pack('<I', params[n][0]) for i, n, *_ in EQ_ITEMS if n)
    out.append((ok_regs and vals == want_v and infos_ok and not [c for c in calls if c[0] in (SET, NOTIFY, LINK)],
                'restore start: infos back, saved values kept (Low Gain -2, Off), defaults for the rest, nothing sent '
                '(the loop sends), then the stock push.w with every register and lr intact, on at 0x280c7450'))
    mu, calls, ok_regs = restore_run(ready=False)
    out.append((ok_regs and not calls, 'restore start before any EQ: nothing but the stock code'))

    # the setter
    def set_run(i, val, source, ret=0x12344, ready=True, saved=None):
        mu = machine(saved)
        calls = []
        install(mu, calls)
        if ready:
            mu.mem_write(SEG_VA + 12, struct.pack('<3I', HD['slot'], HD['ms'], HD['bypass']))
        for j, n, *_ in EQ_ITEMS:                 # records as after the set-up
            if n:
                sym, lo, hi, de = params[n]
                mu.mem_write(rec(j) + 0xC, infos[order.index(n)])
                mu.mem_write(rec(j) + 4, struct.pack('<BxxxI', T_FLOAT, f32(de)))
        mu.mem_write(rec(ID_ONOFF) + 4, struct.pack('<BxxxI', T_BOOL, 1))
        mu.mem_write(rec(ID_ONOFF) + 0x18, struct.pack('<B', T_BOOL))
        mu.mem_write(rec(ID_ONOFF) + 0x28, struct.pack('<I', 1))
        mu.mem_write(rec(ID_RESET) + 0x18, struct.pack('<B', T_BOOL))
        for j, (t, v) in (saved or {}).items():
            mu.mem_write(rec(j) + 4, struct.pack('<BxxxI', t, v))
        VAL = 0x60000
        mu.mem_write(VAL, struct.pack('<BxxxI', *val))
        mu.mem_write(SET_RESUME & ~0xFFF, b'\x00' * 0)
        stop = []
        mu.hook_add(UC_HOOK_CODE, lambda uc, a_, s, d: (stop.append(a_), uc.emu_stop()), begin=SET_RESUME, end=SET_RESUME)
        for r_, x in keep.items():
            mu.reg_write(r_, x)
        mu.reg_write(UC_ARM_REG_R0, CTX)
        mu.reg_write(UC_ARM_REG_R1, i)
        mu.reg_write(UC_ARM_REG_R2, VAL)
        mu.reg_write(UC_ARM_REG_R3, source)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        RET = ret
        mu.mem_map(RET & ~0xFFF, 0x1000) if not (0 <= RET < 0x200000) and (RET & ~0xFFF) not in (0x280E9000,) else None
        mu.reg_write(UC_ARM_REG_LR, RET | 1)
        mu.emu_start(lab['set'] | 1, RET & ~1, count=200000)
        assert stop or mu.reg_read(UC_ARM_REG_PC) == RET & ~1, hex(mu.reg_read(UC_ARM_REG_PC))
        regs = {r_: mu.reg_read(r_) for r_ in keep}
        dirty = bytes(mu.mem_read(DIRTY + 6, 1))[0]
        return mu, calls, stop, regs, dirty, mu.reg_read(UC_ARM_REG_SP), mu.reg_read(UC_ARM_REG_R0)

    for sid in (0, 10, 149, ID_MV, 165, 0x17D):
        mu, calls, stop, regs, dirty, sp, r0 = set_run(sid, (T_FLOAT, f32(0.5)), 1)
        pushed = struct.unpack('<8I', bytes(mu.mem_read(sp, 32)))
        if not (stop == [SET_RESUME] and not calls and sp == STACK - 32 and pushed == (0x4444, CTX, 0x6666, 0x7777,
                0x8888, 0, 0xAAAA, 0x12344 | 1) and dirty == 0):
            out.append((False, f'setter: id {sid} not passed to the stock code intact'))
            break
    else:
        out.append((True, 'setter: other ids (0, 10, 149, 157, 165, 0x17d) run the stock push.w and go on at 0x280e9238'))
    g = f32(-4.5)
    mu, calls, stop, regs, dirty, sp, r0 = set_run(155, (T_FLOAT, g), 1)
    r = record(mu, 155)
    ok = (r[1:3] == (T_FLOAT, g) and [c[0] for c in calls] == [SET, NOTIFY] and
          calls[0][2:5] == (HD['ms'], handle['LowGain'], (T_FLOAT, g)) and calls[1][1:5] == (0, 155, rec(155) + 4, (T_FLOAT, g))
          and dirty == 1 and r0 == 0 and regs == keep and sp == STACK and not stop)
    out.append((ok, 'setter: Low Gain from the knob is stored, sent to the EQ, notified, marked for saving'))
    mu, calls, stop, regs, dirty, sp, r0 = set_run(155, (T_FLOAT, g), 8)
    out.append((record(mu, 155)[1:3] == (T_FLOAT, g) and dirty == 0 and len(calls) == 2 and r0 == 0,
                'setter: the boot restore (source 8) applies without marking the file'))
    mu, calls, stop, regs, dirty, sp, r0 = set_run(155, (0, 0), 8)
    out.append((record(mu, 155)[1:3] == (T_FLOAT, f32(0.0)) and not calls and r0 == 0 and dirty == 0,
                'setter: a wrong-typed value (nothing saved) is ignored and returns 0, so the restore loop goes on'))
    mu, calls, stop, regs, dirty, sp, r0 = set_run(ID_ONOFF, (T_BOOL, 0), 1)
    out.append((record(mu, ID_ONOFF)[1:3] == (T_BOOL, 0) and calls[0][2:5] == (HD['slot'], HD['bypass'], (T_INT, 3)),
                'setter: On/Off off -> bypassMode 3 (and on -> 0, checked at set-up)'))
    mu, calls, stop, regs, dirty, sp, r0 = set_run(160, (T_FLOAT, f32(5000.0)), 1, ready=False)
    out.append((record(mu, 160)[1:3] == (T_FLOAT, f32(5000.0)) and [c[0] for c in calls] == [NOTIFY],
                'setter: before the EQ exists the value is stored only (the set-up sends it later)'))
    saved = {155: (T_FLOAT, g), 160: (T_FLOAT, f32(5000.0)), ID_ONOFF: (T_BOOL, 0)}
    mu, calls, stop, regs, dirty, sp, r0 = set_run(ID_RESET, (T_BOOL, 0), 1, ret=RESET_RET, saved=saved)
    vals = {i: record(mu, i)[1:3] for i in VALUE_IDS}
    want_v = {i: ((T_FLOAT, f32(params[n][3])) if n else (T_BOOL, 1)) for i, n, *_ in EQ_ITEMS if i != ID_RESET}
    nots = sorted(c[2] for c in calls if c[0] == NOTIFY)
    out.append((vals == want_v and nots == sorted(VALUE_IDS) and dirty == 1 and r0 == 0 and regs == keep,
                'Reset EQ pressed: all 13 back to their defaults (on, flat), sent, notified, saved'))
    mu, calls, stop, regs, dirty, sp, r0 = set_run(ID_RESET, (T_BOOL, 1), 1, saved=saved)
    out.append((record(mu, 155)[1:3] == (T_FLOAT, g) and not calls and dirty == 0 and r0 == 0,
                'Reset EQ turned: nothing'))

    # value text
    def fmt_run(i, val, length=8, info=True):
        mu = machine()
        if info:
            for j, n, *_ in EQ_ITEMS:
                if n:
                    mu.mem_write(rec(j) + 0xC, infos[order.index(n)])
        calls = []
        install(mu, calls)
        stop = []
        mu.hook_add(UC_HOOK_CODE, lambda uc, a_, s, d: (stop.append(a_), uc.emu_stop()), begin=FMT_ERR & ~1, end=FMT_ERR & ~1)
        a = Asm(H)
        a.push(4, 'lr')
        a.sub_sp(0x10)
        a.ldr_lit(3, 'fmt')
        a.bx(3)
        a.align4()
        a.word('fmt', lab['fmt'] | 1)
        mu.mem_write(H, a.bytes())
        VAL, BUF = 0x60000, 0x61000
        mu.mem_write(VAL, struct.pack('<BxxxI', *val))
        mu.mem_write(BUF, b'\xee' * 16)
        mu.reg_write(UC_ARM_REG_R0, i)
        mu.reg_write(UC_ARM_REG_R1, VAL)
        mu.reg_write(UC_ARM_REG_R2, length)
        mu.reg_write(UC_ARM_REG_R12, BUF)
        mu.reg_write(UC_ARM_REG_R4, 0x4444)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        mu.reg_write(UC_ARM_REG_LR, END | 1)
        mu.emu_start(H | 1, END, count=20000)
        return (stop, calls, bytes(mu.mem_read(BUF, 16)).split(b'\0')[0], mu.reg_read(UC_ARM_REG_R0),
                mu.reg_read(UC_ARM_REG_R4), mu.reg_read(UC_ARM_REG_SP))

    ok = all(fmt_run(i, (T_FLOAT, 0))[0] == [FMT_ERR & ~1] for i in (0x88, 149, ID_MV, 165, 0x17D))
    out.append((ok, 'value text: other ids go on to 0x280a7671 as before'))
    res = {(i, v): fmt_run(i, (T_BOOL, v))[2:] for i, v in ((ID_ONOFF, 1), (ID_ONOFF, 0), (ID_RESET, 0))}
    ok = res == {(ID_ONOFF, 1): (b'On', 0, 0x4444, STACK), (ID_ONOFF, 0): (b'Off', 0, 0x4444, STACK),
                 (ID_RESET, 0): (b'Press', 0, 0x4444, STACK)}
    out.append((ok, 'value text: "On", "Off", "Press"; the formatter returns 0 with its frame undone'))
    ok = fmt_run(ID_RESET, (T_BOOL, 0), length=3)[2] == b'Pr' and fmt_run(ID_ONOFF, (T_BOOL, 1), length=0)[2] == b'\xee' * 16
    out.append((ok, 'value text: a short buffer is cut and still ended; no buffer, nothing written'))
    stop, calls, txt, r0, r4, sp = fmt_run(159, (T_FLOAT, f32(2.0)))
    ok = (len(calls) == 1 and calls[0][0] == FORMAT and calls[0][1:4] == (CTX, rec(159) + 0xC, 0x60000) and
          calls[0][5] == (8, 1) and txt == b'FMT' and r0 == 0 and sp == STACK)
    out.append((ok, 'value text: EQ values through the block-value formatter (context, the info, the value, length, '
                    'by display type)'))
    stop, calls, txt, r0, r4, sp = fmt_run(160, (T_FLOAT, f32(2.0)), info=False)
    stop2, calls2, txt2, *_ = fmt_run(159, (0, 0))
    out.append((txt == b'-' and not calls and txt2 == b'-' and not calls2 and r0 == 0 and sp == STACK,
                'value text: no info (records cleared) or a non-float value: "-", never the formatter (it would loop)'))
    return out


def check_image(base_arc, new_arc, ch, seg, lab, bt, params):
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
    check(len(sn) == len(sb) + 1 and sn[:-1] == list(sb) and sn[-1][3] == SEG_VA and e0n[sn[-1][1]:] == seg,
          f'Entry 0: the base\'s segments in place, plus one at {SEG_VA:#x} ({len(seg)} bytes)')
    allowed = set(range(0, 0x34))
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sb, va, len(old))
        allowed |= set(range(o, o + len(old)))
    diff = [i for i in range(len(e0b)) if e0b[i] != e0n[i]]
    check(set(diff) <= allowed, f'Entry 0: outside the header, only the {len(ch)} listed places differ ({len(diff)} bytes)')
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    fo = lambda va, n=4: pa._e0_vaddr_to_foff(sn, va, n)                                           # noqa: E731
    good = all(e0n[fo(va, len(new)):fo(va, len(new)) + len(new)] == new for va, old, new, what in ch)
    check(good, 'every listed place holds its new bytes: ' + '; '.join(sorted({w for *_, w in ch})))
    for va, want in ((SETUP_SITE, ('bl', lab['setup'])), (SET_SITE, ('b.w', lab['set'])),
                     (RESTORE_SITE, ('b.w', lab['restore']))):
        i = list(md.disasm(e0n[fo(va):fo(va) + 4], va))[0]
        check((i.mnemonic, int(i.op_str[1:], 16)) == want, f'{va:#x}: {i.mnemonic} {i.op_str}')
    code_end = lab['ctx_global'] - SEG_VA
    start = lab['setup'] - SEG_VA
    code = list(md.disasm(seg[start:code_end], SEG_VA + start))
    check(sum(i.size for i in code) == code_end - start, f'the hooks disassemble cleanly ({len(code)} instructions)')
    calls = sorted({int(i.op_str[1:], 16) for i in code if i.mnemonic in ('bl', 'b.w')})
    allowed_t = set(API) | {NOTIFY, FORMAT, SET_RESUME, RESTORE_RESUME, lab['apply'], lab['fill']}
    check(set(calls) <= allowed_t, 'calls only to the DSP API wrappers, 0x28107130, 0x280f75b8, apply, fill, '
                                   'and b.w 0x280e9238 / 0x280c7450')
    stock = l6ia.parse(pa.load_l6ia_from_any(STOCK)[0])
    st_e0 = bytes(pa.get_entry_swapped(pa.load_l6ia_from_any(STOCK)[0], 0))
    ss = pa._parse_e0_segments_any(st_e0)
    same = all(st_e0[pa._e0_vaddr_to_foff(ss, t, 8):][:8] == e0n[fo(t, 8):][:8]
               for t in list(API) + [NOTIFY, FORMAT, SET_RESUME, RESTORE_RESUME, FMT_ERR & ~1, 0x280F9C00])
    check(same and stock is not None, 'the code these call is the stock code in this image')
    # tables
    u32s = lambda va, n: list(struct.unpack_from('<%dI' % n, e0n, fo(va, 4 * n)))                   # noqa: E731
    n = N_ITEMS + len(EQ_ITEMS)
    ids = u32s(lab['t_ids'], n)
    check(ids[:N_ITEMS] == bt['ids'] and [x & 0xFFFF for x in ids[N_ITEMS:]] == [i for i, *_ in EQ_ITEMS],
          f'item ids: the base\'s 36 then {", ".join(str(x & 0xFFFF) for x in ids[N_ITEMS:])}')
    lbl = u32s(lab['t_labels'], 2 * n)
    texts = [(pa_cstr(e0n, sn, lbl[2 * k]), pa_cstr(e0n, sn, lbl[2 * k + 1])) for k in range(N_ITEMS, n)]
    check(lbl[:2 * N_ITEMS] == [x for p in bt['labels'] for x in p] and texts == [(l1, l2) for _, _, l1, l2 in EQ_ITEMS],
          'labels: ' + ', '.join(f'{a}/{b}' for a, b in texts))
    rmax, rmin = u32s(lab['t_rmax'], n), u32s(lab['t_rmin'], n)
    sx = lambda v: v - (1 << 32) if v >= 1 << 31 else v                                               # noqa: E731
    check(rmax[:N_ITEMS] == bt['rmax'] and rmin[:N_ITEMS] == bt['rmin'],
          'rings: ' + ', '.join(f'{sx(a)}..{sx(b)}' for a, b in zip(rmin[N_ITEMS:], rmax[N_ITEMS:])))
    style = list(e0n[fo(lab['t_style'], n):fo(lab['t_style'], n) + n])
    check(style == bt['style'] + [2] * len(EQ_ITEMS), 'label style: two lines for the new items')
    lst = list(e0n[fo(lab['t_list'], 21):fo(lab['t_list'], 21) + 21])
    check(lst == bt['list'] + list(range(N_ITEMS, n)) + [0] and e0n[fo(ROWS, 1)] == 7,
          f'Ins/Outs: 7 rows {[lst[k:k + 3] for k in range(0, 21, 3)]}')
    for c, m in emulate(seg, lab, params):
        check(c, m)
    return ok, msgs


def pa_cstr(e0, segs, va):
    o = pa._e0_vaddr_to_foff(segs, va, 1)
    return e0[o:e0.index(b'\0', o)].decode()


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ('-h', '--help'):
        sys.exit(__doc__)
    base = os.path.abspath(sys.argv[1])
    arc, _ = pa.load_l6ia_from_any(base)
    assert pa.select_device(arc) is pa.EFFECTS_DSP, 'not an HX Effects image'
    info3 = pa.parse_entry3_full(bytes(pa.get_entry_swapped(arc, 3)))
    params = eq_params(info3)
    strings = info3['strings']
    assert [strings[s] for s in (SYM_FX9, SYM_HARNESS, SYM_MODELSLOT, SYM_BYPASS, SYM_EQ)] == \
        ['fx.9', 'HD2_AppFxHarnessStereo', 'modelSlot', 'bypassMode', 'HD2_EQParametricStereo']
    e0n, ch, seg, lab, bt = patch_e0(bytes(pa.get_entry_swapped(arc, 0)), params)
    out_arc, _, _ = l6ia.rebuild_archive(arc, {0: e0n})
    stem = os.path.splitext(os.path.basename(base))[0]
    image = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.hxf')
    open(image, 'wb').write(out_arc)
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'hxf.py'), 'pack', image, out, '--donor', STOCK],
                   check=True, capture_output=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'l6ia_verify.py'), image], capture_output=True, text=True)
    ok, msgs = check_image(arc, pa.load_l6ia_from_any(out)[0], ch, seg, lab, bt, params)
    ok &= 'ALL OK' in r.stdout
    print(('  ok   ' if 'ALL OK' in r.stdout else '  FAIL ') + 'every archive checksum holds (l6ia_verify)')
    print('\n'.join(msgs))
    print(f'\n{os.path.relpath(out, ROOT)}\nMD5 {hashlib.md5(open(out, "rb").read()).hexdigest()}\n' + ('verified ALL OK' if ok else 'PROBLEMS'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
