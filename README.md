# gve (DQO) with rx-gro-hw on: TCP payload silently discarded on the receiver

## Summary

On a VM with a gVNIC in the DQO queue format and hardware GRO enabled (the
default), the receiving kernel discards TCP payload that arrived intact. The
gve driver hands hardware-coalesced packets to GRO with `gso_segs` left at 0;
software GRO can then merge such a packet into a single segment it is holding
without updating the IPv4 total length, and `ip_rcv_core()` trims the merged
skb back to that stale length. No drop counter records it. The sender repairs
the loss by retransmission, so the application sees correct data and lower
throughput.

Mainline commit ea4c1176871f ("gve: fix SW coalescing when hw-GRO is used",
v7.1) sets `gso_segs`. Its message describes a performance effect only, it
carries no `Fixes:` tag and no `Cc: stable`, and kernels built from 7.0 still
show the loss. A receiver on a kernel that contains the fix (Ubuntu 26.10,
7.3.0-1005-gcp) trims no packet in the same test, while a 7.0 receiver in the
same session does. This report shows that the missing `gso_segs` loses data,
and asks for the fix in the affected stable and distribution kernels.

## Environment

| Item | Value |
|---|---|
| Zone | europe-west4-a |
| Sender | c3-standard-8 |
| Receivers | c3-standard-8 and c4-standard-8 |
| Image | ubuntu-2404-noble-amd64-v20261217 (Ubuntu 24.04.5) |
| Kernel | 7.0.0-1021-gcp #23~24.04.1 |
| Driver | gve 1.0.0, "DQO RDA queue format", "GVE queue format 3" |
| MTU | 1460 |
| Receiver offloads | `rx-gro-hw: on`, `generic-receive-offload: on` (defaults) |
| Rings, queues | RX/TX 1024, RX buffer 4096, 8 queues each way |
| TCP | cubic, timestamps on, SACK on |

Control session (second session, same zone and machine type, three new VMs):

| Item | Value |
|---|---|
| Sender, affected receiver | c3-standard-8, ubuntu-2404-noble-amd64-v20261217, 7.0.0-1021-gcp #23~24.04.1 |
| Fixed receiver | c3-standard-8, ubuntu-2610-stonking-amd64-v20261130 (Ubuntu 26.10), 7.3.0-1005-gcp #5-Ubuntu (`/proc/version_signature`: Ubuntu 7.3.0-1005.5-gcp 7.3.1) |
| Fixed receiver driver | gve 1.0.0, "DQO RDA queue format", "GVE queue format 3"; `rx-gro-hw: on`, `generic-receive-offload: on` (defaults) |

Rings, queues, MTU and the TCP sysctls are the same on both receivers.

## Steps to reproduce

Two plain-socket C programs, Linux kernel TCP on both ends, no dependencies
(`repro/`, about 110 lines each).

    sudo apt-get install -y gcc
    gcc -O2 -Wall -o rsc_send rsc_send.c
    gcc -O2 -Wall -o rsc_recv rsc_recv.c

    # sender: start it first; it serves until Ctrl-C
    # (TSO/GSO off only so that a capture on the sender shows every wire segment)
    sudo ethtool -K ens3 tso off gso off
    nstat -n; ./rsc_send 7000 2

    # receiver, all defaults, with the sender's internal address
    nstat -n; ./rsc_recv <sender-ip> 7000 4 50

    # sender, after the receiver has exited and rsc_send was stopped
    nstat | grep -E 'TcpRetransSegs|TCPDSACKRecvSegs'

The sender writes a byte stream with `MSG_MORE`, so PSH is rare. The receiver
reads and verifies every byte and sends a 32-byte request every 50 µs, so the
sender's ACK number changes inside its runs of segments.

To see the discard on the receiver during the load: `sudo bpftrace trim.bt`
(Ctrl-C after the load to print). `repro/README.md` has the details.

## Expected and observed

Expected: no retransmissions beyond the occasional spurious one, as with
`rx-gro-hw off`.

Observed, 2-second runs, 4 connections:

| Run | Receiver | rx-gro-hw | Software GRO | Sender TSO | Packets trimmed on the receiver | Holes / segments lost | TcpRetransSegs | Spurious (DSACK) |
|---|---|---|---|---|---|---|---|---|
| m1 | c3 | on | on | off | 114 | 98 / 975 | 1032 | 15 |
| m2 | c3 | on | on | off | 52 | 48 / 630 | 680 | 1 |
| n1, receiver sends no requests | c3 | on | on | off | 19 | 17 / 693 | 756 | 0 |
| t1 | c3 | on | on | on (default) | 129 | 73 holes directly after a trimmed packet | 579 | 88 |
| c4m | c4 | on | on | off | 18 | 13 / 101 | 116 | 3 |
| g1 | c3 | **off** | on | off | 0 | 0 | 0 | 0 |
| g2 | c3 | **off** | on | off | 0 | 0 | 33 | 33 |
| c4g | c4 | **off** | on | off | 0 | 0 | 1 | 1 |
| s1 | c3 | on | **off** | off | 0 | 0 | 448 | 8 |
| s2 | c3 | on | **off** | off | 0 | 0 | 78 | 1 |
| *Control session* | | | | | | | | |
| f1 | c3, **7.3 (fix)** | on | on | off | 0 | 0 / 0 | 461 | 47 |
| f2 | c3, **7.3 (fix)** | on | on | off | 0 | 0 / 0 | 96 | 4 |
| f3 | c3, **7.3 (fix)** | on | on | off | 0 | 0 / 0 | 140 | 2 |
| ft1, bpftrace, no capture | c3, **7.3 (fix)** | on | on | off | 0 (`___pskb_trim` calls) | not captured | 4 | 4 |
| o1 | c3, 7.0 | on | on | off | 157 | 131 / 1430 | 1492 | 2 |
| o2 | c3, 7.0 | on | on | off | 59 | 49 / 518 | 992 | 2 |
| ot1, bpftrace, no capture | c3, 7.0 | on | on | off | 518 (`___pskb_trim` calls) | not captured | 4498 | 188 |
| fg1 | c3, **7.3 (fix)** | **off** | on | off | 0 | 0 / 0 | 48 | 48 |

Rows m1 to s2 use 7.0.0-1021-gcp on both ends. In the control session the
sender is the same for all rows, and the runs were taken in the order o1, o2,
f1, f2, f3, fg1, ft1, ot1. The f runs show 2 to 4 holes each in the receiver's
capture; all are reordering, filled by the late original, not loss.

In every run sent bytes equal received bytes and no byte is wrong. Every drop
counter on the receiver stays 0: `ethtool -S` (device and per queue),
`/proc/net/softnet_stat`, nstat, except the TCP backlog drops noted for s1,
s2, f1 to f3 and o2; the bpftrace probes can add such drops too. The retransmissions of s1 and s2 are a different matter: with software GRO off the receiver's CPU saturates and TCP
counts those drops itself (`TCPBacklogDrop` 126 and 13).

The non-spurious retransmissions of f1 to f3 (414, 92 and 138) are likewise
counted on the receiver: `TCPBacklogDrop` 9, 2 and 3 (`PruneCalled` 102, 30
and 6), with the receive capture running. With the fix the device aggregates
reach software GRO with `gso_segs` around 45 and are merged into larger skbs,
so one backlog drop costs about 45 segments, which agrees with those counts;
this attribution is arithmetic, not traced per segment. Without the capture
(ft1) the fixed receiver retransmits 4 segments, all spurious. The affected
receiver also counted `TCPBacklogDrop` 21 in o2, on top of its 49 holes.

## Evidence

**The segments left the sender.** With TSO and GSO off the sender's capture
holds every wire segment. Its packet count matches the card's `tx_packets`
delta within the 4 to 9 packets of the ssh session; tx drops, tx timeouts and
capture drops are 0.

**The receiver had the bytes and cut them off.** In the receiver's capture
every hole directly follows a packet whose real length exceeds the length its
IPv4 header states (for example 25396 bytes against 1460), and the excess
covers the hole exactly. All 98 holes of run m1 have this form. bpftrace on the
receiver (`evidence/trace-7.0-first-session.txt`, run b1):

- `gso_segs` of hardware-coalesced packets entering `inet_gro_receive`: 0 for
  all 153,860;
- `___pskb_trim` called 4160 times from `ip_rcv_core`, equal to the 4160
  trimmed packets in that run's capture, cutting 1 KB to 64 KB each.

**A kernel with the fix does not trim.** The fixed receiver's kernel contains
ea4c1176871f: `gve_rx_complete_rsc()` in drivers/net/ethernet/google/gve/gve_rx_dqo.c
of the linux-gcp 7.3.0 source (orig tarball, function at line 1003) ends with
`shinfo->gso_segs = rsc_segments;` (line 1054), computed from the payload
length as in the commit; the Ubuntu delta touches no gve receive file
(`evidence/source-7.3-receiver.txt`; the archive held the source of 7.3.0-1008.8, the
running kernel is 7.3.0-1005.5 on the same 7.3 base). The running `gve.ko`
imports `eth_get_headlen`, which the fixed function calls; the 7.0 module
does not (`evidence/source-7.0-receiver.txt`). It does not import
`tcp_gro_complete`, so bda3c8381653 is not in it. In the same session
(control rows above):

- bpftrace (`repro/trim.bt`) on the fixed receiver, run ft1: `gso_segs` of
  hardware-coalesced packets entering `inet_gro_receive` is never 0
  (1 to 46; 56,804 of them 45), and `___pskb_trim` is not called. On the 7.0
  receiver, run ot1: `gso_segs` 0 for all 76,020, `___pskb_trim` called 518
  times.
- In the captures of f1 to f3 no packet is longer than its IPv4 length and no
  hole is loss; o1 and o2 show 157 and 59 such packets and 131 and 49 holes,
  each directly after one of them, as in the first session.

**Three holes in full** (`evidence/holes-in-full.txt`). Each
has the same shape: a PSH segment ends a run; two segments follow back to back,
the second with a new ACK number, and the device delivers each alone; the rest
of the run arrives as one hardware aggregate, which software GRO merges into
the second segment and `ip_rcv_core` then cuts off.

| Hole | Segments | Packet before the hole, on the receiver |
|---|---|---|
| seq 746851305 to 746875241 | 17 (IP ID 24592 to 24608) | seq 746849897, IP ID 24591: skb length 25396, IPv4 length 1460 |
| seq 747375337 to 747399273 | 17 | seq 747373929: skb length 25396, IPv4 length 1460 |
| seq 747437289 to 747449961 | 9 | skb length 14132, IPv4 length 1460 |

**What triggers it.** Counted over every receiver packet of more than one
segment:

| Condition | Share trimmed |
|---|---|
| Preceding segment carried PSH | 0 of 240,295 |
| Preceding segment without PSH, c3 | 19% (m1), 13% (m2) |
| Preceding segment without PSH, c4 | 1.0% |
| Gap to the preceding segment under 2 µs | 2.7% |
| 2 to 20 µs | 1.1% |
| 20 to 200 µs | 0.12% |
| 200 µs or more | 0% |

A changed ACK number, window or timestamp value inside a run raises the rate
but is not needed: run n1 has none and still loses 693 segments.

## Mechanism

`gve_rx_complete_rsc()` in 7.0 sets `gso_type` and `gso_size` of a
hardware-coalesced skb and leaves `gso_segs` at 0. GRO takes its segment count
for such a packet from `gso_segs` (`NAPI_GRO_CB(skb)->count =
skb_shinfo(skb)->gso_segs`). Merged into a held single segment, the result
still counts one segment, so GRO completes it as a single packet and does not
rewrite the IPv4 total length. `ip_rcv_core()` then trims the skb to that
length.

The last two sentences are inferred from the source and agree with the trace;
the trace shows the `gso_segs` value and the trim, not the merge itself.

## Ruled out

- The network and the sender: capture and tx counters agree.
- The device or the receive ring losing data: the skb holds the bytes; all rx
  counters are 0.
- The device writing a wrong length: packets delivered alone are always
  consistent.
- Software GRO alone: with `rx-gro-hw off` there is no loss on c3 or c4.
- One machine type: c3 and c4 both show it.
- An unusual sender: the kernel's default sender with TSO on shows it too.
- Issue #103 of GoogleCloudPlatform/compute-virtual-ethernet-linux: that is
  forwarded traffic dropped for its checksum state, a different symptom.

## Workaround

On the receiver: `ethtool -K <if> rx-gro-hw off`.

A sender can avoid most of it by setting PSH on the last segment of every
burst; no packet following a PSH segment was trimmed.

## Request

- Backport ea4c1176871f, or bda3c8381653 ("gve: fix checksum state and
  gso_segs of HW-GRO packets", tagged for stable), to the kernels that carry
  e637c244b954 ("gve: Advertise NETIF_F_GRO_HW instead of NETIF_F_LRO"),
  including linux-gcp 7.0.
- Record that the missing `gso_segs` causes loss of received data, not only
  less coalescing.

## Not proven

- That the source of 7.0.0-1021-gcp lacks ea4c1176871f: inferred from
  `gso_segs == 0` on every hardware-coalesced packet, from its `gve.ko` not
  importing `eth_get_headlen`, and from mainline 7.0; the package source was
  not read.
- That the fix removes the loss on 7.0 itself: ea4c1176871f was tested only as
  part of 7.3.0-1005-gcp (Ubuntu 26.10), where the loss is gone; a 7.0 kernel
  with the backport, and bda3c8381653, were not tested.
- That the commit alone removes the loss: 7.3 differs from 7.0 in more than
  gve. The trace shows the driver change at work (`gso_segs` set, no trim).
- IPv6, other kernel versions, the out-of-tree driver: not tested.
- Why the device delivers one segment alone just before an aggregate: device
  behaviour, legitimate in itself.
