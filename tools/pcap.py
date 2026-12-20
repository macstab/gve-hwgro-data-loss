"""pcap.py: minimal pcap reader and IPv4/TCP header parser (stdlib only)."""
import struct


def packets(path):
    """Yield (time, ip_bytes, ip_len_on_wire) for IPv4 packets of an Ethernet or Linux-cooked pcap."""
    with open(path, 'rb') as f:
        gh = f.read(24)
        magic = struct.unpack('<I', gh[:4])[0]
        e = '<' if magic in (0xa1b2c3d4, 0xa1b23c4d) else '>'
        div = 1e9 if magic in (0xa1b23c4d, 0x4d3cb2a1) else 1e6
        link = struct.unpack(e + 'I', gh[20:24])[0]
        off = 14 if link == 1 else 16
        while True:
            h = f.read(16)
            if len(h) < 16:
                return
            s, frac, cap, wire = struct.unpack(e + 'IIII', h)
            d = f.read(cap)
            if link == 1 and d[12:14] != b'\x08\x00':
                continue
            yield s + frac / div, d[off:], wire - off


def tcp(ip, wire=0):
    """Parse an IPv4/TCP header into a dict (None if not TCP); skblen = captured packet length."""
    vihl, _, tot, ipid, _, _, proto = struct.unpack('>BBHHHBB', ip[:10])
    if proto != 6:
        return None
    ihl = (vihl & 15) * 4
    th = ip[ihl:]
    sp, dp, seq, ack, offfl, win = struct.unpack('>HHIIHH', th[:16])
    doff = (offfl >> 12) * 4
    opts, i, ts, sack = th[20:doff], 0, 0, []
    while i < len(opts):
        k = opts[i]
        if k == 0:
            break
        if k == 1:
            i += 1
            continue
        if i + 1 >= len(opts) or opts[i + 1] < 2:
            break
        ln = opts[i + 1]
        if k == 8 and ln == 10:
            ts = struct.unpack('>I', opts[i + 2:i + 6])[0]
        elif k == 5:
            sack = [struct.unpack('>II', opts[j:j + 8]) for j in range(i + 2, i + ln - 7, 8)]
        i += ln
    return dict(id=ipid, sp=sp, dp=dp, seq=seq, ack=ack, flags=offfl & 0x1ff, win=win,
                plen=tot - ihl - doff, ts=ts, sack=sack, tot=tot, skblen=wire)


def fl(f):
    return ''.join(c for b, c in ((1, 'F'), (2, 'S'), (4, 'R'), (8, 'P'), (16, '.')) if f & b)


def lt(a, b):
    """Sequence-space a < b."""
    return a != b and ((b - a) & 0xffffffff) < 0x80000000
