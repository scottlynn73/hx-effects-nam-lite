#!/usr/bin/env python3
"""Hidden Global EQ, test image 2: a Parametric EQ (Stereo) at the very end of the chain, outside the 9 block
places, built by the app at start-up with its own DSP calls. No change to the DSP program (Blob 0) or Entry 4.

How the app places a block (docs/global-eq-findings.md, "User's choice: hidden"): the top-level DSP program has
36 empty chain positions (pre/upper/lower/post.0..8, each with a disable control on the root object) and a pool
of slots (fx.0..15, the looper ...) that only run when linked into a position. The app's nine block records use
fx.0..5 and fx.13..15 (the amps build), so fx.9 never holds a block; its memory is already in the top-level heaps.
(The flow's tenth record room, flow+0x64d4, is the looper's record, so the EQ gets no app record at all: the app
doesn't know it is there, and the app's DSP meter doesn't count it.)

One hook, at 0x280f93f2: the end of the app's DSP set-up (after every flow's set-up at 0x280f1060 and its
input/output set-up, where the stock code stores the context in a global). Stock: `ldr r3, =0x281a1708;
str r5, [r3]`; now a call into a new Entry 0 segment that does the same store and then, for flow 0 ([ctx]),
using the app's DSP API wrappers (they ignore r0; r0 is passed as the app does, [ctx+0xc] + 4):

   1  0x280ecbf4  getChild(root [flow+0xb18], "fx.9" 0xfb6)            -> slot
   2  0x280ecc30  create(slot, "HD2_AppFxHarnessStereo" 0xc5a, 0)        -> harness
   3  0x280ecc74  bind(slot, harness)                                       (as 0x280f3e74 does for a stereo model)
   4  0x280ecbf4  getChild(slot, "modelSlot" 0x915)                       -> modelSlot
   5  0x280ecc30  create(modelSlot, "HD2_EQParametricStereo" 0x93f, 0)  -> eq
   6  0x280ecc74  bind(modelSlot, eq)                                       (as 0x280f3e74 does for a block)
   7  0x280ecc3c  getParam(slot, "bypassMode" 0x918)
   8  0x280ecc84  set it to {int 2, 0}: on                                  (as 0x280f41fa does on a model load)
   9  0x280ecc3c  getParam(modelSlot, "HighCut" 0x40)
  10  0x280ecc84  set it to {float 3, 1000.0}: High Cut 1 kHz, a fixed, unmistakable test setting
  11  0x280ecc7c  link(post.8's position [flow+0xa0c], slot)               (as 0x280ed1f8 does)
  12  0x280ecc84  set post.8's disable control [flow+0xa18] on root to {bool 1, 0}: enabled (as 0x280edc88)

post.8 is the last position: after the join, before the output. The app's own bookkeeping of post.8 is untouched
(entry+4 no record, flags 0), so the app still sees it free; a preset that fills all nine places after the join
takes it over (then the EQ is gone until the next start-up). It stops at the first failing call. Progress is kept
in the segment for the memory window: SEG_VA {magic 'HEQ1', step reached (12 = all done), last result}, readable
with `tools/memwin.py peek 0x29042000 12`.

Image 1 (_HiddenEQ1, 4b13f75b, 2026-12-05) booted, but stopped at step 5 with -21 (ERROR_NOT_FOUND): the DSP's
create looks the model up in the slot's list of allowed models, and HD2_AppFxHarnessMono's modelSlot lists only
mono models. Stereo models go in HD2_AppFxHarnessStereo (0xc5a; the app chooses it with 0x280f8858), which fx.9
also accepts. The image check now reads both allowed-model lists from Entry 3.

usage: .venv/bin/python tools/hiddeneq_patch.py BASE.hxf
Writes build/<base>_HiddenEQ1.hxf and checks it: Entry 0 differs from the base only at the hook, its header and
the appended segment; every other entry is identical; the site holds the stock code before; the hook is run in an
ARM emulator (unicorn) against stand-ins for the DSP API, for the whole sequence, a failure at every step, and no
flows; every archive checksum holds (tools/l6ia_verify.py).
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
SEG_VA = 0x29042000            # amps 0x29000000, Master Volume 0x29040000, the MODE + FS3 combo 0x29041000
SUFFIX = '_HiddenEQ2'
MAGIC = 0x31514548             # 'HEQ1'

SITE, SITE_STOCK = 0x280F93F2, bytes.fromhex('214b1d60')     # ldr r3, [pc, #0x84]; str r5, [r3]
CTX_GLOBAL = 0x281A1708                                       # the literal at 0x280f9478
GET_CHILD, GET_PARAM, CREATE, BIND, LINK, SET = 0x280ECBF4, 0x280ECC3C, 0x280ECC30, 0x280ECC74, 0x280ECC7C, 0x280ECC84
API = {GET_CHILD: 'getChild', GET_PARAM: 'getParam', CREATE: 'create', BIND: 'bind', LINK: 'link', SET: 'set'}
FLOW_COUNT = 0x6EE8            # byte at [ctx] + 0x6ee8: the number of flows
ROOT_OFF = 0xB18               # flow: the app root object
POST8 = 0x968 + 4 + 8 * 20     # flow: post zone entry 8 {position, record, zone, disable param, flags}
SYM_FX9, SYM_HARNESS, SYM_MODELSLOT, SYM_BYPASS = 0xFB6, 0xC5A, 0x915, 0x918   # the STEREO harness
SYM_EQ, SYM_HIGHCUT = 0x93F, 0x40
T_BOOL, T_INT, T_FLOAT = 1, 2, 3
HIGHCUT_HZ = 1000.0
f32 = lambda x: struct.unpack('<I', struct.pack('<f', x))[0]  # noqa: E731

# local frame of the hook (sp-relative): [0] create's 5th argument, [4] out handle, [8] slot, [12] modelSlot,
# [16] value {u8 type, pad, u32 value}
FRAME = 24


def segment():
    """(bytes, {name: address}) of the new segment."""
    a = Asm(SEG_VA)
    a.word('magic', MAGIC)
    a.word('step', 0)
    a.word('result', 0)

    a.label('hook')
    a.push(4, 5, 6, 7, 'lr')
    a.sub_sp(FRAME)
    a.ldr_lit(3, 'ctx_global')
    a.str(5, 3, 0)                         # the stock store: the context in its global
    a.ldr(6, 5, 0)                         # r6 = [ctx] = flow 0
    a.movs_i(4, 0)                         # r4 = step
    a.ldr_lit(0, 'flow_count')
    a.adds_r(0, 6, 0)
    a.ldrb(0, 0, 0)
    a.cmp_i(0, 0)
    a.bcc('ne', 'flows')
    a.b('out')                             # no flows: nothing more
    a.label('flows')
    a.ldr(7, 5, 0xC)
    a.adds_i(7, 4)                         # r7 = api, as the app passes it

    def call(fn, r1_from, r2_from, r3_sp, stack0=False):
        """step += 1; r0 = api; r1, r2 as given (('sp', off) | ('lit', name) | ('imm', v) | ('reg', r));
        r3 = sp + r3_sp (or None); stop at a negative result."""
        a.adds_i(4, 1)
        if stack0:
            a.movs_i(0, 0)
            a.str_sp(0, 0)
        for reg, src in ((1, r1_from), (2, r2_from)):
            kind, v = src
            if kind == 'sp':
                a.ldr_sp(reg, v)
            elif kind == 'lit':
                a.ldr_lit(reg, v)
            elif kind == 'imm':
                a.movs_i(reg, v)
            elif kind == 'root':
                a.ldr_lit(reg, 'root_off')
                a.adds_r(reg, 6, reg)
                a.ldr(reg, reg, 0)
            elif kind == 'post8':
                a.ldr_lit(reg, 'post8')
                a.adds_r(reg, 6, reg)
                a.ldr(reg, reg, v)
        if r3_sp is not None:
            a.mov(3, 13)
            a.adds_i(3, r3_sp)
        a.mov(0, 7)
        a.bl(fn)
        a.cmp_i(0, 0)
        nxt = f'ok{len(a.labels)}_{a.size}'
        a.bcc('ge', nxt)                   # a conditional branch reaches only 256 bytes: go round a b
        a.b('out')
        a.label(nxt)

    def value(typ, lit=None):
        a.movs_i(0, typ)
        a.mov(1, 13)
        a.strb(0, 1, 16)
        if lit is None:
            a.movs_i(0, 0)
        else:
            a.ldr_lit(0, lit)
        a.str_sp(0, 20)

    call(GET_CHILD, ('root', None), ('lit', 'sym_fx9'), 8)                       # 1 slot
    call(CREATE, ('sp', 8), ('lit', 'sym_harness'), 4, stack0=True)                # 2
    call(BIND, ('sp', 8), ('sp', 4), None)                                         # 3
    call(GET_CHILD, ('sp', 8), ('lit', 'sym_modelslot'), 12)                       # 4 modelSlot
    call(CREATE, ('sp', 12), ('lit', 'sym_eq'), 4, stack0=True)                    # 5
    call(BIND, ('sp', 12), ('sp', 4), None)                                        # 6
    call(GET_PARAM, ('sp', 8), ('lit', 'sym_bypass'), 4)                           # 7
    value(T_INT)
    call(SET, ('sp', 8), ('sp', 4), 16)                                            # 8 bypassMode 0: on
    call(GET_PARAM, ('sp', 12), ('imm', SYM_HIGHCUT), 4)                           # 9
    value(T_FLOAT, 'highcut')
    call(SET, ('sp', 12), ('sp', 4), 16)                                           # 10 High Cut
    call(LINK, ('post8', 0), ('sp', 8), None)                                      # 11 post.8 runs fx.9
    value(T_BOOL)
    call(SET, ('root', None), ('post8', 0xC), 16)                                  # 12 post.8 enabled

    a.label('out')                         # r4 = step reached, r0 = its result
    a.ldr_lit(1, 'step_addr')
    a.str(4, 1, 0)
    a.str(0, 1, 4)
    a.add_sp(FRAME)
    a.pop(4, 5, 6, 7, 'pc')

    a.align4()
    a.word('ctx_global', CTX_GLOBAL)
    a.word('flow_count', FLOW_COUNT)
    a.word('root_off', ROOT_OFF)
    a.word('post8', POST8)
    a.word('sym_fx9', SYM_FX9)
    a.word('sym_harness', SYM_HARNESS)
    a.word('sym_modelslot', SYM_MODELSLOT)
    a.word('sym_eq', SYM_EQ)
    a.word('sym_bypass', SYM_BYPASS)
    a.word('highcut', f32(HIGHCUT_HZ))
    a.word('step_addr', SEG_VA + 4)
    return a.bytes(), dict(a.labels)


def changes():
    seg, lab = segment()
    ch = [(SITE, SITE_STOCK, bl_bytes(SITE, lab['hook']), 'end of DSP set-up: store the context, then build the EQ')]
    return ch, seg, lab


def patch_e0(e0):
    e0 = bytearray(e0)
    segs = pa._parse_e0_segments_any(e0)
    if any(s[3] <= SEG_VA < s[3] + s[2] for s in segs):
        sys.exit(f'hiddeneq_patch: {SEG_VA:#x} is already used by a segment')
    ch, seg, lab = changes()
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(segs, va, len(old))
        if bytes(e0[o:o + len(old)]) != old:
            sys.exit(f'hiddeneq_patch: unexpected bytes at {va:#x} ({what}): {bytes(e0[o:o + len(old)]).hex()}')
        e0[o:o + len(new)] = new
    lit = pa._e0_vaddr_to_foff(segs, 0x280F9478, 4)
    if struct.unpack_from('<I', e0, lit)[0] != CTX_GLOBAL:
        sys.exit('hiddeneq_patch: the stock literal at 0x280f9478 is not the context global')
    return add_segment(bytes(e0), SEG_VA, seg), ch, seg, lab


# ---- checks --------------------------------------------------------------------------------------------------------

EXPECTED = [  # (fn, r1, r2, value written via r3 or None): r1/r2 symbolic names resolved in emulate()
    (GET_CHILD, 'root', SYM_FX9, None),
    (CREATE, 'slot', SYM_HARNESS, None),
    (BIND, 'slot', 'harness', None),
    (GET_CHILD, 'slot', SYM_MODELSLOT, None),
    (CREATE, 'modelslot', SYM_EQ, None),
    (BIND, 'modelslot', 'eq', None),
    (GET_PARAM, 'slot', SYM_BYPASS, None),
    (SET, 'slot', 'h_bypass', (T_INT, 0)),
    (GET_PARAM, 'modelslot', SYM_HIGHCUT, None),
    (SET, 'modelslot', 'h_highcut', (T_FLOAT, f32(HIGHCUT_HZ))),
    (LINK, 'pos_post8', 'slot', None),
    (SET, 'root', 'h_dis_post8', (T_BOOL, 0)),
]


def emulate(seg, lab):
    """Run the hook on an emulated Cortex-M (unicorn) with stand-ins for the DSP API: [(ok, message)]."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R11,
                                   UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
    H, STACK, CTX, FLOWS = SEG_VA + 0x8000, 0x80000, 0x40000, 0x100000
    END = H + 0x100
    names = {'root': 0x1001, 'slot': 0x2002, 'harness': 0x3003, 'modelslot': 0x4004, 'eq': 0x5005,
             'h_bypass': 0x6006, 'h_highcut': 0x7007, 'pos_post8': 0x8008, 'h_dis_post8': 0x9009}
    outs = {(GET_CHILD, SYM_FX9): 'slot', (GET_CHILD, SYM_MODELSLOT): 'modelslot', (CREATE, SYM_HARNESS): 'harness',
            (CREATE, SYM_EQ): 'eq', (GET_PARAM, SYM_BYPASS): 'h_bypass', (GET_PARAM, SYM_HIGHCUT): 'h_highcut'}
    api = 0x7770 + 4

    def run(fail_at=None, flows=1):
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        mu.mem_map(SEG_VA, 0x10000)
        mu.mem_write(SEG_VA, seg)
        mu.mem_map(0, 0x200000)
        mu.mem_map(0x280EC000, 0x1000)
        mu.mem_write(0x280EC000, b'\x70\x47' * 0x800)        # bx lr everywhere (never reached: hooked)
        mu.mem_map(CTX_GLOBAL & ~0xFFF, 0x1000)
        mu.mem_write(CTX, struct.pack('<4I', FLOWS, 0, 0, 0x7770))
        mu.mem_write(FLOWS + ROOT_OFF, struct.pack('<I', names['root']))
        mu.mem_write(FLOWS + POST8, struct.pack('<5I', names['pos_post8'], 0, FLOWS + 0x968, names['h_dis_post8'], 0))
        mu.mem_write(FLOWS + FLOW_COUNT, bytes([flows]))
        a = Asm(H)
        a.bl(lab['hook'])
        a.label('end')
        mu.mem_write(H, a.bytes())
        calls = []

        def stub(uc, addr, size, d):
            r = [uc.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]
            sp = uc.reg_read(UC_ARM_REG_SP)
            st0 = struct.unpack('<I', bytes(uc.mem_read(sp, 4)))[0]
            val = None
            if addr == SET:
                val = tuple(struct.unpack('<BxxxI', bytes(uc.mem_read(r[3], 8))))
            calls.append((addr, r[0], r[1], r[2], val, st0))
            res = 0
            if fail_at is not None and len(calls) == fail_at:
                res = 0xFFFFFFFB                                 # -5
            elif (addr, r[2]) in outs:
                uc.mem_write(r[3], struct.pack('<I', names[outs[(addr, r[2])]]))
            uc.reg_write(UC_ARM_REG_R0, res)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        for fn in API:
            mu.hook_add(UC_HOOK_CODE, stub, begin=fn, end=fn)
        keep = {UC_ARM_REG_R4: 0x4444, UC_ARM_REG_R5: CTX, UC_ARM_REG_R6: 0x6666, UC_ARM_REG_R7: 0x7777,
                UC_ARM_REG_R8: 0x8888, UC_ARM_REG_R11: 0xBBBB}
        for r, x in keep.items():
            mu.reg_write(r, x)
        mu.reg_write(UC_ARM_REG_SP, STACK)
        mu.emu_start(H | 1, END, count=5000)
        kept = all(mu.reg_read(r) == x for r, x in keep.items()) and mu.reg_read(UC_ARM_REG_SP) == STACK
        glob = struct.unpack('<I', bytes(mu.mem_read(CTX_GLOBAL, 4)))[0]
        magic, step, result = struct.unpack('<3I', bytes(mu.mem_read(SEG_VA, 12)))
        return calls, kept, glob, (magic, step, result)

    def resolve(x):
        return names[x] if isinstance(x, str) else x

    out = []
    calls, kept, glob, st = run()
    want = [(fn, api, resolve(r1), resolve(r2), val) for fn, r1, r2, val in EXPECTED]
    got = [c[:5] for c in calls]
    out.append((got == want, f'the twelve DSP calls in order with the right objects, symbols and values '
                             f'({", ".join(API[c[0]] for c in calls)})'))
    creates_ok = all(c[5] == 0 for c in calls if c[0] == CREATE)
    out.append((creates_ok, 'create gets 0 as its fifth (stack) argument, as the app passes it'))
    out.append((glob == CTX, 'the stock store is kept: the context in its global (0x281a1708)'))
    out.append((st == (MAGIC, 12, 0), f'progress word: step 12, result 0 (got {st[1]}, {st[2]:#x})'))
    out.append((kept, 'r4..r8, r11 and sp come back unchanged (the caller returns r4)'))
    bad = []
    for k in range(1, 13):
        calls, kept, glob, st = run(fail_at=k)
        if not (len(calls) == k and kept and glob == CTX and st == (MAGIC, k, 0xFFFFFFFB)):
            bad.append(k)
    out.append((not bad, f'a failure at any of the 12 steps stops there, recorded (step, -5), registers kept{bad or ""}'))
    calls, kept, glob, st = run(flows=0)
    out.append((not calls and kept and glob == CTX and st == (MAGIC, 0, 0),
                'no flows: only the stock store, no DSP call'))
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
          'only Entry 0 differs from the base (no change to the DSP program, Entry 4, or Entry 3)')
    e0b, e0n = bytes(pa.get_entry_swapped(base_arc, 0)), bytes(pa.get_entry_swapped(new_arc, 0))
    sb, sn = pa._parse_e0_segments_any(e0b), pa._parse_e0_segments_any(e0n)
    check(len(sn) == len(sb) + 1 and sn[:-1] == [s for s in sb] and sn[-1][3] == SEG_VA and e0n[sn[-1][1]:] == seg,
          f'Entry 0: the base\'s segments in place, plus one at {SEG_VA:#x} ({len(seg)} bytes) holding the hook')
    allowed = set(range(0, 0x34))
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sb, va, len(old))
        allowed |= set(range(o, o + len(old)))
    diff = [i for i in range(len(e0b)) if e0b[i] != e0n[i]]
    check(set(diff) <= allowed, f'Entry 0: outside the header, only the hook site differs ({len(diff)} bytes)')
    md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    for va, old, new, what in ch:
        o = pa._e0_vaddr_to_foff(sn, va, len(new))
        got = e0n[o:o + len(new)]
        ins = list(md.disasm(got, va))
        check(got == new and len(ins) == 1 and ins[0].op_str == f'#{lab["hook"]:#x}',
              f'{va:#x}: {what} ({ins[0].mnemonic} {ins[0].op_str})')
    code_end = lab['ctx_global'] - SEG_VA
    code = list(md.disasm(seg[lab['hook'] - SEG_VA:code_end], lab['hook']))
    check(sum(i.size for i in code) == code_end - (lab['hook'] - SEG_VA),
          f'the hook disassembles cleanly ({len(code)} Thumb instructions)')
    targets = sorted({int(i.op_str[1:], 16) for i in code if i.mnemonic == 'bl'})
    check(set(targets) == set(API), 'its calls go only to the six DSP API wrappers: ' +
          ', '.join(f'{API[t]} {t:#x}' for t in targets))
    from fw import App
    st = App(STOCK)
    same = all(st.bytes(t, 12) == e0n[pa._e0_vaddr_to_foff(sn, t, 12):][:12] for t in API)
    check(same, 'the six wrappers are the stock code in this image')
    for c, m in allowed_models(new_arc):
        check(c, m)
    for c, m in emulate(seg, lab):
        check(c, m)
    return ok, msgs


def allowed_models(arc):
    """The DSP's create only takes a model on the slot's allowed list (Entry 3): fx.9 must allow the harness, and
    the harness's modelSlot the EQ."""
    e3 = bytes(pa.get_entry_swapped(arc, 3))
    info = pa.parse_entry3_full(e3)
    ms, strings = info['models'], info['strings']

    def slots(model):
        w = model['words']
        out = {}
        for i in range(w[5]):
            r = struct.unpack_from('<8I', e3, w[9] + 32 * i)
            out[r[2]] = [ms[x]['name'] for x in struct.unpack_from('<%dI' % r[5], e3, r[6])]
        return out
    app = ms[0]
    harness = [m for m in ms if m['name'] == strings[SYM_HARNESS]][0]
    fx9 = slots(app).get(SYM_FX9, [])
    ms_list = slots(harness).get(SYM_MODELSLOT, [])
    return [(strings[SYM_HARNESS] in fx9, f'fx.9 allows {strings[SYM_HARNESS]} (it allows {", ".join(fx9)})'),
            (strings[SYM_EQ] in ms_list, f'{strings[SYM_HARNESS]}\'s modelSlot allows {strings[SYM_EQ]} '
                                         f'({len(ms_list)} models)')]


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ('-h', '--help'):
        sys.exit(__doc__)
    sys.path.insert(0, os.path.join(ROOT, 're'))
    base = os.path.abspath(sys.argv[1])
    arc, _ = pa.load_l6ia_from_any(base)
    assert pa.select_device(arc) is pa.EFFECTS_DSP, 'not an HX Effects image'
    e0n, ch, seg, lab = patch_e0(bytes(pa.get_entry_swapped(arc, 0)))
    out_arc, _, _ = l6ia.rebuild_archive(arc, {0: e0n})
    stem = os.path.splitext(os.path.basename(base))[0]
    image = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.hxf')
    open(image, 'wb').write(out_arc)
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'hxf.py'), 'pack', image, out, '--donor', STOCK],
                   check=True, capture_output=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'l6ia_verify.py'), image], capture_output=True, text=True)
    ok, msgs = check_image(arc, pa.load_l6ia_from_any(out)[0], ch, seg, lab)
    ok &= 'ALL OK' in r.stdout
    print(('  ok   ' if 'ALL OK' in r.stdout else '  FAIL ') + 'every archive checksum holds (l6ia_verify)')
    print('\n'.join(msgs))
    print(f'\n{os.path.relpath(out, ROOT)}\nMD5 {hashlib.md5(open(out, "rb").read()).hexdigest()}\n' + ('verified ALL OK' if ok else 'PROBLEMS'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
