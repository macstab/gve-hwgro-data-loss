#!/usr/bin/env python3
"""excerpt.py <sender.pcap> <receiver.pcap> <port> <out-prefix> [n]
Writes <out-prefix>-<k>-snd.pcap / -rcv.pcap for the first n receiver holes that follow a trimmed
packet (captured length > IP total length): all packets of that connection (both directions)
whose sequence or ack lies within 20 segments of the hole, from both captures."""
import collections
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pcap import tcp, lt

M = 0xffffffff


def records(path):
    with open(path, 'rb') as f:
        gh = f.read(24)
        e = '<' if struct.unpack('<I', gh[:4])[0] in (0xa1b2c3d4, 0xa1b23c4d) else '>'
        while True:
            h = f.read(16)
            if len(h) < 16:
                return
            cap = struct.unpack(e + 'IIII', h)[2]
            d = f.read(cap)
            wire = struct.unpack(e + 'IIII', h)[3]
            if d[12:14] == b'\x08\x00':
                yield gh, h + d, tcp(d[14:], wire - 14)


def main():
    sp, rp, port, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    n = int(sys.argv[5]) if len(sys.argv) > 5 else 3
    holes, maxend, prev = [], collections.defaultdict(lambda: None), {}
    for _, _, p in records(rp):
        if not p or p['sp'] != port or p['plen'] <= 0 or len(holes) >= n:
            continue
        cp, me = p['dp'], maxend[p['dp']]
        if me is not None and lt(me, p['seq']) and prev[cp]['skblen'] > prev[cp]['tot']:
            holes.append((cp, me, p['seq']))
        end = (p['seq'] + p['plen']) & M
        if me is None or lt(me, end):
            maxend[cp], prev[cp] = end, p
    for k, (cp, h0, h1) in enumerate(holes, 1):
        lo, hi = (h0 - 20 * 1408) & M, (h1 + 20 * 1408) & M
        inr = lambda x: not lt(x, lo) and lt(x, hi)
        for side, path in (('snd', sp), ('rcv', rp)):
            with open('%s-%d-%s.pcap' % (out, k, side), 'wb') as o:
                hdr = False
                for gh, rec, p in records(path):
                    if not hdr:
                        o.write(gh)
                        hdr = True
                    if p and ((p['sp'] == port and p['dp'] == cp and p['plen'] > 0 and inr(p['seq'])) or
                              (p['dp'] == port and p['sp'] == cp and inr(p['ack']))):
                        o.write(rec)
        print('hole %d: peer port %d seq [%d, %d)' % (k, cp, h0, h1))


if __name__ == '__main__':
    main()
