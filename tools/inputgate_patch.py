#!/usr/bin/env python3
"""Input gate with its settings: a Noise Gate (Stereo) in the first chain place, pre.0, straight after the input,
in every preset, outside the 9 block places (as the Global EQ is at the end), plus Gate On/Off, Threshold and Decay
as a row on Global Settings > Ins/Outs after the EQ, saved over power cycles. Study: docs/global-gate-findings.md.
Test image 1 (fixed -30 dB / 0.1 s, no settings) worked on the unit on 2026-12-07.

  Ins/Outs   row 7  EQ Level   | Reset EQ     | -              (Global EQ)
             row 8  Gate On/Off| Gate Thresh  | Gate Decay     (this)

Where the gate runs. The top-level DSP program runs input, pre.0..8, split, the two paths, join, post.0..8, output.
The app keeps four zones of nine entries (pre flow+0x7f8, ...; entry k at Z + 4 + 20k: {position handle, record, Z,
disable-param handle, flags}), filled once at start-up from the pre.0..8 symbol table, and a block goes to the entry
its location names. The gate keeps pre.0 by shifting the pre zone's handles by one: entry k gets pre.(k+1)'s
position and disable control for k = 0..7, entry 8 pre.0's (only a preset with all nine blocks before the split
reaches it; that block then replaces the gate until the next start-up). The app's records and flags are untouched.

The settings. All 15 DSP-global records (ids 150..164) are taken (Master Volume, the EQ's 13 values, Reset EQ), so
the gate's values get ids 165..167 with their records in this segment, and are saved packed into Reset EQ's record
(164), whose value nothing reads (the EQ code forces it to {bool, 0} when it fills the records, and a turn of the
Reset EQ knob does nothing): {int, 0x5A << 24 | on << 16 | (threshold + 96) << 8 | decay}. The stock code saves and
loads record 164 with the others. Values are whole steps: Threshold -96..0 dB (1 dB), Decay 1..100 (x 10 ms); the
gate gets them as floats from tables, and the screen shows text from tables ("-48dB", "500ms"). Defaults: Off,
-48 dB, 500 ms (the Noise Gate block's own threshold and decay).

Entry 0 changes (base: a build with the Global EQ and the capture names):
  0x280f93f2   `bl` -> hook: the Global EQ's set-up first (it was the bl's target), then the gate set-up
  0x280e9234   inner global setter (the EQ's `b.w`) -> set: 165..167 here; 164 from the boot restore (source 8):
               the saved packed value back into the records and the gate; every other call to the EQ's code as before
  0x280c744c   boot restore loop start (the EQ's `b.w`) -> restore: keeps record 164's loaded value (before the EQ's
               fill clears it), then the EQ's code as before
  0x280e98b8   global get: 165..167 here, otherwise stock (cmp.w r0, #0x17e; on at 0x280e98bc)
  0x280e99a0   global range: 165..167 here, otherwise stock (cmp r0, #0xcb; push {r3, r4, r5, lr}; on at 0x280e99a4)
  0x280e98f0   global reset to default (a knob press): 165..167 here, otherwise stock (push {r4, lr}; cmp r1, #0x88)
  Master Volume's value-text word (0x290400c8, was the EQ's text code): 165..167 here, others to the EQ's code
  Global Settings: Ins/Outs rows 7 -> 8; the item tables (now in the EQ segment, 50 items) copied here with 3 more
               items (50..52) and their references repointed; the Ins/Outs list with row 8 added

Gate set-up (end of the DSP set-up, flow 0): no pre entry may hold a record or flags (step 0x40 otherwise);
getChild(root, fx.10) -> slot; create + bind HD2_AppFxHarnessStereo; getChild(slot, modelSlot) -> ms; create + bind
HD2_GateNoiseGateStereo; getParam bypassMode (slot), Threshold, Decay (ms); the values to the gate; link pre.0 to
fx.10, enable pre.0; shift the pre zone. State for the memory window (`tools/memwin.py peek 0x29044000 0xc4`):
'GAT2', step (12 = all done), result, pre size, busy, pre.0 handles, slot, ms, the three parameter handles, the
loaded record-164 value, restores seen; then the three records.

usage: .venv/bin/python tools/inputgate_patch.py BASE.hxf
Writes build/<base>_Gate.hxf and checks it (only Entry 0 differs, only the hook sites, the tables' references and
the rows byte outside its header and the new segment; every hook emulated with unicorn against stand-ins; every
archive checksum holds).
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
import globaleq_settings_patch as geq  # noqa: E402
from amps_group import add_segment  # noqa: E402
from thumb1 import bl_bytes  # noqa: E402
from globaleq_settings_patch import Asm2, bw_bytes  # noqa: E402

STOCK = os.path.join(ROOT, 'firmware', 'HX_Effects_v3.80.0_0xd97239907.hxf')
SEG_VA = 0x29044000
EQ_SEG = 0x29042000
SUFFIX = '_Gate'
MAGIC = 0x32544147             # 'GAT2'

GET_CHILD, GET_PARAM, CREATE, BIND, LINK, SET = 0x280ECBF4, 0x280ECC3C, 0x280ECC30, 0x280ECC74, 0x280ECC7C, 0x280ECC84
API = {GET_CHILD: 'getChild', GET_PARAM: 'getParam', CREATE: 'create', BIND: 'bind', LINK: 'link', SET: 'set'}
CTX_GLOBAL = 0x281A1708
FLOW_COUNT, ROOT_OFF, PRE_SIZE, PRE0, ENTRY = 0x6EE8, 0xB18, 0xB08, 0x7F8 + 4, 20
SYM = {'fx.10': 0xFB7, 'HD2_AppFxHarnessStereo': 0xC5A, 'modelSlot': 0x915, 'bypassMode': 0x918,
       'HD2_GateNoiseGateStereo': 0x936, 'Threshold': 0x151, 'Decay': 0xE5}
T_BOOL, T_INT, T_FLOAT = 1, 2, 3
BUSY_STEP = 0x40
D, REC = 0x2819EDA4, 0x2C                       # DSP global records (150 first)
REC164 = D + REC * 14
DIRTY = 0x2819F040                              # + 6
SRC_KNOB, SRC_RESTORE = 1, 8

# sites
SETUP_SITE = 0x280F93F2                          # bl <EQ set-up>
SET_SITE = 0x280E9234                            # b.w <EQ set>
RESTORE_SITE = 0x280C744C                        # b.w <EQ restore>
GET_SITE, GET_STOCK, GET_RESUME = 0x280E98B8, bytes.fromhex('b0f5bf7f'), 0x280E98BC
RANGE_SITE, RANGE_STOCK, RANGE_RESUME = 0x280E99A0, bytes.fromhex('cb2838b5'), 0x280E99A4
RESET_SITE, RESET_STOCK, RESET_RESUME = 0x280E98F0, bytes.fromhex('10b58829'), 0x280E98F4
MV_FMT_WORD = 0x290400C8
ROWS, ROWS_OLD, ROWS_NEW = 0x280A3F00, 7, 8
N_OLD = 50

# the gate's settings: (id, type, min, max, default, label 1, label 2)
ID_ON, ID_THR, ID_DEC = 165, 166, 167
ITEMS = [(ID_ON, T_BOOL, 0, 1, 0, 'Gate', 'On/Off'),
         (ID_THR, T_INT, -96, 0, -48, 'Gate', 'Thresh'),
         (ID_DEC, T_INT, 1, 100, 50, 'Gate', 'Decay')]
PACK_MARK = 0x5A               # below 0x80: a positive int in the file
# Gate image 7ef06c51 (2026-12-07) stored it as {bool, ...}: the file keeps a bool as true / false, so it came back as 1
THR_TXT = [f'{i - 96}dB' for i in range(97)]
DEC_TXT = ['-'] + [f'{i * 10}ms' for i in range(1, 101)]
f32 = lambda x: struct.unpack('<I', struct.pack('<f', x))[0]  # noqa: E731
THR_F = [f32(float(i - 96)) for i in range(97)]
DEC_F = [f32(i * 0.01) for i in range(101)]

# state offsets
O = dict(magic=0, step=4, result=8, presize=0xC, busy=0x10, pos0=0x14, dis0=0x18, slot=0x1C, ms=0x20,
         h_bypass=0x24, h_thr=0x28, h_dec=0x2C, captured=0x30, restores=0x34)
RECS = 0x40


def rec(i):
    return SEG_VA + RECS + REC * (i - ID_ON)


def pack(on, thr, dec):
    return PACK_MARK << 24 | on << 16 | (thr + 96) << 8 | dec


def u(x):
    return x & 0xFFFFFFFF


def segment(old, addr=None):
    """old: {eq_setup, eq_set, eq_restore, eq_fmt, tables}; addr: the labels of a first pass (None: placeholders)."""
    A = addr or {}
    at = lambda name: A.get(name, SEG_VA)                                                         # noqa: E731
    a = Asm2(SEG_VA)
    a.word('magic', MAGIC)
    for n in ('step', 'result', 'presize', 'busy', 'pos0', 'dis0', 'slot', 'ms', 'h_bypass', 'h_thr', 'h_dec',
              'captured', 'restores', 'pad0', 'pad1'):
        a.word('st_' + n, 0)
    assert a.size == RECS
    for i, typ, lo, hi, dflt, *_ in ITEMS:
        a.label(f'rec{i}')
        a.data(struct.pack('<IBxxxI', 0, typ, u(dflt)) + struct.pack('<12xBxxxIIII', typ, 0, u(lo), u(hi), u(dflt)))
    pools = []

    def pool(prefix):
        P = {}
        pools.append(P)

        def lit(reg, key, value):
            name = f'{prefix}_{key}'
            P[name] = value
            a.ldr_lit(reg, name)

        def flush():
            a.align4()
            for name, v in P.items():
                a.word(name, v)
        return lit, flush

    # ---- hook: bl from 0x280f93f2 (r5 = context, r4 the caller's status, kept) --------------------------------
    lit, flush = pool('h')
    a.label('hook')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(24)                           # [0] create's 5th argument, [4] out, [8] slot, [12] modelSlot, [16] value
    a.bl(old['eq_setup'])
    a.movs_i(4, 0)
    a.ldr(6, 5, 0)                         # flow 0
    lit(0, 'flow_count', FLOW_COUNT)
    a.adds_r(0, 6, 0)
    a.ldrb(0, 0, 0)
    a.cmp_i(0, 0)
    a.far('eq', 'h_out')
    lit(3, 'state', SEG_VA)
    lit(0, 'presize_off', PRE_SIZE)
    a.adds_r(0, 6, 0)
    a.ldr(0, 0, 0)
    a.str(0, 3, O['presize'])
    lit(1, 'pre0', PRE0)
    a.adds_r(1, 6, 1)
    a.ldr(0, 1, 0)
    a.str(0, 3, O['pos0'])
    a.ldr(0, 1, 0xC)
    a.str(0, 3, O['dis0'])
    a.movs_i(0, 0)
    a.movs_i(2, 9)
    a.label('h_busy_loop')
    a.ldr(7, 1, 4)
    a.orrs(0, 7)
    a.ldr(7, 1, 0x10)
    a.orrs(0, 7)
    a.adds_i(1, ENTRY)
    a.subs_i(2, 1)
    a.bcc('ne', 'h_busy_loop')
    a.str(0, 3, O['busy'])
    a.cmp_i(0, 0)
    a.bcc('eq', 'h_free')
    a.movs_i(4, BUSY_STEP)
    a.movs_i(0, 0)
    a.b('h_out')
    a.label('h_free')
    a.ldr(7, 5, 0xC)
    a.adds_i(7, 4)                         # api

    def call(fn, r1, r2, r3, stack0=False):
        a.adds_i(4, 1)
        if stack0:
            a.movs_i(0, 0)
            a.str_sp(0, 0)
        for reg, (kind, v) in ((1, r1), (2, r2)):
            if kind == 'sp':
                a.ldr_sp(reg, v)
            elif kind == 'lit':
                lit(reg, f'v{v:x}', v)
            elif kind == 'root':
                lit(reg, 'root_off', ROOT_OFF)
                a.adds_r(reg, 6, reg)
                a.ldr(reg, reg, 0)
            elif kind == 'state':
                lit(reg, 'state', SEG_VA)
                a.ldr(reg, reg, v)
        if r3 is not None:
            kind, v = r3
            if kind == 'sp':
                a.mov(3, 13)
                a.adds_i(3, v)
            else:
                lit(3, 'state', SEG_VA)
                a.adds_i(3, v)
        a.mov(0, 7)
        a.bl(fn)
        a.cmp_i(0, 0)
        a.far('lt', 'h_out')

    call(GET_CHILD, ('root', 0), ('lit', SYM['fx.10']), ('sp', 8))                       # 1 slot
    call(CREATE, ('sp', 8), ('lit', SYM['HD2_AppFxHarnessStereo']), ('sp', 4), True)      # 2
    call(BIND, ('sp', 8), ('sp', 4), None)                                                # 3
    call(GET_CHILD, ('sp', 8), ('lit', SYM['modelSlot']), ('sp', 12))                     # 4 modelSlot
    call(CREATE, ('sp', 12), ('lit', SYM['HD2_GateNoiseGateStereo']), ('sp', 4), True)    # 5
    call(BIND, ('sp', 12), ('sp', 4), None)                                               # 6
    call(GET_PARAM, ('sp', 8), ('lit', SYM['bypassMode']), ('state', O['h_bypass']))      # 7
    call(GET_PARAM, ('sp', 12), ('lit', SYM['Threshold']), ('state', O['h_thr']))         # 8
    call(GET_PARAM, ('sp', 12), ('lit', SYM['Decay']), ('state', O['h_dec']))             # 9
    lit(3, 'state', SEG_VA)
    a.ldr_sp(0, 12)
    a.str(0, 3, O['ms'])
    a.ldr_sp(0, 8)
    a.str(0, 3, O['slot'])
    a.bl(at('apply'))                      # the values (defaults at this point) to the gate
    call(LINK, ('state', O['pos0']), ('sp', 8), None)                                     # 10 pre.0 runs fx.10
    a.movs_i(0, T_BOOL)
    a.mov(1, 13)
    a.strb(0, 1, 16)
    a.movs_i(0, 0)
    a.str_sp(0, 20)
    call(SET, ('root', 0), ('state', O['dis0']), ('sp', 16))                              # 11 pre.0 enabled
    a.adds_i(4, 1)                         # 12: shift the pre zone
    lit(0, 'pre0', PRE0)
    a.adds_r(0, 6, 0)
    for _ in range(8):
        a.ldr(1, 0, ENTRY)
        a.str(1, 0, 0)
        a.ldr(1, 0, ENTRY + 0xC)
        a.str(1, 0, 0xC)
        a.adds_i(0, ENTRY)
    lit(3, 'state', SEG_VA)
    a.ldr(1, 3, O['pos0'])
    a.str(1, 0, 0)
    a.ldr(1, 3, O['dis0'])
    a.str(1, 0, 0xC)
    a.movs_i(0, 0)
    a.label('h_out')
    lit(1, 'state', SEG_VA)
    a.str(4, 1, O['step'])
    a.str(0, 1, O['result'])
    a.add_sp(24)
    a.pop(4, 5, 6, 7, 'pc')
    flush()

    # ---- apply(): the three records to the gate (nothing before the set-up got the handles); keeps r4..r7 ----
    lit, flush = pool('ap')
    a.label('apply')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(8)
    lit(5, 'state', SEG_VA)
    a.ldr(0, 5, O['slot'])
    a.cmp_i(0, 0)
    a.far('eq', 'ap_out')
    lit(7, 'ctx_global', CTX_GLOBAL)
    a.ldr(7, 7, 0)
    a.ldr(7, 7, 0xC)
    a.adds_i(7, 4)                         # api
    lit(6, 'recs', SEG_VA + RECS)
    # bypassMode {int, on ? 0 : 3}
    a.movs_i(0, T_INT)
    a.mov(1, 13)
    a.strb(0, 1, 0)
    a.ldr(0, 6, 8)                         # On/Off's value
    a.movs_i(1, 0)
    a.cmp_i(0, 0)
    a.bcc('ne', 'ap_on')
    a.movs_i(1, 3)
    a.label('ap_on')
    a.str_sp(1, 4)
    a.ldr(1, 5, O['slot'])
    a.ldr(2, 5, O['h_bypass'])
    a.mov(3, 13)
    a.mov(0, 7)
    a.bl(SET)
    # Threshold: thr_f[value + 96]
    a.ldr(0, 6, REC + 8)
    a.adds_i(0, 96)
    a.cmp_i(0, 96)
    a.bcc('hi', 'ap_dec')                  # out of range (unsigned): leave it
    a.lsls_i(0, 0, 2)
    lit(1, 'thr_f', at('thr_f'))
    a.adds_r(1, 1, 0)
    a.ldr(0, 1, 0)
    a.str_sp(0, 4)
    a.movs_i(0, T_FLOAT)
    a.mov(1, 13)
    a.strb(0, 1, 0)
    a.ldr(1, 5, O['ms'])
    a.ldr(2, 5, O['h_thr'])
    a.mov(3, 13)
    a.mov(0, 7)
    a.bl(SET)
    a.label('ap_dec')                      # Decay: dec_f[value], 1..100
    a.ldr(0, 6, 2 * REC + 8)
    a.subs_i(0, 1)
    a.cmp_i(0, 99)
    a.bcc('hi', 'ap_out')
    a.adds_i(0, 1)
    a.lsls_i(0, 0, 2)
    lit(1, 'dec_f', at('dec_f'))
    a.adds_r(1, 1, 0)
    a.ldr(0, 1, 0)
    a.str_sp(0, 4)
    a.movs_i(0, T_FLOAT)
    a.mov(1, 13)
    a.strb(0, 1, 0)
    a.ldr(1, 5, O['ms'])
    a.ldr(2, 5, O['h_dec'])
    a.mov(3, 13)
    a.mov(0, 7)
    a.bl(SET)
    a.label('ap_out')
    a.add_sp(8)
    a.pop(4, 5, 6, 7, 'pc')
    flush()

    # ---- packit(): the three records into record 164 {int, packed}; keeps r4..r7 ----
    lit, flush = pool('pk')
    a.label('packit')
    a.push(4, 'lr')
    lit(3, 'recs', SEG_VA + RECS)
    a.ldr(0, 3, 2 * REC + 8)               # decay
    a.ldr(1, 3, REC + 8)                   # threshold
    a.adds_i(1, 96)
    a.lsls_i(1, 1, 8)
    a.orrs(0, 1)
    a.ldr(1, 3, 8)                         # on
    a.lsls_i(1, 1, 16)
    a.orrs(0, 1)
    a.movs_i(1, PACK_MARK)
    a.lsls_i(1, 1, 24)
    a.orrs(0, 1)
    lit(3, 'rec164', REC164)
    a.str(0, 3, 8)
    a.movs_i(0, T_INT)
    a.strb(0, 3, 4)
    a.pop(4, 'pc')
    flush()

    # ---- set: the inner global setter's start (r0 ctx, r1 id, r2 -> {type, value}, r3 source), by b.w --------
    lit, flush = pool('s')
    a.label('set')
    a.cmp_i(1, 164)
    a.bcc('eq', 's_164')
    a.bcc('lo', 's_eq')
    a.cmp_i(1, ID_DEC)
    a.bcc('ls', 's_ours')
    a.label('s_eq')
    a.bw(old['eq_set'])                    # the EQ's code (and through it the stock setter), registers untouched
    a.label('s_164')
    a.cmp_i(3, SRC_RESTORE)
    a.bcc('ne', 's_eq')
    # the boot restore's set of 164: the value loaded from the file (kept by `restore`) into the records
    a.push(4, 5, 6, 7, 'lr')
    lit(5, 'state', SEG_VA)
    a.ldr(0, 5, O['restores'])
    a.adds_i(0, 1)
    a.str(0, 5, O['restores'])
    a.ldr(0, 5, O['captured'])
    a.lsrs_i(1, 0, 24)
    a.cmp_i(1, PACK_MARK)
    a.bcc('ne', 's_164_done')              # nothing saved yet: the defaults stay
    a.lsrs_i(1, 0, 16)                     # on: bits 16..23, 0 or 1
    a.lsls_i(1, 1, 24)
    a.lsrs_i(1, 1, 24)
    a.cmp_i(1, 1)
    a.bcc('hi', 's_164_done')
    a.lsrs_i(2, 0, 8)                      # threshold + 96: 0..96
    a.lsls_i(2, 2, 24)
    a.lsrs_i(2, 2, 24)
    a.cmp_i(2, 96)
    a.bcc('hi', 's_164_done')
    a.lsls_i(3, 0, 24)                     # decay: 1..100
    a.lsrs_i(3, 3, 24)
    a.subs_i(3, 1)
    a.cmp_i(3, 99)
    a.bcc('hi', 's_164_done')
    a.adds_i(3, 1)
    lit(0, 'recs', SEG_VA + RECS)
    a.str(1, 0, 8)
    a.subs_i(2, 96)
    a.str(2, 0, REC + 8)
    a.str(3, 0, 2 * REC + 8)
    a.label('s_164_done')
    a.bl(at('apply'))
    a.bl(at('packit'))                     # record 164 holds the values again (the EQ's fill cleared it)
    a.movs_i(0, 0)
    a.pop(4, 5, 6, 7, 'pc')
    a.label('s_ours')
    a.push(4, 5, 6, 7, 'lr')
    a.bl(at('set_core'))
    a.pop(4, 5, 6, 7, 'pc')
    flush()

    # ---- set_core(r1 id 165..167, r2 -> {type, value}, r3 source) -> 0; keeps r4..r7 ----
    lit, flush = pool('sc')
    a.label('set_core')
    a.push(4, 5, 6, 7, 'lr')
    a.mov(6, 3)                            # source
    a.subs_i(1, ID_ON)
    a.movs_i(0, REC)
    a.muls(1, 0)
    lit(4, 'recs', SEG_VA + RECS)
    a.adds_r(4, 4, 1)                      # r4 = record
    a.ldrb(0, 2, 0)
    a.ldrb(1, 4, 0x18)
    a.cmp_r(0, 1)
    a.bcc('ne', 'sc_ret')                  # wrong type: ignore
    a.ldr(0, 2, 4)
    a.ldr(1, 4, 0x20)
    a.cmp_r(0, 1)
    a.bcc('lt', 'sc_ret')                  # below min: ignore
    a.ldr(1, 4, 0x24)
    a.cmp_r(0, 1)
    a.bcc('gt', 'sc_ret')                  # above max: ignore
    a.str(0, 4, 8)
    a.ldrb(0, 2, 0)
    a.strb(0, 4, 4)
    a.bl(at('apply'))
    a.bl(at('packit'))
    a.cmp_i(6, SRC_KNOB)
    a.bcc('ne', 'sc_ret')                  # only the knob (and a press) saves, as for the EQ
    lit(0, 'dirty', DIRTY)
    a.movs_i(1, 1)
    a.strb(1, 0, 6)
    a.label('sc_ret')
    a.movs_i(0, 0)
    a.pop(4, 5, 6, 7, 'pc')
    flush()

    # ---- restore: the boot restore loop's start (by b.w): keep record 164's loaded value, then the EQ's code ----
    lit, flush = pool('r')
    a.label('restore')
    a.push(0, 1)
    lit(0, 'rec164', REC164)
    a.ldr(0, 0, 8)
    lit(1, 'state', SEG_VA)
    a.str(0, 1, O['captured'])
    a.pop(0, 1)
    a.bw(old['eq_restore'])
    flush()

    # ---- get (by b.w from 0x280e98b8; r0 id, r1 -> out {type, value}) ----
    lit, flush = pool('g')
    a.label('get')
    a.cmp_i(0, ID_ON)
    a.bcc('lo', 'g_stock')
    a.cmp_i(0, ID_DEC)
    a.bcc('hi', 'g_stock')
    a.subs_i(0, ID_ON)
    a.movs_i(2, REC)
    a.muls(0, 2)
    lit(2, 'recs', SEG_VA + RECS)
    a.adds_r(2, 2, 0)
    a.ldrb(0, 2, 4)
    a.strb(0, 1, 0)
    a.ldr(0, 2, 8)
    a.str(0, 1, 4)
    a.movs_i(0, 0)
    a.bx(14)
    a.label('g_stock')
    a.raw(GET_STOCK)
    a.bw(GET_RESUME)
    flush()

    # ---- range (by b.w from 0x280e99a0; r0 id, r1 -> out, the 32-byte info) ----
    lit, flush = pool('rg')
    a.label('range')
    a.cmp_i(0, ID_ON)
    a.bcc('lo', 'rg_stock')
    a.cmp_i(0, ID_DEC)
    a.bcc('hi', 'rg_stock')
    a.subs_i(0, ID_ON)
    a.movs_i(2, REC)
    a.muls(0, 2)
    lit(2, 'recs', SEG_VA + RECS + 0xC)
    a.adds_r(2, 2, 0)
    a.movs_i(3, 0)
    a.label('rg_loop')
    a.ldr(0, 2, 0)
    a.str(0, 1, 0)
    a.adds_i(2, 4)
    a.adds_i(1, 4)
    a.adds_i(3, 4)
    a.cmp_i(3, 32)
    a.bcc('lo', 'rg_loop')
    a.movs_i(0, 0)
    a.bx(14)
    a.label('rg_stock')
    a.raw(RANGE_STOCK)
    a.bw(RANGE_RESUME)
    flush()

    # ---- reset to default (by b.w from 0x280e98f0; r0 ctx, r1 id, r2 source) ----
    lit, flush = pool('rd')
    a.label('reset')
    a.cmp_i(1, ID_ON)
    a.bcc('lo', 'rd_stock')
    a.cmp_i(1, ID_DEC)
    a.bcc('hi', 'rd_stock')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(8)
    a.mov(3, 2)                            # source
    a.mov(0, 1)
    a.subs_i(0, ID_ON)
    a.movs_i(2, REC)
    a.muls(0, 2)
    lit(2, 'recs', SEG_VA + RECS)
    a.adds_r(2, 2, 0)
    a.ldrb(0, 2, 0x18)
    a.mov(4, 13)
    a.strb(0, 4, 0)
    a.ldr(0, 2, 0x28)
    a.str_sp(0, 4)
    a.mov(2, 13)
    a.bl(at('set_core'))
    a.add_sp(8)
    a.pop(4, 5, 6, 7, 'pc')
    a.label('rd_stock')
    a.raw(RESET_STOCK)
    a.bw(RESET_RESUME)
    flush()

    # ---- value text (from Master Volume's formatter hook: r0 id, r1 -> value, r2 length, ip buffer; the
    # formatter's frame push {r4, lr}; sub sp, #0x10) ----
    lit, flush = pool('t')
    a.label('fmt')
    a.cmp_i(0, ID_ON)
    a.bcc('lo', 't_eq')
    a.cmp_i(0, ID_DEC)
    a.bcc('ls', 't_ours')
    a.label('t_eq')
    lit(3, 'eq_fmt', old['eq_fmt'])
    a.bx(3)
    a.label('t_ours')
    a.ldr(3, 1, 4)                         # the value
    a.cmp_i(0, ID_ON)
    a.bcc('ne', 't_not_on')
    lit(1, 'txt_on', at('txt_on'))
    a.cmp_i(3, 0)
    a.bcc('ne', 't_copy')
    lit(1, 'txt_off', at('txt_off'))
    a.b('t_copy')
    a.label('t_not_on')
    a.cmp_i(0, ID_THR)
    a.bcc('ne', 't_dec')
    a.adds_i(3, 96)
    a.cmp_i(3, 96)
    a.bcc('hi', 't_dash')
    lit(1, 'thr_txt', at('thr_txt'))
    a.b('t_index')
    a.label('t_dec')
    a.subs_i(3, 1)
    a.cmp_i(3, 99)
    a.bcc('hi', 't_dash')
    a.adds_i(3, 1)
    lit(1, 'dec_txt', at('dec_txt'))
    a.label('t_index')
    a.lsls_i(3, 3, 3)                      # 8 bytes a text
    a.adds_r(1, 1, 3)
    a.b('t_copy')
    a.label('t_dash')
    lit(1, 'txt_dash', at('txt_dash'))
    a.label('t_copy')                      # r1 -> text, r2 length, ip buffer
    a.mov(0, 12)
    a.subs_i(2, 1)
    a.bcc('lt', 't_end')
    a.label('t_loop')
    a.ldrb(3, 1, 0)
    a.cmp_i(2, 0)
    a.bcc('ne', 't_ok')
    a.movs_i(3, 0)
    a.label('t_ok')
    a.strb(3, 0, 0)
    a.cmp_i(3, 0)
    a.bcc('eq', 't_end')
    a.adds_i(0, 1)
    a.adds_i(1, 1)
    a.subs_i(2, 1)
    a.b('t_loop')
    a.label('t_end')
    a.movs_i(0, 0)
    a.add_sp(0x10)
    a.pop(4, 'pc')
    flush()
    a.label('code_end')

    # ---- data ----
    a.align4()
    a.label('thr_f')
    a.data(struct.pack('<97I', *THR_F))
    a.label('dec_f')
    a.data(struct.pack('<101I', *DEC_F))
    a.label('thr_txt')
    a.data(b''.join(t.encode().ljust(8, b'\0') for t in THR_TXT))
    a.label('dec_txt')
    a.data(b''.join(t.encode().ljust(8, b'\0') for t in DEC_TXT))
    strings = {}
    for t in ['On', 'Off', '-'] + [x for it in ITEMS for x in it[5:7]]:
        if t not in strings:
            strings[t] = f'str{len(strings)}'
            a.align4()
            a.label(strings[t])
            a.data(t.encode() + b'\0')
    a.align4()
    # Global Settings tables: the 50 items now there, plus ours
    T = old['tables']
    n = N_OLD + len(ITEMS)
    a.label('t_ids')
    a.data(struct.pack(f'<{N_OLD}I', *T['ids']) + b''.join(struct.pack('<I', typ << 16 | i) for i, typ, *_ in ITEMS))
    a.label('t_labels')
    a.data(b''.join(struct.pack('<2I', *lv) for lv in T['labels']) +
           b''.join(struct.pack('<2I', at(strings[l1]), at(strings[l2])) for *_, l1, l2 in ITEMS))
    a.label('t_rmax')
    a.data(struct.pack(f'<{N_OLD}I', *T['rmax']) + b''.join(struct.pack('<I', u(hi)) for _, _, lo, hi, *__ in ITEMS))
    a.label('t_rmin')
    a.data(struct.pack(f'<{N_OLD}I', *T['rmin']) + b''.join(struct.pack('<I', u(lo)) for _, _, lo, hi, *__ in ITEMS))
    a.label('t_style')
    a.data(bytes(T['style']) + bytes([2] * len(ITEMS)))
    a.align4()
    a.label('t_list')
    a.data(bytes(T['list'][:3 * ROWS_OLD]) + bytes(range(N_OLD, n)) + b'\0' * 4)
    a.align4()
    lab = dict(a.labels)
    lab['txt_on'], lab['txt_off'], lab['txt_dash'] = lab[strings['On']], lab[strings['Off']], lab[strings['-']]
    return a.bytes(), lab


def build_segment(old):
    _, lab1 = segment(old)
    seg, lab = segment(old, lab1)
    assert lab == lab1
    seg2, _ = segment(old, lab)
    assert seg2 == seg
    return seg, lab


def bl_target(code, at):
    ins = list(capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB).disasm(code, at))
    if len(ins) != 1 or ins[0].mnemonic not in ('bl', 'b.w'):
        return None
    return int(ins[0].op_str[1:], 16)


def read_old(e0, segs):
    fo = lambda va, n=4: pa._e0_vaddr_to_foff(segs, va, n)                                      # noqa: E731
    u32 = lambda va: struct.unpack_from('<I', e0, fo(va))[0]                                     # noqa: E731
    old = {'eq_setup': bl_target(e0[fo(SETUP_SITE):fo(SETUP_SITE) + 4], SETUP_SITE),
           'eq_set': bl_target(e0[fo(SET_SITE):fo(SET_SITE) + 4], SET_SITE),
           'eq_restore': bl_target(e0[fo(RESTORE_SITE):fo(RESTORE_SITE) + 4], RESTORE_SITE),
           'eq_fmt': u32(MV_FMT_WORD)}
    for k in ('eq_setup', 'eq_set', 'eq_restore'):
        if old[k] is None or not EQ_SEG <= old[k] < EQ_SEG + 0x1000:
            sys.exit(f'inputgate_patch: {k} is not in the Global EQ segment; build on a GlobalEQ image')
    if not EQ_SEG <= old['eq_fmt'] < EQ_SEG + 0x1000:
        sys.exit('inputgate_patch: Master Volume\'s text word does not point at the EQ\'s text code')
    if e0[fo(ROWS, 1)] != ROWS_OLD:
        sys.exit(f'inputgate_patch: Ins/Outs has {e0[fo(ROWS, 1)]} rows, expected {ROWS_OLD}')
    refs = {key: [u32(r) for r in rs] for key, (_, rs) in geq.REFS.items()}
    for key, vals in refs.items():
        if len(set(vals)) != 1 or not EQ_SEG <= vals[0] < EQ_SEG + 0x1000:
            sys.exit(f'inputgate_patch: the {key} table references are not the EQ segment\'s')
    t = {k: v[0] for k, v in refs.items()}
    old['tables'] = {'ids': [u32(t['ids'] + 4 * k) for k in range(N_OLD)],
                     'labels': [(u32(t['labels'] + 8 * k), u32(t['labels'] + 8 * k + 4)) for k in range(N_OLD)],
                     'rmax': [u32(t['rmax'] + 4 * k) for k in range(N_OLD)],
                     'rmin': [u32(t['rmin'] + 4 * k) for k in range(N_OLD)],
                     'style': list(e0[fo(t['style'], N_OLD):fo(t['style'], N_OLD) + N_OLD]),
                     'list': list(e0[fo(t['list'], 21):fo(t['list'], 21) + 21])}
    old['table_addrs'] = t
    ids = [v & 0xFFFF for v in old['tables']['ids']]
    if ids[36:] != [i for i, *_ in geq.EQ_ITEMS] or old['tables']['list'][18:21] != [48, 49, 0]:
        sys.exit('inputgate_patch: the item tables are not the Global EQ\'s (50 items, row 7 = 48, 49, -)')
    return old


def changes(e0, segs):
    old = read_old(e0, segs)
    seg, lab = build_segment(old)
    w = lambda v: struct.pack('<I', v)                                                           # noqa: E731
    fo = lambda va, n=4: pa._e0_vaddr_to_foff(segs, va, n)                                      # noqa: E731
    cur = lambda va, n=4: bytes(e0[fo(va, n):fo(va, n) + n])                                     # noqa: E731
    ch = [(SETUP_SITE, cur(SETUP_SITE), bl_bytes(SETUP_SITE, lab['hook']), 'DSP set-up end: the EQ, then the gate'),
          (SET_SITE, cur(SET_SITE), bw_bytes(SET_SITE, lab['set']), 'inner setter: 165..167, 164 at restore, else the EQ'),
          (RESTORE_SITE, cur(RESTORE_SITE), bw_bytes(RESTORE_SITE, lab['restore']), 'restore start: keep 164, then the EQ'),
          (GET_SITE, GET_STOCK, bw_bytes(GET_SITE, lab['get']), 'global get: 165..167'),
          (RANGE_SITE, RANGE_STOCK, bw_bytes(RANGE_SITE, lab['range']), 'global range: 165..167'),
          (RESET_SITE, RESET_STOCK, bw_bytes(RESET_SITE, lab['reset']), 'reset to default: 165..167'),
          (MV_FMT_WORD, w(old['eq_fmt']), w(lab['fmt'] | 1), 'value text: 165..167, others to the EQ\'s'),
          (ROWS, bytes([ROWS_OLD]), bytes([ROWS_NEW]), f'Ins/Outs rows {ROWS_OLD} -> {ROWS_NEW}')]
    new = {'ids': lab['t_ids'], 'labels': lab['t_labels'], 'style': lab['t_style'], 'rmax': lab['t_rmax'],
           'rmin': lab['t_rmin'], 'list': lab['t_list']}
    for key, (_, refs) in geq.REFS.items():
        for r in refs:
            ch.append((r, w(old['table_addrs'][key]), w(new[key]), f'{key} table reference -> this segment'))
    return ch, seg, lab, old


def patch_e0(e0):
    e0 = bytearray(e0)
    segs = pa._parse_e0_segments_any(e0)
    if any(s[3] <= SEG_VA < s[3] + s[2] for s in segs):
        sys.exit(f'inputgate_patch: {SEG_VA:#x} is already used by a segment')
    ch, seg, lab, old = changes(bytes(e0), segs)
    for va, before, after, what in ch:
        o = pa._e0_vaddr_to_foff(segs, va, len(before))
        if bytes(e0[o:o + len(before)]) != before:
            sys.exit(f'inputgate_patch: unexpected bytes at {va:#x} ({what})')
        e0[o:o + len(after)] = after
    return add_segment(bytes(e0), SEG_VA, seg), ch, seg, lab, old


# ---- checks --------------------------------------------------------------------------------------------------------

def emulator(seg, lab, old):
    """An emulated Cortex-M with the segment, stand-ins for the DSP API and for every place the hooks go on to."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
    from unicorn import arm_const as R
    REG = [R.UC_ARM_REG_R0, R.UC_ARM_REG_R1, R.UC_ARM_REG_R2, R.UC_ARM_REG_R3, R.UC_ARM_REG_R4, R.UC_ARM_REG_R5,
           R.UC_ARM_REG_R6, R.UC_ARM_REG_R7, R.UC_ARM_REG_R8, R.UC_ARM_REG_R9, R.UC_ARM_REG_R10, R.UC_ARM_REG_R11]
    CTX, FLOWS, STACK, H = 0x40000, 0x100000, 0x80000, 0x20000
    names = {'root': 0x1001, 'slot': 0x2002, 'harness': 0x3003, 'ms': 0x4004, 'gate': 0x5005,
             'h_bypass': 0x6006, 'h_thr': 0x7007, 'h_dec': 0x7117}
    pos = [0x8000 + k for k in range(9)]
    dis = [0x9000 + k for k in range(9)]
    outs = {(GET_CHILD, SYM['fx.10']): 'slot', (GET_CHILD, SYM['modelSlot']): 'ms',
            (CREATE, SYM['HD2_AppFxHarnessStereo']): 'harness', (CREATE, SYM['HD2_GateNoiseGateStereo']): 'gate',
            (GET_PARAM, SYM['bypassMode']): 'h_bypass', (GET_PARAM, SYM['Threshold']): 'h_thr',
            (GET_PARAM, SYM['Decay']): 'h_dec'}
    ends = {old['eq_setup']: 'eq_setup', old['eq_set']: 'eq_set', old['eq_restore']: 'eq_restore',
            old['eq_fmt'] & ~1: 'eq_fmt', GET_RESUME: 'get_resume', RANGE_RESUME: 'range_resume',
            RESET_RESUME: 'reset_resume'}

    class E:
        def __init__(self, fail_at=None, busy=None, flows=1):
            mu = self.mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
            mu.mem_map(SEG_VA, 0x10000)
            mu.mem_write(SEG_VA, seg)
            for base in (EQ_SEG, 0x280EC000, 0x280E9000, 0x280C7000):
                mu.mem_map(base, 0x1000)
                mu.mem_write(base, b'\x70\x47' * 0x800)
            mu.mem_map(0, 0x200000)
            mu.mem_map(0x2819E000, 0x2000)
            mu.mem_map(CTX_GLOBAL & ~0xFFF, 0x1000)
            mu.mem_write(CTX_GLOBAL, struct.pack('<I', CTX))
            mu.mem_write(CTX, struct.pack('<4I', FLOWS, 0, 0, 0x7770))
            mu.mem_write(FLOWS + ROOT_OFF, struct.pack('<I', names['root']))
            for k in range(9):
                rec_, fl = (0xABCD, 6) if busy == k else (0, 0)
                mu.mem_write(FLOWS + PRE0 + ENTRY * k, struct.pack('<5I', pos[k], rec_, FLOWS + 0x7F8, dis[k], fl))
            mu.mem_write(FLOWS + FLOW_COUNT, bytes([flows]))
            self.calls, self.reached, self.fail_at = [], [], fail_at

            def api(uc, addr, size, d):
                r = [uc.reg_read(x) for x in REG[:4]]
                val = tuple(struct.unpack('<BxxxI', bytes(uc.mem_read(r[3], 8)))) if addr == SET else None
                st0 = struct.unpack('<I', bytes(uc.mem_read(uc.reg_read(R.UC_ARM_REG_SP), 4)))[0]
                self.calls.append((addr, r[0], r[1], r[2], val, st0))
                res = 0
                if self.fail_at is not None and len(self.calls) == self.fail_at:
                    res = 0xFFFFFFFB
                elif (addr, r[2]) in outs:
                    uc.mem_write(r[3], struct.pack('<I', names[outs[(addr, r[2])]]))
                uc.reg_write(R.UC_ARM_REG_R0, res)
                uc.reg_write(R.UC_ARM_REG_PC, uc.reg_read(R.UC_ARM_REG_LR))
            for fn in API:
                mu.hook_add(UC_HOOK_CODE, api, begin=fn, end=fn)

            def end(uc, addr, size, d):
                regs = [uc.reg_read(x) for x in REG] + [uc.reg_read(R.UC_ARM_REG_SP), uc.reg_read(R.UC_ARM_REG_LR)]
                self.reached.append((ends[addr], regs))
                if ends[addr] == 'eq_setup':          # the EQ's set-up: the stock store, clobbers r0..r3, returns
                    uc.mem_write(CTX_GLOBAL, struct.pack('<I', uc.reg_read(R.UC_ARM_REG_R5)))
                    for x in REG[:4]:
                        uc.reg_write(x, 0xDEAD0000)
                    uc.reg_write(R.UC_ARM_REG_PC, uc.reg_read(R.UC_ARM_REG_LR))
                else:
                    uc.emu_stop()
            for addr in ends:
                mu.hook_add(UC_HOOK_CODE, end, begin=addr, end=addr)

        def run(self, entry, regs, sp=STACK, stack=b''):
            mu = self.mu
            vals = [0, 0, 0, 0, 0x4444, 0x5555, 0x6666, 0x7777, 0x8888, 0x9999, 0xAAAA, 0xBBBB]
            vals[:len(regs)] = regs
            for x, v in zip(REG, vals):
                mu.reg_write(x, v)
            if stack:
                mu.mem_write(sp, stack)
            mu.reg_write(R.UC_ARM_REG_SP, sp)
            mu.reg_write(R.UC_ARM_REG_LR, H | 1)
            self.reached = []
            mu.mem_write(H, b'\x00\xbf' * 4)   # nop: where a function returns to
            mu.emu_start(entry | 1, H, count=20000)
            return [mu.reg_read(x) for x in REG] + [mu.reg_read(R.UC_ARM_REG_SP)]

        def rd(self, addr, n):
            return bytes(self.mu.mem_read(addr, n))

        def w32(self, addr, v):
            self.mu.mem_write(addr, struct.pack('<I', u(v)))

        def r32(self, addr):
            return struct.unpack('<I', self.rd(addr, 4))[0]

        def st(self, k):
            return self.r32(SEG_VA + O[k])

        def recv(self, i):
            t, v = struct.unpack('<BxxxI', self.rd(rec(i) + 4, 8))
            return t, struct.unpack('<i', struct.pack('<I', v))[0]

        def zone(self):
            return [struct.unpack('<5I', self.rd(FLOWS + PRE0 + ENTRY * k, 20)) for k in range(9)]
    E.names, E.pos, E.dis, E.CTX, E.FLOWS, E.STACK, E.H = names, pos, dis, CTX, FLOWS, STACK, H
    return E


def emulate(seg, lab, old):
    E = emulator(seg, lab, old)
    names, pos, dis = E.names, E.pos, E.dis
    api = 0x7770 + 4
    out = []
    keep = [0x4444, 0x5555, 0x6666, 0x7777, 0x8888, 0x9999, 0xAAAA, 0xBBBB]

    def kept(regs, sp=E.STACK):
        return regs[4:12] == keep and regs[12] == sp
    # set-up
    e = E()
    regs = e.run(lab['hook'], [0, 0, 0, 0, 0x4444, E.CTX])
    keep5 = [0x4444, E.CTX, 0x6666, 0x7777, 0x8888, 0x9999, 0xAAAA, 0xBBBB]
    want = [(GET_CHILD, api, names['root'], SYM['fx.10'], None),
            (CREATE, api, names['slot'], SYM['HD2_AppFxHarnessStereo'], None),
            (BIND, api, names['slot'], names['harness'], None),
            (GET_CHILD, api, names['slot'], SYM['modelSlot'], None),
            (CREATE, api, names['ms'], SYM['HD2_GateNoiseGateStereo'], None),
            (BIND, api, names['ms'], names['gate'], None),
            (GET_PARAM, api, names['slot'], SYM['bypassMode'], None),
            (GET_PARAM, api, names['ms'], SYM['Threshold'], None),
            (GET_PARAM, api, names['ms'], SYM['Decay'], None),
            (SET, api, names['slot'], names['h_bypass'], (T_INT, 3)),
            (SET, api, names['ms'], names['h_thr'], (T_FLOAT, f32(-48.0))),
            (SET, api, names['ms'], names['h_dec'], (T_FLOAT, f32(0.5))),
            (LINK, api, pos[0], names['slot'], None),
            (SET, api, names['root'], dis[0], (T_BOOL, 0))]
    got = [c[:5] for c in e.calls]
    out.append(([r[0] for r in e.reached] == ['eq_setup'], 'set-up: the Global EQ\'s set-up runs first, once'))
    out.append((got == want, 'set-up: the DSP calls in order, the defaults to the gate (Off = bypassMode 3, -48 dB, '
                             f'0.5 s), pre.0 linked and enabled ({len(got)} calls)'))
    out.append((all(c[5] == 0 for c in e.calls if c[0] == CREATE), 'set-up: create gets 0 as its fifth argument'))
    shifted = [(pos[k + 1], 0, E.FLOWS + 0x7F8, dis[k + 1], 0) for k in range(8)] + [(pos[0], 0, E.FLOWS + 0x7F8, dis[0], 0)]
    stock_zone = [(pos[k], 0, E.FLOWS + 0x7F8, dis[k], 0) for k in range(9)]
    out.append((e.zone() == shifted, 'set-up: the pre zone shifted (entry k = pre.(k+1), entry 8 = pre.0)'))
    out.append(((e.st('step'), e.st('result'), e.st('slot'), e.st('ms'), e.st('h_bypass'), e.st('h_thr'), e.st('h_dec'))
                == (12, 0, names['slot'], names['ms'], names['h_bypass'], names['h_thr'], names['h_dec']),
                'set-up: state step 12, result 0, the handles kept'))
    out.append((regs[4:12] == keep5 and regs[12] == E.STACK, 'set-up: r4..r11 and sp come back unchanged'))
    bad = []
    for k in range(1, 15):
        e = E(fail_at=k)
        regs = e.run(lab['hook'], [0, 0, 0, 0, 0x4444, E.CTX])
        ok = len(e.calls) == k and regs[4:12] == keep5 and e.zone() == stock_zone
        if k <= 9 or k >= 13:              # calls 10..12 are apply's sets: their results are ignored
            ok = ok and e.st('step') == (k if k <= 9 else k - 3) and e.st('result') == 0xFFFFFFFB
        else:
            ok = len(e.calls) >= k
        if not ok and not (10 <= k <= 12):
            bad.append(k)
    out.append((not bad, f'set-up: a failing call stops there, the zone left stock {bad or ""}'))
    bad = []
    for k in range(9):
        e = E(busy=k)
        e.run(lab['hook'], [0, 0, 0, 0, 0x4444, E.CTX])
        if e.calls or e.st('step') != BUSY_STEP or e.st('slot') != 0:
            bad.append(k)
    out.append((not bad, f'set-up: a pre entry in use: no DSP call, no shift {bad or ""}'))
    e = E(flows=0)
    e.run(lab['hook'], [0, 0, 0, 0, 0x4444, E.CTX])
    out.append((not e.calls and e.st('step') == 0 and e.zone() == stock_zone, 'set-up: no flows: nothing'))

    # set and friends, after a set-up
    def ready():
        e = E()
        e.run(lab['hook'], [0, 0, 0, 0, 0x4444, E.CTX])
        e.calls = []
        e.mu.mem_write(DIRTY + 6, b'\0')
        return e
    VAL = E.STACK - 0x100

    def setv(e, i, typ, v, src):
        e.mu.mem_write(VAL, struct.pack('<BxxxI', typ, u(v)))
        return e.run(lab['set'], [0x1234, i, VAL, src])
    e = ready()
    regs = setv(e, ID_THR, T_INT, -30, SRC_KNOB)
    p = pack(0, -30, 50)
    out.append((e.recv(ID_THR) == (T_INT, -30) and [c[:5] for c in e.calls][1] == (SET, api, names['ms'], names['h_thr'], (T_FLOAT, f32(-30.0)))
                and e.rd(REC164 + 4, 1)[0] == T_INT and e.r32(REC164 + 8) == p and e.rd(DIRTY + 6, 1) == b'\1'
                and regs[0] == 0 and kept(regs), f'set Threshold -30 by the knob: stored, -30.0 to the gate, 164 = {p:#x}, dirty'))
    e = ready()
    setv(e, ID_ON, T_BOOL, 1, SRC_KNOB)
    setv(e, ID_DEC, T_INT, 10, SRC_KNOB)
    sets = [c[4] for c in e.calls if c[0] == SET]
    out.append((e.recv(ID_ON) == (T_BOOL, 1) and (T_INT, 0) in sets and (T_FLOAT, f32(0.1)) in sets
                and e.r32(REC164 + 8) == pack(1, -48, 10), 'set On and Decay 10: bypassMode 0 (on), 0.1 s, packed'))
    e = ready()
    for i, typ, v in ((ID_THR, T_FLOAT, f32(-30.0)), (ID_THR, T_INT, 1), (ID_THR, T_INT, -97), (ID_DEC, T_INT, 0),
                      (ID_DEC, T_INT, 101), (ID_ON, T_BOOL, 2)):
        setv(e, i, typ, v, SRC_KNOB)
    out.append((not e.calls and e.recv(ID_THR) == (T_INT, -48) and e.recv(ID_DEC) == (T_INT, 50) and e.recv(ID_ON) == (T_BOOL, 0)
                and e.rd(DIRTY + 6, 1) == b'\0', 'a wrong type or a value out of range is ignored (no change, no DSP call)'))
    e = ready()
    setv(e, ID_DEC, T_INT, 20, SRC_RESTORE)
    out.append((e.recv(ID_DEC) == (T_INT, 20) and e.rd(DIRTY + 6, 1) == b'\0', 'a set from another source is applied, not marked dirty'))
    ok = True
    for i, src in ((150, 1), (157, 1), (163, 8), (164, 1), (149, 1), (168, 1), (0, 1)):
        e = ready()
        regs = setv(e, i, T_INT, 5, src)
        r = e.reached
        ok &= len(r) == 1 and r[0][0] == 'eq_set' and r[0][1][:4] == [0x1234, i, VAL, src] and r[0][1][12] == E.STACK
    out.append((ok, 'every other id (and 164 not from the restore) goes on to the EQ\'s set code, registers and sp untouched'))
    # the boot: restore keeps 164, the EQ fill clears it, the restore loop's set(164, source 8) brings it back
    e = ready()
    e.w32(REC164 + 8, pack(1, -60, 25))
    regs = e.run(lab['restore'], [8, 0x11, 0x22, 0x33])
    r = e.reached
    out.append((e.st('captured') == pack(1, -60, 25) and r and r[0][0] == 'eq_restore' and r[0][1][:4] == [8, 0x11, 0x22, 0x33]
                and r[0][1][12] == E.STACK, 'restore start: 164\'s loaded value kept, then the EQ\'s code with registers and sp untouched'))
    e.mu.mem_write(REC164 + 4, struct.pack('<BxxxI', T_BOOL, 0))    # the EQ's fill
    e.calls = []
    regs = setv(e, 164, T_BOOL, 0, SRC_RESTORE)
    sets = [c[4] for c in e.calls if c[0] == SET]
    out.append(((e.recv(ID_ON), e.recv(ID_THR), e.recv(ID_DEC)) == ((T_BOOL, 1), (T_INT, -60), (T_INT, 25))
                and sets == [(T_INT, 0), (T_FLOAT, f32(-60.0)), (T_FLOAT, f32(0.25))] and e.r32(REC164 + 8) == pack(1, -60, 25)
                and e.st('restores') == 1 and not e.reached and regs[0] == 0 and kept(regs),
                'the restore\'s set(164): the saved values back into the records and the gate, 164 packed again'))
    bad = []
    for cap in (0, 0x12345678, pack(1, -48, 50) | 0x00020000, PACK_MARK << 24 | 97 << 8 | 50, PACK_MARK << 24 | 96 << 8,
                PACK_MARK << 24 | 96 << 8 | 101):
        e = ready()
        e.w32(SEG_VA + O['captured'], cap)
        setv(e, 164, T_BOOL, 0, SRC_RESTORE)
        if (e.recv(ID_ON), e.recv(ID_THR), e.recv(ID_DEC)) != ((T_BOOL, 0), (T_INT, -48), (T_INT, 50)) or e.r32(REC164 + 8) != pack(0, -48, 50):
            bad.append(hex(cap))
    out.append((not bad, f'nothing (or garbage) saved: the defaults, and 164 packed with them {bad or ""}'))
    # get, range, reset
    e = ready()
    setv(e, ID_THR, T_INT, -12, SRC_KNOB)
    OUT = E.STACK - 0x200
    ok = True
    for i, want_ in ((ID_ON, (T_BOOL, 0)), (ID_THR, (T_INT, u(-12))), (ID_DEC, (T_INT, 50))):
        e.mu.mem_write(OUT, b'\xff' * 8)
        regs = e.run(lab['get'], [i, OUT, 0, 0])
        ok &= struct.unpack('<BxxxI', e.rd(OUT, 8)) == want_ and regs[0] == 0 and not e.reached and kept(regs)
    out.append((ok, 'get 165..167: {type, value} from the records'))
    ok = True
    for i in (0, 150, 164, 168, 0x17D):
        e.run(lab['get'], [i, OUT, 0, 0])
        r = e.reached
        ok &= len(r) == 1 and r[0][0] == 'get_resume' and r[0][1][:2] == [i, OUT] and r[0][1][12] == E.STACK
    out.append((ok, 'get, other ids: the stock cmp.w, then on at 0x280e98bc'))
    ok = True
    for i, typ, lo, hi, dflt, *_ in ITEMS:
        e.run(lab['range'], [i, OUT, 0, 0])
        info = struct.unpack('<12xBxxxIIII', e.rd(OUT, 32))
        ok &= info == (typ, 0, u(lo), u(hi), u(dflt)) and not e.reached
    for i in (150, 164, 168):
        e.run(lab['range'], [i, OUT, 0, 0])
        ok &= len(e.reached) == 1 and e.reached[0][0] == 'range_resume' and e.reached[0][1][12] == E.STACK - 16
    out.append((ok, 'range 165..167: the info (type, min, max, default); other ids: the stock code, on at 0x280e99a4'))
    e = ready()
    setv(e, ID_THR, T_INT, -12, SRC_RESTORE)
    e.calls = []
    regs = e.run(lab['reset'], [0x1234, ID_THR, SRC_KNOB, 0])
    out.append((e.recv(ID_THR) == (T_INT, -48) and e.rd(DIRTY + 6, 1) == b'\1' and kept(regs) and e.r32(REC164 + 8) == pack(0, -48, 50),
                'reset (a press) on Threshold: back to -48, applied, saved'))
    e.run(lab['reset'], [0x1234, 150, SRC_KNOB, 0])
    r = e.reached
    out.append((len(r) == 1 and r[0][0] == 'reset_resume' and r[0][1][:3] == [0x1234, 150, SRC_KNOB] and r[0][1][12] == E.STACK - 8,
                'reset, other ids: the stock push and cmp, on at 0x280e98f4'))

    # value text, in the formatter's frame (push {r4, lr}; sub sp, #0x10)
    def text(i, v, typ=T_INT, n=17):
        e = E()
        BUF = E.STACK - 0x300
        e.mu.mem_write(BUF, b'\xee' * 32)
        e.mu.mem_write(VAL, struct.pack('<BxxxI', typ, u(v)))
        frame = struct.pack('<4I', 0, 0, 0, 0) + struct.pack('<2I', 0x4444, E.H | 1)
        from unicorn import arm_const as R
        e.mu.reg_write(R.UC_ARM_REG_R12, BUF)
        regs = e.run(lab['fmt'], [i, VAL, n, 0], sp=E.STACK - 0x18, stack=frame)
        s = e.rd(BUF, 32)
        return s[:s.index(b'\0')].decode() if b'\0' in s else s, regs, e.reached
    ok = True
    for i, v, want_ in ((ID_ON, 0, 'Off'), (ID_ON, 1, 'On'), (ID_THR, -48, '-48dB'), (ID_THR, 0, '0dB'), (ID_THR, -96, '-96dB'),
                        (ID_THR, 5, '-'), (ID_DEC, 50, '500ms'), (ID_DEC, 1, '10ms'), (ID_DEC, 100, '1000ms'), (ID_DEC, 0, '-')):
        s, regs, r = text(i, v)
        ok &= s == want_ and regs[0] == 0 and regs[12] == E.STACK and not r
    s, regs, r = text(ID_DEC, 100, n=4)
    ok &= s == '100'
    out.append((ok, 'value text: On / Off, "-48dB", "500ms", "-" out of range, cut to the buffer; the frame popped'))
    s, regs, r = text(155, 0)
    out.append((len(r) == 1 and r[0][0] == 'eq_fmt' and r[0][1][0] == 155 and r[0][1][12] == E.STACK - 0x18,
                'value text, other ids: on to the EQ\'s text code with the frame as it was'))
    return out


def check_image(base_arc, new_arc, ch, seg, lab, old):
    ok = True
    msgs = []

    def check(c, m):
        nonlocal ok
        ok &= bool(c)
        msgs.append(('  ok   ' if c else '  FAIL ') + m)
    po, pn = l6ia.parse(base_arc), l6ia.parse(new_arc)
    raw = lambda img, p, k: img[p[k]['payload_off']: p[k]['payload_off'] + p[k]['payload_len']]   # noqa: E731
    check(len(po) == len(pn) and [k for k in range(len(po)) if raw(base_arc, po, k) != raw(new_arc, pn, k)] == [0],
          'only Entry 0 differs from the base (no change to the DSP program, Entry 3 or Entry 4)')
    e0b, e0n = bytes(pa.get_entry_swapped(base_arc, 0)), bytes(pa.get_entry_swapped(new_arc, 0))
    sb, sn = pa._parse_e0_segments_any(e0b), pa._parse_e0_segments_any(e0n)
    check(len(sn) == len(sb) + 1 and sn[:-1] == sb and sn[-1][3] == SEG_VA and e0n[sn[-1][1]:] == seg,
          f'Entry 0: the base\'s segments in place, plus one at {SEG_VA:#x} ({len(seg)} bytes)')
    allowed = set(range(0x34))
    for va, before, after, what in ch:
        o = pa._e0_vaddr_to_foff(sb, va, len(before))
        allowed |= set(range(o, o + len(before)))
        check(e0n[o:o + len(after)] == after, f'{va:#x}: {what}')
    diff = [i for i in range(len(e0b)) if e0b[i] != e0n[i]]
    check(set(diff) <= allowed, f'outside the header only those {len(ch)} places differ ({len(diff)} bytes)')
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    for va, before, after, what in ch[:6]:
        t = bl_target(after, va)
        check(t in lab.values(), f'{va:#x}: {list(md.disasm(after, va))[0].mnemonic} {t:#x} (into the segment)')
    # every routine disassembles; calls only to known places
    known = set(API) | {old['eq_setup'], lab['apply'], lab['packit'], lab['set_core']}
    jumps = {old['eq_set'], old['eq_restore'], GET_RESUME, RANGE_RESUME, RESET_RESUME}
    code = seg[lab['hook'] - SEG_VA: lab['code_end'] - SEG_VA]
    ins = list(md.disasm(code, lab['hook']))
    covered = sum(i.size for i in ins)
    bls = {int(i.op_str[1:], 16) for i in ins if i.mnemonic == 'bl'}
    bws = {int(i.op_str[1:], 16) for i in ins if i.mnemonic == 'b.w'}
    check(covered == len(code), f'the code disassembles to the end ({len(ins)} instructions; literal pools decode as data too)')
    check(bls <= known, 'bl only to the DSP API wrappers, the EQ set-up and its own routines')
    check(bws == jumps, 'b.w only to the EQ\'s set and restore code and the three stock resume points')
    from fw import App
    st = App(STOCK)
    for va, want in ((GET_SITE, GET_STOCK), (RANGE_SITE, RANGE_STOCK), (RESET_SITE, RESET_STOCK)):
        check(st.bytes(va, 4) == want, f'stock {va:#x} is {want.hex()} (copied before going on)')
    nxt = {va: list(md.disasm(st.bytes(va, 2), va))[0].mnemonic for va in (GET_RESUME, RANGE_RESUME, RESET_RESUME)}
    check(nxt == {GET_RESUME: 'blo', RANGE_RESUME: 'bls', RESET_RESUME: 'sub'},
          f'stock resume points use the copied instructions\' flags / stack as before ({nxt})')
    gate = gate_models(new_arc)
    for c, m in gate:
        check(c, m)
    for c, m in emulate(seg, lab, old):
        check(c, m)
    return ok, msgs


def gate_models(arc):
    e3 = bytes(pa.get_entry_swapped(arc, 3))
    info = pa.parse_entry3_full(e3)
    ms, strings = info['models'], info['strings']
    out = [(all(strings[v] == k for k, v in SYM.items()), 'Entry 3 symbols: ' + ', '.join(f'{k} {v:#x}' for k, v in SYM.items()))]

    def slots(model):
        w = model['words']
        res = {}
        for i in range(w[5]):
            r = struct.unpack_from('<8I', e3, w[9] + 32 * i)
            res[r[2]] = [ms[x]['name'] for x in struct.unpack_from('<%dI' % r[5], e3, r[6])]
        return res
    harness = [m for m in ms if m['name'] == 'HD2_AppFxHarnessStereo'][0]
    out += [('HD2_AppFxHarnessStereo' in slots(ms[0]).get(SYM['fx.10'], []), 'fx.10 allows HD2_AppFxHarnessStereo'),
            ('HD2_GateNoiseGateStereo' in slots(harness).get(SYM['modelSlot'], []), 'its modelSlot allows HD2_GateNoiseGateStereo')]
    gate = {p['name']: p for p in [m for m in ms if m['name'] == 'HD2_GateNoiseGateStereo'][0]['params']}
    out.append((gate['Threshold']['min'] == -96 and gate['Threshold']['max'] == 0 and gate['Decay']['min'] <= 0.01 + 1e-6
                and gate['Decay']['max'] >= 1.0, 'the gate\'s ranges cover the settings (Threshold -96..0 dB, Decay 0.01..1 s)'))
    return out


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ('-h', '--help'):
        sys.exit(__doc__)
    sys.path.insert(0, os.path.join(ROOT, 're'))
    base = os.path.abspath(sys.argv[1])
    arc, _ = pa.load_l6ia_from_any(base)
    assert pa.select_device(arc) is pa.EFFECTS_DSP, 'not an HX Effects image'
    e0n, ch, seg, lab, old = patch_e0(bytes(pa.get_entry_swapped(arc, 0)))
    out_arc, _, _ = l6ia.rebuild_archive(arc, {0: e0n})
    stem = os.path.splitext(os.path.basename(base))[0]
    image = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.hxf')
    open(image, 'wb').write(out_arc)
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'hxf.py'), 'pack', image, out, '--donor', STOCK],
                   check=True, capture_output=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'l6ia_verify.py'), image], capture_output=True, text=True)
    ok, msgs = check_image(arc, pa.load_l6ia_from_any(out)[0], ch, seg, lab, old)
    ok &= 'ALL OK' in r.stdout
    print(('  ok   ' if 'ALL OK' in r.stdout else '  FAIL ') + 'every archive checksum holds (l6ia_verify)')
    print('\n'.join(msgs))
    print(f'\n{os.path.relpath(out, ROOT)}\nMD5 {hashlib.md5(open(out, "rb").read()).hexdigest()}\n' + ('verified ALL OK' if ok else 'PROBLEMS'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
