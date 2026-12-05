#!/usr/bin/env python3
"""Global EQ, stage 1 (a test build): the Parametric EQ (Stereo) put into the DSP's top-level program, as the HX
Stomp has it, with nothing reading its output yet. The unit should sound exactly as before; the build tests that the
new top-level program loads and that the renumbering is complete (tuner, effect slots, modulators, looper, Master
Volume all as before), and costs the EQ's DSP time. docs/global-eq-findings.md has the decode and the design.

usage: python3 tools/globaleq_patch.py BASE.hxf      -> build/<base>_GlobalEQ1.hxf

The top-level program is Blob 0's root member table (header word 10 members at word 11; 20-word records that read
and write numbered audio buffers, in run order). Three members go in after member 66, the bus read that carries
the mix to the main outputs (buffers 2 = L, 3 = R), so before Master Volume's gains (stock members 67, 70):

  67  composite 0x600018 (HD2_EQParametricStereo's graph)  in 2, 3  out 8, 9   (8, 9 not read by anything yet)

Stage 2 adds two 0x84 mixers after it (dry / EQ crossfades into 2 and 3) and the EQ's start-up values: its
filters have no defaults of their own (a preset's EQ block gets every value from its model), so until then nothing
may hear its output. Buffers 8 and 9 are new (header word 9: 8 -> 10). The DM / PM totals (words 3, 4) and the word-16 total (word 6)
grow by the new member's. The new table goes in the stock composite table's old place (word 3095 on), unused once
the NAM build has moved the composite table to Blob 0's end; the old members keep pointing at their own wiring,
so Blob 0 keeps its length. Every later member's number grows by 1, and so does every reference to it: the App
model's slot table (Entry 3, word 4 = member + 1), the App blob's root-child tags and the first id of its paths.

Checks (the last line is ALL OK or PROBLEMS): only Entries 3 and 4 differ, and in Entry 4 only Blob 0's header
and the free area and the App blob's tags and paths; the SHARC's Blob 0 loader model (sharc_blob0_check) accepts
it; the old and new top-level programs, run symbolically, feed every old member the same signals, and nothing reads
the EQ's output; every renumbered reference names the same member as before; every archive checksum holds.
"""
import hashlib
import os
import struct
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import l6ia  # noqa: E402
import patch_amp as pa  # noqa: E402

STOCK = os.path.join(ROOT, 'firmware', 'HX_Effects_v3.80.0_0xd97239907.hxf')
AFTER = 66                        # the bus read feeding the main outputs
EQ_COMP, MIXER = 0x600018, 0x84
EQ_NEED = (130, 58, 0, 1, 18, 0, 0)      # member words 13..19, as the Stomp's root member 93 (0x600012) has them
MIX_NEED = (2, 2, 0, 0, 0, 0, 0)         # as the Effects' root mixer 73
NEW_BUFS = (8, 9)
STOCK_BUFS, STOCK_ROOT = 8, 115
OLD_TABLE = 3095                  # the stock composite table's place (449 x 7 words)
OLD_TABLE_WORDS = 449 * 7
DRY, WET = 0.0, -120.0
MIXERS = False                    # stage 1: the EQ only, its output unread
K = 3 if MIXERS else 1            # members inserted
SUFFIX = '_GlobalEQ1'


def f2u(f):
    return struct.unpack('<I', struct.pack('<f', f))[0]


def words(b):
    return list(struct.unpack('<%dI' % (len(b) // 4), b))


def pack(w):
    return struct.pack('<%dI' % len(w), *w)


# ---- Blob 0 -------------------------------------------------------------------------------------------------------

def root_members(b0):
    n, o = b0[10], b0[11]
    return [b0[o + 20 * i: o + 20 * i + 20] for i in range(n)]


def offsets_in_use(b0):
    """Every word range Blob 0's header, composite headers, member records, wiring and connections point at."""
    used = [(0, 20), (b0[2], b0[1]), (b0[13], 4 * b0[12]), (b0[16], 7 * b0[15]), (b0[11], 20 * b0[10])]

    def members(tab, n):
        for m in range(n):
            r = b0[tab + 20 * m: tab + 20 * m + 20]
            used.extend([(r[8], r[7]), (r[10], r[9]), (r[12], 2 * r[11]), (r[2], 3 * (r[1] >> 1))])
            for j in range(r[1] >> 1):
                c = b0[r[2] + 3 * j: r[2] + 3 * j + 3]
                used.append((c[1], c[0] & ~1 or 1))
    members(b0[11], b0[10])
    for i in range(b0[15]):
        h = b0[b0[16] + 7 * i: b0[16] + 7 * i + 7]
        used.extend([(h[3], 20 * h[2]), (h[5], 4 * h[4])])
        members(h[3], h[2])
    return used


def patch_blob0(b0):
    b0 = list(b0)
    assert b0[10] == STOCK_ROOT and b0[9] == STOCK_BUFS, f'not the stock top-level program: {b0[:20]}'
    old = root_members(b0)
    assert old[AFTER][6] == 0x261a and old[AFTER + 1][6] == 0x80 and old[AFTER + 4][6] == 0x80, 'output stage moved'
    assert b0[16] != OLD_TABLE, 'the composite table is still in its stock place (build on a NAM image)'
    lo, hi = OLD_TABLE, OLD_TABLE + OLD_TABLE_WORDS
    clash = [(o, n) for o, n in offsets_in_use(b0) if n and o < hi and o + n > lo]
    assert not clash, f'the old composite table area is in use: {clash[:5]}'

    n_new = STOCK_ROOT + K
    tab = lo
    data = tab + 20 * n_new                     # the new members' wiring and control values follow the table
    extra = []

    def put(ws):
        off = data + len(extra)
        extra.extend(ws)
        return off

    def rec(idx, cid, ins, outs, ctl, need):
        i_off = put(ins)
        o_off = put(outs)
        c_off = put(ctl)
        end = data + len(extra)
        return [idx, 0, end, 0, 0, idx, cid, len(ins), i_off, len(outs), o_off, len(ctl) // 2, c_off, *need]

    L, R = 2, 3
    ctl = [1, f2u(DRY), 2, f2u(WET)]
    new = [rec(AFTER + 1, EQ_COMP, [L, R], list(NEW_BUFS), [], EQ_NEED)]
    if MIXERS:
        new += [rec(AFTER + 2, MIXER, [L, NEW_BUFS[0]], [L], ctl, MIX_NEED),
                rec(AFTER + 3, MIXER, [R, NEW_BUFS[1]], [R], ctl, MIX_NEED)]
    table = []
    for i in range(n_new):
        if i <= AFTER:
            r = list(old[i])
        elif i <= AFTER + K:
            r = new[i - AFTER - 1]
        else:
            r = list(old[i - K])
            r[0] = r[5] = i
        table.extend(r)
    assert hi - lo >= len(table) + len(extra), 'the new table does not fit'
    b0[tab:tab + len(table) + len(extra)] = table + extra
    b0[10], b0[11], b0[9] = n_new, tab, STOCK_BUFS + len(NEW_BUFS)
    for j, w in ((3, 13), (4, 14), (5, 15), (6, 16)):
        b0[j] += sum(r[w] for r in new)
    return b0, new, (tab, len(table) + len(extra))


def run_symbolic(members, b0, nbufs):
    """Each member's inputs as symbols: a buffer holds the (member, output k) that last wrote it, or ('in', b)
    before any write. A dry/EQ mixer at pid 1 = 0 dB, pid 2 = -120 dB passes its first input through."""
    buf = {b: ('in', b) for b in range(nbufs)}
    reads = []
    for i, r in enumerate(members):
        ins = b0[r[8]:r[8] + r[7]]
        outs = b0[r[10]:r[10] + r[9]]
        got = [buf[b] for b in ins]
        reads.append(got)
        ctl = b0[r[12]:r[12] + 2 * r[11]]
        if r[6] == MIXER and ctl == [1, f2u(DRY), 2, f2u(WET)] and len(ins) == 2 and len(outs) == 1:
            buf[outs[0]] = got[0]
            continue
        for k, b in enumerate(outs):
            buf[b] = (r[5], r[6], k)
    return reads, buf


# ---- App blob and slot table ----------------------------------------------------------------------------------------

def app_paths(bw):
    """Word offsets of every path in a model blob: parameter-map writers, parameter inits, child graphs."""
    T, nT, I, nI, P, sP, S, nS, N, nN = bw[2:12]
    pm = bw[P:P + sP]
    paths = set()
    for i in range(pm[13]):
        nd = pm[24 + 10 * i: 34 + 10 * i]
        if nd[3] == 1:
            paths.add(pm[nd[0]])
    values = set()
    for k in range(nN):
        p = bw[N + 4 * k: N + 4 * k + 4]
        paths.add(p[0])
        values.add(p[2])
    for k in range(nS):
        paths.add(bw[S + 2 * k])
    assert not paths & values, 'a path and a value share words'
    return sorted(paths)


def renumber_app(bw):
    """Tags and path heads at member AFTER + 1 or later (tag AFTER + 2 or more) move up by K."""
    bw = list(bw)
    T, nT = bw[2], bw[3]
    first = bw[T + 2]
    root_children = range((first - T) // 4, (first - T) // 4 + bw[T + 3])
    changed = []
    for c in root_children:
        if bw[T + 4 * c] >= AFTER + 2:
            bw[T + 4 * c] += K
            changed.append(T + 4 * c)
    for off in app_paths(bw):
        assert 1 <= bw[off] <= 8, f'path at {off}: length {bw[off]}'
        if bw[off + 1] >= AFTER + 2:
            bw[off + 1] += K
            changed.append(off + 1)
    return bw, changed


def slot_table(e3, info):
    m = info['models'][0]
    assert m['name'] == 'HelixFx_App'
    return m['words'][9], m['words'][5]


def renumber_slots(e3, info):
    e3 = bytearray(e3)
    so, n = slot_table(e3, info)
    changed = []
    for i in range(n):
        o = so + 32 * i + 16
        tag = struct.unpack_from('<I', e3, o)[0]
        if tag >= AFTER + 2:
            struct.pack_into('<I', e3, o, tag + K)
            changed.append(i)
    return bytes(e3), changed


# ---- Entry 4 ---------------------------------------------------------------------------------------------------------

def blob_span(w4, k):
    d = w4[3]
    return w4[d + 2 * k + 1], w4[d + 2 * k]


def patch_e4(e4, app_blob):
    w4 = words(e4)
    o0, n0 = blob_span(w4, 0)
    oa, na = blob_span(w4, app_blob)
    b0, new, region = patch_blob0(w4[o0:o0 + n0])
    ba, changed = renumber_app(w4[oa:oa + na])
    assert len(b0) == n0 and len(ba) == na
    w4[o0:o0 + n0] = b0
    w4[oa:oa + na] = ba
    return pack(w4), new, region, changed


def model(info, name):
    return pa.find_model(info, name)


# ---- checks -----------------------------------------------------------------------------------------------------------

def check_image(base_arc, new_arc):
    ok = True
    msgs = []

    def check(c, m):
        nonlocal ok
        ok &= bool(c)
        msgs.append(('  ok   ' if c else '  FAIL ') + m)

    po, pn = l6ia.parse(base_arc), l6ia.parse(new_arc)
    raw = lambda img, p, k: img[p[k]['payload_off']: p[k]['payload_off'] + p[k]['payload_len']]   # noqa: E731
    diff = [k for k in range(len(po)) if raw(base_arc, po, k) != raw(new_arc, pn, k)]
    check(len(po) == len(pn) and diff == [3, 4], f'only Entries 3 and 4 differ from the base ({diff})')
    e3o, e3n = bytes(pa.get_entry_swapped(base_arc, 3)), bytes(pa.get_entry_swapped(new_arc, 3))
    e4o, e4n = words(bytes(pa.get_entry_swapped(base_arc, 4))), words(bytes(pa.get_entry_swapped(new_arc, 4)))
    info = pa.parse_entry3_full(e3o)
    app_blob = info['models'][0]['words'][13]
    check(len(e4o) == len(e4n) and e4o[:6] == e4n[:6], 'Entry 4: same length and directory')
    o0, n0 = blob_span(e4o, 0)
    oa, na = blob_span(e4o, app_blob)
    in_blobs = set(range(o0, o0 + n0)) | set(range(oa, oa + na))
    d4 = [i for i in range(len(e4o)) if e4o[i] != e4n[i]]
    check(set(d4) <= in_blobs, f'Entry 4: only Blob 0 and the App blob (blob {app_blob}) differ ({len(d4)} words)')

    # Blob 0
    b0o, b0n = e4o[o0:o0 + n0], e4n[o0:o0 + n0]
    err = pa.sharc_blob0_check(list(b0n), len(b0n))
    check(err is None, f'Blob 0: the SHARC loader model takes it ({err or "every offset in range"})')
    tab = b0n[11]
    n_new = b0n[10]
    hdr = {3, 4, 5, 6, 9, 10, 11}
    d0 = [i for i in range(n0) if b0o[i] != b0n[i]]
    in_region = [i for i in d0 if i not in hdr]
    check(all(OLD_TABLE <= i < OLD_TABLE + OLD_TABLE_WORDS for i in in_region),
          f'Blob 0: outside header words 3..6 and 9..11 only the old composite table area changed ({len(in_region)} words)')
    check(not [r for r in offsets_in_use(b0o) if r[1] and r[0] < OLD_TABLE + OLD_TABLE_WORDS and r[0] + r[1] > OLD_TABLE],
          'Blob 0: nothing in the base pointed into that area')
    old, new = root_members(b0o), root_members(b0n)
    check(n_new == len(old) + K and b0n[9] == b0o[9] + 2, f'Blob 0: {len(old)} -> {n_new} top-level members, '
          f'{b0o[9]} -> {b0n[9]} buffers')
    same = all(new[i] == old[i] for i in range(AFTER + 1)) and \
        all(new[i + K][:5] == [i + K] + old[i][1:5] and new[i + K][5] == i + K and new[i + K][6:] == old[i][6:]
            for i in range(AFTER + 1, len(old)))
    check(same, f'Blob 0: every old member record is unchanged but for its own number (+{K} after member 66)')
    ins = new[AFTER + 1:AFTER + 1 + K]
    eq = ins[0]
    rd = lambda r, a, n: b0n[r[a]:r[a] + r[n]]   # noqa: E731
    check(eq[6] == EQ_COMP and rd(eq, 8, 7) == [2, 3] and rd(eq, 10, 9) == [8, 9] and tuple(eq[13:20]) == EQ_NEED,
          'member 67: the Parametric EQ (Stereo) graph 0x600018, buffers 2, 3 -> 8, 9, 130 DM / 58 PM')
    ctl = [1, f2u(DRY), 2, f2u(WET)]
    if MIXERS:
        ml, mr = ins[1:]
        check(rd(ml, 8, 7) == [2, 8] and rd(ml, 10, 9) == [2] and rd(mr, 8, 7) == [3, 9] and rd(mr, 10, 9) == [3] and
              b0n[ml[12]:ml[12] + 2 * ml[11]] == ctl and b0n[mr[12]:mr[12] + 2 * mr[11]] == ctl and
              ml[6] == mr[6] == MIXER and ml[1] == mr[1] == 0,
              'members 68, 69: 0x84 mixers, dry 2 / EQ 8 -> 2 and dry 3 / EQ 9 -> 3, pid 1 = 0 dB, pid 2 = -120 dB, no connections')
    gain = lambda w: sum(r[w] for r in ins)   # noqa: E731
    check(all(b0n[j] == b0o[j] + gain(w) for j, w in ((3, 13), (4, 14), (5, 15), (6, 16))) and b0n[8] == b0o[8],
          f'Blob 0 header: DM {b0o[3]} -> {b0n[3]}, PM {b0o[4]} -> {b0n[4]}, word 6 {b0o[6]} -> {b0n[6]}, control slots unchanged')
    ro, bo = run_symbolic(old, b0o, b0o[9])
    rn, bn = run_symbolic(new, b0n, b0n[9])
    idx = lambda i: i if i <= AFTER else i + K   # noqa: E731
    remap = lambda s: (idx(s[0]),) + s[1:] if s[0] != 'in' else s   # noqa: E731
    same_reads = all([remap(s) for s in ro[i]] == rn[idx(i)] for i in range(len(old)))
    check(same_reads, 'run symbolically, every old member reads the same signals as before')
    eq_outs = {(AFTER + 1, EQ_COMP, 0), (AFTER + 1, EQ_COMP, 1)}
    if not MIXERS:
        check(not any(s in eq_outs for rs in rn for s in rs), 'nothing reads the EQ\'s output')
    check(rn[AFTER + 1] == [(AFTER, 0x261a, 0), (AFTER, 0x261a, 1)],
          'the EQ reads the main-output mix (member 66\'s L and R)')

    # App blob
    bao, ban = e4o[oa:oa + na], e4n[oa:oa + na]
    T, nT = bao[2], bao[3]
    paths = app_paths(bao)
    first = bao[T + 2]
    kids = range((first - T) // 4, (first - T) // 4 + bao[T + 3])
    want = {T + 4 * c for c in kids if bao[T + 4 * c] >= AFTER + 2} | {p + 1 for p in paths if bao[p + 1] >= AFTER + 2}
    da = {i for i in range(na) if bao[i] != ban[i]}
    check(da == want and all(ban[i] == bao[i] + K for i in da),
          f'App blob: only root-child tags and path heads naming member 67 or later, each +{K} ({len(da)} words)')
    tags_o = sorted(bao[T + 4 * c] for c in kids)
    tags_n = sorted(ban[T + 4 * c] for c in kids)
    check(all(old[t - 1][6] == new[u - 1][6] for t, u in zip(tags_o, tags_n) if t), 'App blob: every root child names a member with the same id')
    check(all(old[bao[p + 1] - 1][6] == new[ban[p + 1] - 1][6] for p in paths if bao[p + 1]),
          f'App blob: every one of {len(paths)} paths starts at a member with the same id as before')

    # Entry 3
    so, n = slot_table(e3o, info)
    d3 = [i for i in range(len(e3o)) if e3o[i] != e3n[i]]
    allowed = set()
    names = []
    for i in range(n):
        t_o = struct.unpack_from('<I', e3o, so + 32 * i + 16)[0]
        t_n = struct.unpack_from('<I', e3n, so + 32 * i + 16)[0]
        if t_o >= AFTER + 2:
            allowed |= set(range(so + 32 * i + 16, so + 32 * i + 20))
            names.append(info['strings'][struct.unpack_from('<I', e3o, so + 32 * i + 8)[0]])
        if t_n != (t_o + K if t_o >= AFTER + 2 else t_o) or (t_o and old[t_o - 1][6] != new[t_n - 1][6]):
            allowed.add(-1)
    check(set(d3) <= allowed and -1 not in allowed,
          f'Entry 3: only the slot table\'s member numbers, +{K} for {len(names)} slots ({names[0]} .. {names[-1]})')
    check(model(info, 'HD2_EQParametricStereo')['blob_index'] is not None and
          e4o[blob_span(e4o, model(info, 'HD2_EQParametricStereo')['blob_index'])[0] + 0] == 3, 'the EQ model is still there')
    return ok, msgs


def main():
    if len(sys.argv) != 2 or sys.argv[1] in ('-h', '--help'):
        sys.exit(__doc__)
    base = os.path.abspath(sys.argv[1])
    arc, _ = pa.load_l6ia_from_any(base)
    assert pa.select_device(arc) is pa.EFFECTS_DSP, 'not an HX Effects image'
    e3 = bytes(pa.get_entry_swapped(arc, 3))
    info = pa.parse_entry3_full(e3)
    app_blob = info['models'][0]['words'][13]
    e4n, new, region, changed = patch_e4(bytes(pa.get_entry_swapped(arc, 4)), app_blob)
    e3n, slots = renumber_slots(e3, info)
    out_arc, _, _ = l6ia.rebuild_archive(arc, {3: e3n, 4: e4n})
    stem = os.path.splitext(os.path.basename(base))[0]
    image = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.l6ia')
    out = os.path.join(ROOT, 'build', f'{stem}{SUFFIX}.hxf')
    open(image, 'wb').write(out_arc)
    subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'hxf.py'), 'pack', image, out, '--donor', STOCK],
                   check=True, capture_output=True)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'l6ia_verify.py'), image], capture_output=True, text=True)
    ok, msgs = check_image(arc, pa.load_l6ia_from_any(out)[0])
    ok &= 'ALL OK' in r.stdout
    print(('  ok   ' if 'ALL OK' in r.stdout else '  FAIL ') + 'every archive checksum holds (l6ia_verify)')
    print('\n'.join(msgs))
    print(f'\n{os.path.relpath(out, ROOT)}\nMD5 {hashlib.md5(open(out, "rb").read()).hexdigest()}\n' + ('ALL OK' if ok else 'PROBLEMS'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
