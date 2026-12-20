#!/usr/bin/env python3
"""bad.py <sender.pcap> <receiver.pcap> <port>

Receiver packets whose captured length (skb->len) exceeds the IP total length are "bad
aggregates": the stack trims them to the IP length (ip_rcv), so the rest is dropped silently.
For every receiver packet that holds more than one segment's worth of data (by skb length) it
classifies good vs bad and describes the sender segments: the predecessor of the first covered
segment (length, PSH, which fields changed, gap) and whether header fields change inside the
covered segments. Prints counts per feature, so the bad rate per feature can be read off."""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pcap import packets, tcp, fl

M = 0xffffffff


def load(path, port):
    d = collections.defaultdict(list)
    for t, ip, wire in packets(path):
        p = tcp(ip, wire)
        if p and p['sp'] == port and p['plen'] > 0 and not p['flags'] & 2:
            d[p['dp']].append((t, p))
    return d


def main():
    snd, rcv, port = load(sys.argv[1], int(sys.argv[3])), load(sys.argv[2], int(sys.argv[3])), int(sys.argv[3])
    feat = collections.Counter()
    shown = 0
    for cp, R in rcv.items():
        first = {}
        for i, (t, p) in enumerate(snd.get(cp, [])):
            first.setdefault(p['seq'], i)
        S = snd.get(cp, [])
        for t, p in R:
            hdr = p['tot'] - p['plen']
            data = p['skblen'] - hdr          # bytes really in the skb
            mss = 1408
            if data <= mss:
                continue
            bad = p['skblen'] != p['tot']
            k = first.get(p['seq'])
            if k is None or k == 0:
                feat[('unmatched', bad)] += 1
                continue
            pt, pp = S[k - 1]
            ft, fp = S[k]
            # sender segments covered by the skb's real data
            cov, end, j = [], p['seq'], k
            while j < len(S) and len(cov) < 200 and ((end - p['seq']) & M) < data:
                if S[j][1]['seq'] == end:
                    cov.append(S[j][1])
                    end = (end + S[j][1]['plen']) & M
                j += 1
            inside = '+'.join(f for f in ('ack', 'win', 'ts') if len({c[f] for c in cov}) > 1) or 'none'
            ch = '+'.join(f for f in ('ack', 'win', 'ts') if pp[f] != fp[f]) or 'none'
            g = (ft - pt) * 1e6
            gb = '<2us' if g < 2 else '2-20us' if g < 20 else '20-200us' if g < 200 else '>=200us'
            for name, val in (('prev_len', 'short' if pp['plen'] < mss else 'full'),
                              ('prev_psh', 'P' if pp['flags'] & 8 else '-'),
                              ('prev_change', ch), ('prev_gap', gb), ('inside_change', inside),
                              ('prev_short_and_change', ('short' if pp['plen'] < mss else 'full') + '/' + ch),
                              ('all', '-')):
                feat[(name, val, bad)] += 1
            if bad and shown < 6:
                shown += 1
                print('bad: port %d seq=%d ip_len=%d skb_len=%d (%d segments of data) prev: len=%d %s gap=%.1fus change=%s; inside=%s'
                      % (cp, p['seq'], p['tot'], p['skblen'], -(-data // mss), pp['plen'], fl(pp['flags']), g, ch, inside))
    print('\nfeature value: good bad bad-rate')
    for k in sorted({k[:2] for k in feat if len(k) == 3}):
        gd, bd = feat[k + (False,)], feat[k + (True,)]
        print('%-22s %-16s good=%-7d bad=%-5d rate=%.4f' % (k[0], k[1], gd, bd, bd / max(1, gd + bd)))
    print('unmatched', feat[('unmatched', False)], feat[('unmatched', True)])


if __name__ == '__main__':
    main()
