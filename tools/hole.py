#!/usr/bin/env python3
"""hole.py <sender.pcap> <receiver.pcap> <port> [examples]

Matches the data stream of every connection (sender port <port>) in a capture taken on the
sender's interface against a capture taken on the receiver's interface.

A hole is a receiver-side jump: a data packet starts above the highest byte received so far.
For every hole it checks on the sender side that the missing bytes were transmitted as
original segments before the segment that follows the hole, and that they were retransmitted
later; on the receiver side, whether the bytes were filled by the retransmission (IP ID of the
retransmission) or by the late original (reordering).

Then the trigger table: for every original sender segment b that directly follows original a
(b.seq == a.end), which header fields differ (ack, win, TSval), the sender-side gap, and
whether a hole starts right after b (b delivered, the next segments lost)."""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pcap import packets, tcp, fl, lt

M = 0xffffffff


def load(path, port):
    """Per connection (peer port): data segments from the sender, and the SYN-ACK ISN."""
    data, isn = collections.defaultdict(list), {}
    for t, ip, wire in packets(path):
        p = tcp(ip, wire)
        if not p or p['sp'] != port:
            continue
        if p['flags'] & 2:
            isn[p['dp']] = (p['seq'] + 1) & M
        elif p['plen'] > 0:
            p['end'] = (p['seq'] + p['plen']) & M
            data[p['dp']].append((t, p))
    return data, isn


def line(tag, t, t0, p, base):
    return '  %s %+10.1fus seq=%-10d len=%-5d %-3s id=%-5d ack=%-10d win=%-5d tsval=%d%s' % (
        tag, (t - t0) * 1e6, (p['seq'] - base) & M, p['plen'], fl(p['flags']), p['id'],
        p['ack'], p['win'], p['ts'], '' if p['skblen'] == p['tot'] else ' SKBLEN=%d!=%d' % (p['skblen'], p['tot']))


def main():
    sp, rp, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
    nex = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    snd, isn = load(sp, port)
    rcv, _ = load(rp, port)
    tot = collections.Counter()
    trig = collections.Counter()
    examples = []
    for cp in sorted(snd):
        S, R = snd[cp], rcv.get(cp, [])
        base = isn.get(cp, 0)  # relative to the ISN when the SYN-ACK was captured, else absolute
        # sender: original vs retransmission
        maxend, orig, retx, oidx = None, [], collections.defaultdict(list), {}
        for i, (t, p) in enumerate(S):
            if maxend is None or not lt(p['seq'], maxend):
                oidx[p['seq']] = len(orig)
                orig.append((i, t, p))
            else:
                retx[p['seq']].append((i, t, p))
            if maxend is None or lt(maxend, p['end']):
                maxend = p['end']
        tot['snd_segments'] += len(S)
        tot['snd_originals'] += len(orig)
        tot['snd_retransmissions'] += len(S) - len(orig)
        tot['snd_psh_originals'] += sum(1 for _, _, p in orig if p['flags'] & 8)
        # receiver: holes
        holes, maxend, prev = [], None, None
        for j, (t, p) in enumerate(R):
            if maxend is not None and lt(maxend, p['seq']):
                holes.append((maxend, p['seq'], prev, j))
            if maxend is None or lt(maxend, p['end']):
                maxend, prev = p['end'], j
        tot['rcv_packets'] += len(R)
        tot['rcv_len_mismatch(skb!=ip_tot_len)'] += sum(1 for _, p in R if p['skblen'] != p['tot'])
        tot['rcv_aggregates'] += sum(1 for _, p in R if p['plen'] > 1500)
        bads = {j for j, (_, p) in enumerate(R) if p['skblen'] > p['tot']}
        tot['rcv_trimmed_followed_by_hole'] += sum(1 for _, _, jb, _ in holes if jb in bads)
        hstart = {}
        for h0, h1, jb, ja in holes:
            tot['holes'] += 1
            k0, k1 = oidx.get(h0), oidx.get(h1)
            if k0 is None or k1 is None:
                tot['hole_not_on_segment_boundary_in_sender'] += 1
                continue
            miss = orig[k0:k1]
            covered = all(miss[x][2]['end'] == miss[x + 1][2]['seq'] for x in range(len(miss) - 1)) \
                and miss[-1][2]['end'] == h1
            tot['hole_segments'] += len(miss)
            tot['hole_bytes'] += (h1 - h0) & M
            tot['hole_sent_contiguous' if covered else 'hole_NOT_fully_sent'] += 1
            # retransmitted later?
            rtx = [retx[p['seq']] for _, _, p in miss]
            tot['hole_segments_retransmitted'] += sum(1 for r in rtx if r)
            # receiver fill: by retransmission IP ID or by the original's IP ID?
            rids = {(r[2]['seq'], r[2]['id']) for rr in rtx for r in rr}
            oids = {(p['seq'], p['id']) for _, _, p in miss}
            reorder = False
            for t, p in R[ja + 1:]:
                if not lt(p['seq'], h0) and lt(p['seq'], h1):
                    k = (p['seq'], p['id'])
                    reorder |= k in oids
                    tot['fill_by_retransmission' if k in rids else
                        'fill_by_original(reorder)' if k in oids else 'fill_unmatched'] += 1
            kind = 'REORDER' if reorder else 'LOSS'
            tot['%s_holes' % kind] += 1
            tot['%s_hole_segments' % kind] += len(miss)
            tot['%s_hole_segments_retransmitted' % kind] += sum(1 for r in rtx if r)
            # receiver packet before the hole: alone (one segment) or aggregate
            bt, bp = R[jb]
            tot['before_alone' if bp['plen'] == miss[0][2]['plen'] else 'before_aggregate'] += 1
            real = bp['skblen'] - (bp['tot'] - bp['plen'])   # payload bytes really in the skb
            tot['before_is_trimmed_aggregate_covering_hole' if (bp['seq'] + real) & M == h1 else
                'before_is_trimmed_aggregate_partly' if real > bp['plen'] else 'before_is_normal_packet'] += 1
            hstart[h0] = (h1, jb, ja, k0, k1)
            if len(examples) < nex and not reorder:
                examples.append((cp, base, h0, h1, jb, ja, k0, k1, S, R, orig, rtx))
        # trigger table over consecutive originals
        for x in range(1, len(orig)):
            (_, ta, a), (_, tb, b) = orig[x - 1], orig[x]
            if b['seq'] != a['end']:
                continue
            ch = '+'.join(f for f, k in (('ack', 'ack'), ('win', 'win'), ('ts', 'ts')) if a[k] != b[k]) or 'none'
            ctx = 'afterPSH' if a['flags'] & 8 else 'midrun'
            g = (tb - ta) * 1e6
            gb = '<2us' if g < 2 else '2-20us' if g < 20 else '20-200us' if g < 200 else '>=200us'
            out = 'loss_after' if b['end'] in hstart else ('b_lost' if b['seq'] in hstart else 'ok')
            trig[(ctx, ch, gb, out)] += 1
    print('== totals')
    for k in sorted(tot):
        print('%s %d' % (k, tot[k]))
    print('\n== trigger table: context changed-fields sender-gap -> ok / loss_after / b_lost')
    keys = sorted({k[:3] for k in trig})
    for k in keys:
        ok, la, bl = (trig[k + (o,)] for o in ('ok', 'loss_after', 'b_lost'))
        print('%-9s %-11s %-9s ok=%-8d loss_after=%-5d b_lost=%-5d rate=%.4f' % (k + (ok, la, bl, la / max(1, ok + la + bl))))
    for n, (cp, base, h0, h1, jb, ja, k0, k1, S, R, orig, rtx) in enumerate(examples, 1):
        print('\n== example %d: connection peer port %d, hole [%d, %d) = %d bytes, %d segments'
              % (n, cp, (h0 - base) & M, (h1 - base) & M, (h1 - h0) & M, k1 - k0))
        t0 = orig[k0][1]
        print(' sender capture (originals around the hole; * = missing at receiver):')
        for x in range(max(0, k0 - 4), min(len(orig), k1 + 3)):
            if k0 + 2 <= x < k1 - 1:
                if x == k0 + 2:
                    print('  ...   (%d more missing segments)' % (k1 - k0 - 3))
                continue
            i, t, p = orig[x]
            print(line('*' if k0 <= x < k1 else ' ', t, t0, p, base))
        r = [rr[0] for rr in rtx if rr]
        if r:
            print(' sender retransmissions of the missing bytes (first, last of %d):' % len(r))
            for i, t, p in (r[0], r[-1]) if len(r) > 1 else r:
                print(line('R', t, t0, p, base))
        tr = R[ja][0]
        print(' receiver capture (packets around the hole, times relative to the packet after the hole):')
        for j in range(max(0, jb - 3), min(len(R), ja + 3)):
            t, p = R[j]
            print(line('>' if j == ja else ('<' if j == jb else ' '), t, tr, p, base))
        fills = [(t, p) for t, p in R[ja + 1:] if not lt(p['seq'], h0) and lt(p['seq'], h1)]
        if fills:
            print(' receiver: first fill of the hole:')
            print(line('F', fills[0][0], tr, fills[0][1], base))


if __name__ == '__main__':
    main()
