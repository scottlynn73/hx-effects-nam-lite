"""Read-only decoder for a model blob in Entry 4 (the App's or any block's), using the layout worked out for
tools/patch_amp.py's nam_host_blob:

    header {3, 2, T, nT, I, nI, P, sizeP, S, nS, N, nN}
    path/value table from word 12 to T ({len, ids...} paths and {1, value} values)
    T  node tree: nT 4-word nodes {tag, composite id or -1, first child's word offset, children}
       (root = node 0; children are contiguous nodes; a slot in the App model's slot table names its node by tag)
    P  parameter map (sizeP words; its own header, see nam_host_blob)
    N  parameter inits, nN x {path_off, pid, value_off, kind}
    I  pointer fix-up list, nI x {1, word_off}
    S  child graphs, nS x 2 words (nS = nT - 1)

    python3 re/appgraph.py e|s [tree|slots|check]
"""
import struct
import sys

from fw import effects, stomp, entry
from graphs import Graphs


class Blob:
    def __init__(self, app, blob_index=1, model_idx=0):
        self.app = app
        self.G = Graphs(app)
        self.b = self.G.blob(blob_index)
        b = self.b
        assert b[0] == 3 and b[1] == 2
        self.T, self.nT, self.I, self.nI, self.P, self.sP, self.S, self.nS, self.N, self.nN = b[2:12]
        self.nodes = [list(b[self.T + 4 * i: self.T + 4 * i + 4]) for i in range(self.nT)]
        self.model = self.G.info['models'][model_idx]
        self.by_tag = {}
        for i, nd in enumerate(self.nodes):
            self.by_tag.setdefault(nd[0], []).append(i)

    def node_of_word(self, off):
        """Node index whose record starts at word off."""
        k, r = divmod(off - self.T, 4)
        return k if r == 0 else None

    def children(self, i):
        nd = self.nodes[i]
        if not nd[3]:
            return []
        k = self.node_of_word(nd[2])
        return list(range(k, k + nd[3]))

    def parent(self):
        p = {}
        for i in range(self.nT):
            for c in self.children(i):
                p[c] = i
        return p

    def slots(self):
        """App slot table: (name, record) per slot; record {1, ptr, name, local id, tag, 1, ptr2, model}."""
        e3 = entry(self.app.img, 3)
        w = self.model['words']
        out = []
        for i in range(w[5]):
            r = struct.unpack_from('<8I', e3, w[9] + 32 * i)
            out.append((self.G.strings[r[2]], r))
        return out

    @staticmethod
    def cstr(e3, ptr):
        """A string in Entry 3 by pointer: tried as an offset into Entry 3 and as one into its string data."""
        for o in (ptr,):
            if 0 <= o < len(e3):
                t = e3[o:e3.find(b'\0', o)]
                if t and all(32 <= c < 127 for c in t):
                    return t.decode()
        return f'?{ptr:#x}'

    def path(self, off):
        n = self.b[off]
        return list(self.b[off + 1: off + 1 + n])

    def inits(self):
        return [list(self.b[self.N + 4 * k: self.N + 4 * k + 4]) for k in range(self.nN)]

    def fixups(self):
        return [list(self.b[self.I + 2 * k: self.I + 2 * k + 2]) for k in range(self.nI)]

    def subs(self):
        return [list(self.b[self.S + 2 * k: self.S + 2 * k + 2]) for k in range(self.nS)]

    def check(self):
        """Sections tile the blob; every node's children are in range; every non-root node has one parent."""
        secs = sorted([(self.T, 4 * self.nT), (self.P, self.sP), (self.N, 4 * self.nN), (self.I, 2 * self.nI),
                       (self.S, 2 * self.nS)])
        errs = []
        end = secs[0][0]
        for o, n in secs:
            if o != end:
                errs.append(f'gap/overlap at {o} (expected {end})')
            end = o + n
        if end != len(self.b):
            errs.append(f'sections end at {end}, blob is {len(self.b)}')
        seen = {}
        for i in range(self.nT):
            for c in self.children(i):
                if c is None or not 0 < c < self.nT:
                    errs.append(f'node {i}: child {c} out of range')
                elif c in seen:
                    errs.append(f'node {c}: two parents {seen[c]} and {i}')
                else:
                    seen[c] = i
        if len(seen) != self.nT - 1:
            errs.append(f'{self.nT - 1 - len(seen)} nodes without a parent')
        return errs


def unit(k):
    return Blob(effects if k == 'e' else stomp)


if __name__ == '__main__':
    bl = unit(sys.argv[1])
    what = sys.argv[2] if len(sys.argv) > 2 else 'check'
    if what == 'check':
        print(bl.check() or 'tree and sections OK')
    elif what == 'slots':
        for name, r in bl.slots():
            node = [c for c in bl.children(0) if bl.nodes[c][0] == r[4]]
            print(f'{name:20s} tag {r[4]:4d} model {r[7]:#x} root child {node}')
    elif what == 'tree':
        names = {r[4]: n for n, r in bl.slots()}

        def show(i, d):
            nd = bl.nodes[i]
            nm = names.get(nd[0], '') if d == 1 else ''
            c = '-' if nd[1] == 0xffffffff else hex(nd[1])
            print(f'{"  " * d}{i} {c} tag {nd[0]} {nm}')
            for ch in bl.children(i):
                show(ch, d + 1)
        show(0, 0)
