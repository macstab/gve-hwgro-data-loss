# Paired capture excerpts of five holes (run of 2026-12-22)

One run of the reproduction, captured on the sender and on the receiver at the same time.
For the first five loss holes in the receiver's capture, the packets of that connection
around the hole from both captures, as small pcap files and as text.

| File | What it is |
|---|---|
| `hole-<k>-snd.pcap` | Sender capture: the connection's data segments whose sequence number lies within 20 segments of hole k |
| `hole-<k>-rcv.pcap` | Receiver capture: the same connection, both directions, data within 20 segments of hole k and ACKs whose ack number lies there |
| `hole-<k>.txt` | The pair as text: a summary of the hole, then the sender packets, then the receiver packets |
| `hole-py.txt` | Full output of `tools/hole.py` for the run (totals, trigger table, five holes in full) |

The pcap files are classic pcap (microsecond timestamps, Ethernet), snap length 100:
headers plus at most 34 bytes of test-pattern payload per packet. They hold only the test
connections on port 7000 between the two test VMs (10.164.0.16 sender, 10.164.0.10
receiver). The full captures of the run, 317 MB on the sender and 42 MB on the receiver,
are not included.

## Environment

Two c3-standard-8 VMs in europe-west4-a, image `ubuntu-2404-noble-amd64-v20261217` from
`ubuntu-os-cloud`, gVNIC. Both: `uname -r` 7.0.0-1021-gcp, `/proc/version_signature`
"Ubuntu 7.0.0-1021.23~24.04.1-gcp 7.0.14", gve 1.0.0, `rx-gro-hw: on` and
`generic-receive-offload: on` (defaults). On the sender TSO and GSO off, as in
`repro/README.md`.

## Commands

Sender (`IF` is ens3):

    sudo ethtool -K "$IF" tso off gso off
    sudo tcpdump -i "$IF" -Q out -s 100 -B 1048576 -w snd.pcap
    nstat -n; ./rsc_send 7000 2

Receiver:

    sudo tcpdump -i "$IF" -s 100 -B 1048576 -w rcv.pcap tcp port 7000
    nstat -n; ./rsc_recv 10.164.0.16 7000 4 50

The receiver capture differs from "Analysing your own captures" in one point: it has no
`-Q in`, so it also holds the receiver's own ACKs and requests. Its incoming packets are the
same as with `-Q in`.

Then, with both pcaps on the receiver, from the repository root:

    python3 -I tools/hole.py snd.pcap rcv.pcap 7000 5 > hole-py.txt
    python3 -I tools/excerpt.py snd.pcap rcv.pcap 7000 hole 5
    TZ=UTC tcpdump -nn -S -v -r hole-<k>-snd.pcap      # and hole-<k>-rcv.pcap, for hole-<k>.txt

In the text files the summary at the top and the lines marked `^^` were added from the
pcap record lengths (in `tools/pcap.py` terms: `skblen` against `tot`). `-S` prints
absolute sequence numbers, so they match the summary and `hole-py.txt`. The receiver's
outgoing packets show `cksum ... (incorrect` because the card fills in the checksum.

## The run's numbers

| | Capture run | Trace run (no capture) |
|---|---|---|
| Duration (`rsc_recv`) | 2.008 s | 2.009 s |
| Bytes (4 connections, `recv` = `sent` on each, `bad 0`) | 3,791,847,428 | 3,775,987,716 |
| Sender `TcpRetransSegs` / `TCPDSACKRecvSegs` | 1,839 / 389 | 973 / 320 |
| Receiver nstat drop and truncation counters | none | `TCPBacklogDrop` 18 |
| tcpdump, sender | 2,744,144 captured, 2,963,746 received by filter, 0 dropped by kernel | |
| tcpdump, receiver | 392,669 captured, 393,956 received by filter, 0 dropped by kernel | |

`hole.py` on the capture run: 119 holes, 115 of them loss, 3 reordering, 1 not on a
sender segment boundary; `rcv_len_mismatch(skb!=ip_tot_len)` 173;
`rcv_trimmed_followed_by_hole` 115; `before_is_trimmed_aggregate_covering_hole` 115.
Every loss hole follows a receiver packet longer than its IPv4 length, and the excess
covers the hole exactly.

`repro/trim.bt` on the receiver during the trace run:

    @hwgro_segs[0]: 60121
    @trim_bytes:
    [1K, 2K)               8
    [2K, 4K)               7
    [4K, 8K)               8
    [8K, 16K)             12
    [16K, 32K)             9
    [32K, 64K)             8
    @trim_stack: ___pskb_trim+1 <- ip_rcv_core+829 <- ip_list_rcv+213 <- ... : 52 (46 via napi_complete_done, 6 via napi_gro_frags)

## The five holes

| Hole | Missing (seq) | Sender, sent once as | Receiver packet before the hole: length against IPv4 total length | Cut | Receiver's ACK |
|---|---|---|---|---|---|
| 1 | 1432232549 to 1432243813 (8 segments) | IP ID 46329 to 46336 | IP ID 46328: 12724 against 1460 | 11264 | IP ID 24156, ack 1432232549 |
| 2 | 1900800463 to 1900862415 (44) | IP ID 40511 to 40554 | IP ID 40510: 63412 against 1460 | 61952 | IP ID 34160, ack 1900800463, SACK from 1900862415 |
| 3 | 1901128143 to 1901190095 (44) | IP ID 40790 to 40833 | IP ID 40789: 63412 against 1460 | 61952 | IP ID 34176, ack 1901128143 |
| 4 | 1901586895 to 1901647439 (43) | IP ID 41162 to 41204 | IP ID 41161: 62004 against 1460 | 60544 | IP ID 34201, ack 1901586895, SACK from 1901647439 |
| 5 | 1901723599 to 1901725007 (1) | IP ID 41303 | IP ID 41302: 2868 against 1460 | 1408 | IP ID 34222, ack 1901723599, SACK from 1901725007 |

Hole 1 is on the connection to port 55572, holes 2 to 5 on the one to port 55588. In
hole 4 the first retransmission of the missing bytes (IP ID 41256, 59188 bytes against
1460) was trimmed as well; the sender sent 41 of the 43 segments a third time. The
examples at the end of `hole-py.txt` are other holes (the connection to port 55568,
sequence numbers relative to its ISN).

## How to read one pair (hole 1)

1. Sender (`hole-1.txt`, first part): IP ID 46328 (seq 1432231141:1432232549) is followed by IP ID 46329 to 46336, seq 1432232549 to 1432243813, 8 segments of 1408 bytes, then IP ID 46337.
2. Receiver: IP ID 46328 arrives with an IPv4 total length of 1460, but the packet is 12724 bytes long (a 12738-byte frame); the 11264 bytes past the IPv4 length are seq 1432232549 to 1432243813.
3. The next data packet the receiver sees is IP ID 46337 at seq 1432243813: IP ID 46329 to 46336 never arrive as packets of their own.
4. The receiver ACKs 1432232549 (IP ID 24156) and then sends duplicate ACKs with SACK from 1432243813: it kept the 1408 bytes of IP ID 46328 and dropped the 11264 behind them.
5. The sender retransmits seq 1432232549 to 1432243813 as IP ID 46359 to 46366, which fill the hole.
