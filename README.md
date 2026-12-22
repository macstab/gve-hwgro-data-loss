# gve (DQO) with rx-gro-hw on: TCP payload silently discarded on the receiver

## Start here

- **Am I affected?** On the receiving VM:

      IF=$(ip route show default | awk '{print $5; exit}')
      ethtool -i "$IF" | grep '^driver'      # driver: gve
      ethtool -k "$IF" | grep rx-gro-hw      # rx-gro-hw: on   (not "[fixed]")
      cat /proc/version_signature            # Ubuntu 7.0.0-10xx.*-gcp

  All three as shown, on a `linux-gcp-7.0` kernel whose changelog lacks
  "gve: fix SW coalescing when hw-GRO is used": affected.
- **Workaround:** `sudo ethtool -K "$IF" rx-gro-hw off` (not persistent across reboots;
  see "Workaround").
- **Reproduce:** `repro/README.md` (two VMs, about 15 minutes, 2-second load).
- **Track the fix:** https://bugs.launchpad.net/bugs/2193565
- **Read the full article:** [Received, then destroyed: Ubuntu's Google Cloud kernel silently cuts up to 61 KB off TCP packets it already holds](https://medium.com/@schnapka.christian/received-then-destroyed-ubuntus-google-cloud-kernel-silently-cuts-up-to-61-kb-off-tcp-packets-it-a99a6388ab9d)
  (Medium), or the [shorter version on LinkedIn](https://www.linkedin.com/pulse/your-google-cloud-vm-received-tcp-data-kernel-threw-away-schnapka-4d95e).

## Status (2026-12-20)

- Affected: Ubuntu's linux-gcp-7.0 package (noble), measured on 7.0.0-1021-gcp,
  the newest published version (7.0.0-1021.23~24.04.1; nothing newer in
  -proposed). Details under "Affected kernels".
- Not affected by default: mainline v7.0 and linux-7.0.y, where gve advertises
  LRO, off by default, and no hardware GRO.
- Fixed upstream: ea4c1176871f (v7.1) closes the path described here;
  bda3c8381653 (v7.4-rc5, stable 7.3.10) completes the `gso_segs` fix.
  Stable 6.18.69 (2026-12-19) carries ea4c1176871f, 0c7025fd24db and
  bda3c8381653.
- Not yet in any published or proposed linux-gcp-7.0 package. Reported to
  Ubuntu as Launchpad bug #2193565:
  https://bugs.launchpad.net/bugs/2193565
- Write-up: the full article with the source walk-through is on Medium:
  https://medium.com/@schnapka.christian/received-then-destroyed-ubuntus-google-cloud-kernel-silently-cuts-up-to-61-kb-off-tcp-packets-it-a99a6388ab9d
  A shorter version is on LinkedIn:
  https://www.linkedin.com/pulse/your-google-cloud-vm-received-tcp-data-kernel-threw-away-schnapka-4d95e
- Related prior report: issue #103 of GoogleCloudPlatform/compute-virtual-ethernet-linux
  (forwarded traffic, closed).
  https://github.com/GoogleCloudPlatform/compute-virtual-ethernet-linux/issues/103
  This report describes a second failure path on locally delivered traffic;
  see "Relation to issue #103".

## Files

| Path | What it is |
|---|---|
| `README.md` | This report: affected kernels, all runs, evidence, mechanism, not proven |
| `repro/rsc_send.c` | Sender: serves N-second byte streams with `MSG_MORE` on a port until Ctrl-C |
| `repro/rsc_recv.c` | Receiver: opens C connections, verifies every byte, sends a 32-byte request every I µs |
| `repro/trim.bt` | bpftrace: `gso_segs` of hardware-merged packets, and what `___pskb_trim` cuts, with stack |
| `repro/README.md` | Step-by-step reproduction, expected output, cleanup |
| `evidence/trace-7.0-first-session.txt` | bpftrace output of run b1 (153,860 packets with `gso_segs` 0, 4,160 trims) |
| `evidence/holes-in-full.txt` | Three loss holes: sender and receiver packets around each |
| `evidence/pcap/` | Paired sender and receiver pcap excerpts of five holes from one run, with text renderings |
| `evidence/source-7.0-receiver.txt`, `evidence/source-7.3-receiver.txt` | Source and module checks of the 7.0 and 7.3 receivers |
| `tools/pcap.py` | Minimal pcap reader and IPv4/TCP parser used by the other tools |
| `tools/hole.py` | Matches a sender and a receiver capture: holes, loss vs reordering, trimmed packets, trigger table |
| `tools/bad.py` | Trim rate of multi-segment receiver packets by feature of the preceding sender segment |
| `tools/excerpt.py` | Writes small sender/receiver pcaps around the first n holes |

## Summary

On Ubuntu's linux-gcp-7.0 kernel, on a VM with a gVNIC in the DQO queue format
and hardware GRO enabled (the default there), the receiving kernel discards
TCP payload it already holds. No counter records it. The sender repairs the
loss by retransmission, so the application receives correct data. In these
2-second runs no throughput difference was visible: affected runs moved as
many bytes as the controls (m1 4.17 GB, o1 3.96 GB, f1 3.79 GB).

The cause, from source: the gve driver hands hardware-coalesced packets to GRO
with `gso_segs` left at 0. When GRO holds a single segment and the next packet
of the flow is such a hardware aggregate, `tcp_gro_receive()` merges the
aggregate into the held segment before its flush check; the merged skb still
counts one segment, so `gro_complete()` skips `inet_gro_complete()`, the IPv4
total length keeps the single segment's value, and `ip_rcv_core()` trims the
skb back to it. The trim increments no MIB counter and has no drop reason.
Only this arrival order trims (see "Mechanism").

Mainline v7.0 is not affected by default: there gve advertises `NETIF_F_LRO`,
off by default, and has no hardware GRO. The two commits that turn hardware
GRO on, e637c244b954 ("gve: Advertise NETIF_F_GRO_HW instead of
NETIF_F_LRO") and 3c398063ef01 ("gve: Enable hw-gro by default if device
supported"), first appear in mainline v7.1, in the same series as
ea4c1176871f ("gve: fix SW coalescing when hw-GRO is used"), which sets
`gso_segs`. Ubuntu's linux-gcp-7.0 took the first two with an upstream stable
patchset (from 7.0.0-1017) but not ea4c1176871f, whose message describes only
a coalescing effect and carries no `Fixes:` tag and no `Cc: stable`. Stable
6.18.55 to 6.18.68 have the same combination.

A receiver on a kernel that contains ea4c1176871f (Ubuntu 26.10,
7.3.0-1005-gcp) trims no packet in the same test, while a 7.0.0-1021-gcp
receiver in the same session does.

## Affected kernels

| Kernel | Hardware GRO | `gso_segs` set by gve | This loss | Basis |
|---|---|---|---|---|
| Ubuntu linux-gcp-7.0 7.0.0-1021.23~24.04.1 | on by default | no | yes | measured (this report); source: the package's diff.gz applied to mainline v7.0 leaves `gve_rx_complete_rsc()` without `gso_segs`; changelog has e637c244b954 and 3c398063ef01, not ea4c1176871f or bda3c8381653 |
| Ubuntu linux-gcp-7.0 7.0.0-1017, -1018 and -1019 (the changelog has no -1020) | on by default (changelog: the two patches first shipped in 7.0.0-1017.19~24.04.1; issue #103 shows `rx-gro-hw` on with 7.0.0-1017-gcp) | no (the fix is absent even in 7.0.0-1021) | expected, not tested | changelog, issue #103 |
| Ubuntu 7.0.0-1014-gcp | `rx-gro-hw: off [fixed]` (issue #103) | no | not expected (inferred: no hardware aggregates) | issue #103 |
| Other Ubuntu kernels on the 7.0.0-41.41 base (for example 26.04's linux-gcp) | carries e637c244b954 and 3c398063ef01 in the shared base | not checked | not checked | changelog of the shared base |
| Stable 6.18.55 to 6.18.68 | on by default (e637c244b954 and 3c398063ef01 backported in 6.18.55) | no | expected, not tested | source only |
| Stable 6.18.69 | on | yes (bda3c8381653 form) | not expected | source only |
| Mainline v7.0, linux-7.0.y up to 7.0.14 (end of life) | none; LRO advertised, off by default | no | not by default; LRO switched on by hand not examined | source |
| Mainline v7.1 to v7.4-rc7, stable 7.1.y, 7.2.y, 7.3.y | on | yes (ea4c1176871f) | not expected; measured on Ubuntu 7.3.0-1005-gcp | source; measured |
| Stable 6.12.y (6.12.123) | none; LRO | no | not by default | source |

Before bda3c8381653 (v7.1 to v7.3, 7.1.y, 7.2.y, 7.3.y before 7.3.10) a packet
that `rx_copybreak` copied whole into the linear part still gets `gso_segs` 0
(source; the bda3c8381653 message says so). Whether that case can trigger the
trim was not examined.

Ubuntu's linux-gcp-7.0 does not follow linux-7.0.y: its changelog lists
upstream stable patches up to "v6.18.63, v7.3.4", so the fix is expected to
arrive with the patchsets for v6.18.69 or v7.3.10. Patchset bugs for v6.18.67
and v6.18.68 exist; none for v6.18.69 or v7.3.10 was found.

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
(Ctrl-C after the load to print). This trace, not the retransmission count, is
the decisive check (see "Later sessions"). `repro/README.md` has the details.

## Analysing your own captures

The tools need Python 3 (standard library only), IPv4, and pcap files (tcpdump's default
format, not pcapng). `bad.py` and `excerpt.py` assume a 1,408-byte MSS (MTU 1460 with TCP
timestamps). Headers suffice, so capture with a small snap length. During a run:

    # sender (all outgoing packets; TSO/GSO off so that the capture shows wire segments)
    sudo tcpdump -i "$IF" -Q out -s 100 -B 1048576 -w snd.pcap
    # receiver
    sudo tcpdump -i "$IF" -Q in -s 100 -B 1048576 -w rcv.pcap tcp port 7000

Start both captures before the load and stop them (Ctrl-C) after it. A 2-second run at
about 4 GB writes about 300 MB on the sender and 20 to 100 MB on the receiver; tcpdump's
"dropped by kernel" must be 0. Copy `snd.pcap` to the receiver (or both to one machine),
then, from the repository root, with both pcaps there (the reproduction leaves you in
`repro/`):

    python3 -I tools/hole.py snd.pcap rcv.pcap 7000 [examples]
    python3 -I tools/bad.py snd.pcap rcv.pcap 7000
    python3 -I tools/excerpt.py snd.pcap rcv.pcap 7000 out [n]

`hole.py` needed 3 GB of memory and 27 s for a 2-second run. How to read its output
(`== totals`, run m1):

    holes 99
    LOSS_holes 98                              <- gaps filled by a retransmission
    REORDER_holes 1                            <- gaps filled by the late original
    rcv_len_mismatch(skb!=ip_tot_len) 114      <- packets longer than their IPv4 length
    rcv_trimmed_followed_by_hole 98            <- loss holes directly after such a packet
    before_is_trimmed_aggregate_covering_hole 98   <- the excess covers the hole exactly

On an unaffected receiver `rcv_len_mismatch` and `LOSS_holes` are 0; up to 4 reordering
holes per run occur with and without hardware GRO. The trigger table that follows counts,
for consecutive sender segments, which header fields changed and the sender-side gap, and
whether a hole starts right after. Then come `[examples]` holes in full (default 3), in
the format of `evidence/holes-in-full.txt`.

`bad.py` ends with `feature value: good bad bad-rate` lines; `prev_psh P` against
`prev_psh -` is the PSH effect (m1: 0 of 66,608 against 114 of 593).

`excerpt.py` writes `out-<k>-snd.pcap` and `out-<k>-rcv.pcap` for the first n holes that
follow a trimmed packet: both directions of that connection within 20 segments of the hole.

## Expected and observed

Expected: no packet trimmed on the receiver, as with `rx-gro-hw off`, and so
no retransmissions caused by a trim. (With `rx-gro-hw off` retransmissions are
usually a handful, all spurious, but not always; see "Later sessions".)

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
f1, f2, f3, fg1, ft1, ot1 (the order of the successful runs: first attempts at
f1, f2 and f3 moved no data and were rerun). The f runs show 2 to 4 holes each
in the receiver's capture and none is loss: 8 are reordering, filled by the
late original, and one in f1 does not start on a sender segment boundary and
is not classified (fg1: 1 reordering, 2 not classified).

In every run except m2 sent bytes equal received bytes; in every run no byte
is wrong. For m2 the sender's log is empty, so sent bytes cannot be compared
(the receiver read about 0.7 s of data, 13,837 requests). The receiver's rx
drop counters stay 0: `ethtool -S` (device and per queue),
`/proc/net/softnet_stat`, and the recorded nstat counters, except the TCP
backlog drops noted for s1, s2, f1 to f3 and o2; the bpftrace probes can add
such drops too. In these two sessions the receiver's nstat output was
filtered, so `IpInDiscards`, `IpExtInTruncatedPkts` and `IpInHdrErrors` were
not recorded; the clean-room runs below record the full nstat, and none of
these is non-zero there. By source the trim increments no counter in any case
(see "Mechanism").

The retransmissions of s1 and s2 (440 and 77 non-spurious) are a different
matter: with software GRO off no packet is trimmed, and TCP counts drops
itself (`TCPBacklogDrop` 126 and 13). The cause of those backlog drops, for
example CPU load, was not measured.

The non-spurious retransmissions of f1 to f3 (414, 92 and 138) are likewise
counted on the receiver: `TCPBacklogDrop` 9, 2 and 3 (`PruneCalled` 102, 30
and 6), with the receive capture running. With the fix the device aggregates
reach software GRO with `gso_segs` around 45; at 45 × 1408 = 63,360 bytes they
cannot grow further under the 64 KB GRO limit, so one backlog drop of such an
skb costs about 45 segments, which agrees with those counts (46 per drop in
each run); this attribution is arithmetic, not traced per segment. Without the
capture (ft1) the fixed receiver retransmits 4 segments, all spurious. The
affected receiver also counted `TCPBacklogDrop` 21 in o2, on top of its 49
holes.

Clean-room check: two new c3-standard-8 VMs, same image and kernel, following
`repro/README.md` only. With `rx-gro-hw` on, runs d1 to d3: `TcpRetransSegs`
305, 279 and 825, of them spurious 2, 3 and 213 (non-spurious 303, 276, 612);
with `rx-gro-hw` off (g1): 6, of them 5 spurious. With bpftrace (b1):
`@hwgro_segs` only key 0 (60,138 packets), 36 trims of 1 KB to 64 KB. In all
runs no byte was wrong, byte counts were equal, and the full receiver nstat
showed no drop counter, except `TCPBacklogDrop` 65 and `PruneCalled` 1 with
bpftrace attached.

### Later sessions (validation and diagnosis)

Two more sessions on new c3-standard-8 VMs, same image and kernel: a validation
run of the published steps and a diagnosis run. 2-second runs, sender TSO/GSO
off, `bad 0` and equal byte counts in every run.

- Defaults, validation run: plain runs as printed, non-spurious 73, 84 and 221
  (`TcpRetransSegs`/DSACK 175/102, 103/19, 223/2). Runs with `trim.bt`, the
  tcpdump filter, the `___pskb_trim` probe or full captures: 396, 789, 616 and
  3,321 non-spurious, each showing trims (`trim.bt`: `@hwgro_segs` only key 0,
  92 cuts; filter: 20 packets within about 1 s; probe: 163 trims; `hole.py`:
  353 packets longer than their IPv4 length, 268 loss holes each directly
  after such a packet). Diagnosis run, plain: 874 and 685.
- `rx-gro-hw off`, 54 runs, switched off by the udev rule (16 runs), the
  systemd unit (15) or `ethtool -K` by hand (23). In the 7 runs checked by
  trace, filter or capture analysis, including two with retransmissions,
  nothing was trimmed: `trim.bt` printed empty maps, the filter printed
  nothing, the probe counted 0, `rcv_len_mismatch` was 0. 42 runs had 0 to 2
  non-spurious retransmissions; 12 had 58 to 2,119:

| Switched off by | Validation | Diagnosis | Non-spurious in those runs |
|---|---|---|---|
| udev rule | 3 of 5 | 4 of 11 | 2,119, 92, 109; 412, 169, 58, 555 |
| systemd unit | 0 of 3 | 2 of 12 | 184, 92 |
| `ethtool -K` by hand | 0 of 4 | 3 of 19 | 445, 368, 139 |

- In those 12 runs no drop counter was set on either VM: sender qdisc and gve
  tx counters; receiver gve rx counters (in two of the runs also the
  device-reported `rx_no_buffers_posted` and `rx_drops_*`); softnet; every
  nstat counter. One run (58 non-spurious) was captured on both sides: about
  1.55 MB of original segments are in the sender's capture and never appear in
  the receiver's capture; the receiver first got those bytes from the
  retransmissions. They were lost between the two capture points: in the
  sender's virtual NIC, the network, or the receiver's device before the
  stack. Which of these cannot be told from inside the VMs.
- The receiver state (features, rings, channels, coalescing, RSS, IRQ
  affinity, RPS/XPS, sysctls, qdisc layout) was identical field by field for
  the three methods, and such runs occurred from 13 s to 119 s after boot.
  Whether this loss also occurs with `rx-gro-hw` on is not known; there it
  would be hidden under the trim.
- Consequence: the retransmission count of a single run does not separate an
  affected receiver from an unaffected one. The direct evidence is `trim.bt`
  (`@hwgro_segs` only key 0, `___pskb_trim` called from `ip_rcv_core`) or a
  receiver capture with packets longer than their IPv4 length.

## Evidence

**The segments left the sender.** With TSO and GSO off the sender's capture
holds every wire segment. Its packet count matches the card's `tx_packets`
delta within the 4 to 9 packets of the ssh session; tx drops, tx timeouts and
capture drops are 0.

**The receiver had the bytes and cut them off.** In the receiver's capture
every loss hole directly follows a packet whose real length exceeds the length
its IPv4 header states (for example 25396 bytes against 1460), and the excess
covers the hole exactly. Paired sender and receiver excerpts of five such holes
from a later run (2026-12-22, all 115 of its loss holes of this form) are in
`evidence/pcap/`. All 98 loss holes of run m1 have this form (its 99th
hole is reordering; such reordering holes, up to 4 per run, occur with
`rx-gro-hw` on and off and follow no such packet). bpftrace on the receiver
(`evidence/trace-7.0-first-session.txt`, run b1):

- `gso_segs` of hardware-coalesced packets entering `inet_gro_receive`: 0 for
  all 153,860;
- `___pskb_trim` called 4160 times from `ip_rcv_core`, equal to the 4160
  trimmed packets in that run's capture, cutting 1 KB to 64 KB each.

**The shipped 7.0 source lacks the fix.** The linux-gcp-7.0
7.0.0-1021.23~24.04.1 diff.gz, applied to mainline v7.0 (the orig tarball was
not downloaded), changes gve to advertise `NETIF_F_GRO_HW` and enable it by
default, and leaves `gve_rx_complete_rsc()` in
drivers/net/ethernet/google/gve/gve_rx_dqo.c as in v7.0: it sets `gso_type`
and `gso_size` only. The package changelog lists "gve: Advertise
NETIF_F_GRO_HW instead of NETIF_F_LRO" and "gve: Enable hw-gro by default if
device supported" under "Resolute update: upstream stable patchset
2026-10-07 (LP: #2169900)", and neither "gve: fix SW coalescing when hw-GRO
is used" nor "gve: fix checksum state and gso_segs of HW-GRO packets".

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
  hole is loss; o1 and o2 show 157 and 59 such packets and 131 and 49 loss
  holes, each directly after one of them, as in the first session.

**Three holes in full** (`evidence/holes-in-full.txt`). Each
has the same shape: a PSH segment ends a run; two segments follow (12, 34 and
38 µs apart on the sender in the three cases), the second with a new ACK
number, and the device delivers each alone; the rest of the run arrives as one
hardware aggregate, which software GRO merges into the second segment and
`ip_rcv_core` then cuts off. Every missing sequence number was sent once as
original (contiguous IP IDs) and again later as a retransmission with new IP
IDs. In hole 3 the retransmission that fills the hole was itself trimmed, so
part of it was sent three times.

| Hole | Segments | Packet before the hole, on the receiver |
|---|---|---|
| seq 746851305 to 746875241 | 17 (IP ID 24592 to 24608) | seq 746849897, IP ID 24591: skb length 25396, IPv4 length 1460 |
| seq 747375337 to 747399273 | 17 | seq 747373929: skb length 25396, IPv4 length 1460 |
| seq 747437289 to 747449961 | 9 | skb length 14132, IPv4 length 1460 |

**What triggers it.** Counted over every receiver packet of more than one
segment:

| Condition | Share trimmed |
|---|---|
| Preceding segment carried PSH (m1, m2, b1, c4m) | 1 of 240,296 |
| Preceding segment without PSH, c3 | 19% (m1), 13% (m2) |
| Preceding segment without PSH, c4 | 1.0% |
| Gap to the preceding segment under 2 µs (m1) | 2.7% |
| 2 to 20 µs (m1) | 1.1% |
| 20 to 200 µs (m1) | 0.12% |
| 200 µs or more (m1) | 0% |

A changed ACK number, window or timestamp value inside a run raises the rate
but is not needed: in run n1 no ACK number or window changes inside a run
(timestamp values still change, in about 8,000 segment pairs), all 17 of its
losses follow a segment with no field changed, and it still loses 693
segments.

The PSH row agrees with the mechanism (inferred): `tcp_gro_receive()`
completes a segment that carries PSH at once instead of holding it, so no
held single segment is there for the next aggregate to merge into.

## Mechanism

From source, mainline v7.0 files; the functions in net/ named here are the
same in v7.0 and v7.3 on this path (`tcp_gro_receive()` and `skb_gro_receive()`
differ only in fraglist, zero-copy and shared-fragment handling).

1. `gve_rx_complete_rsc()` (drivers/net/ethernet/google/gve/gve_rx_dqo.c)
   sets `gso_type` and `gso_size = rsc_seg_len` of a hardware-coalesced skb
   and leaves `gso_segs` at 0. The device writes the aggregate's full length
   into its IPv4 header (`inet_gro_receive()` in net/ipv4/af_inet.c flushes
   any packet whose total length differs from its GRO length; in s1 and s2,
   with software GRO off, no hardware aggregate has a wrong length).
2. `dev_gro_receive()` (net/core/gro.c) takes the segment count of a GSO
   packet from it: `NAPI_GRO_CB(skb)->count = skb_shinfo(skb)->gso_segs`, so 0.
3. Arrival order: GRO holds a single segment of the flow (count 1,
   `gso_size` = its payload); the next packet is a hardware aggregate that
   continues it. `tcp_gro_receive()` (net/ipv4/tcp_offload.c) finds flags,
   ACK number, options, IP ID, `gso_size` and sequence compatible and calls
   `skb_gro_receive()` (net/core/gro.c), which adds the aggregate's count, 0,
   to the held packet's: the held packet now carries the aggregate's bytes and
   still counts 1.
4. Only after the merge `tcp_gro_receive()` evaluates
   `flush = len != NAPI_GRO_CB(skb)->count * skb_shinfo(skb)->gso_size`;
   with count 0 this is true, so the held packet is completed at once.
5. `gro_complete()` (net/core/gro.c): `if (NAPI_GRO_CB(skb)->count == 1)` it
   clears `gso_size` and skips the protocol handlers, so
   `inet_gro_complete()` (net/ipv4/af_inet.c), which would set the IPv4 total
   length to the skb length, does not run. The header keeps the single
   segment's total length (1460).
6. `ip_rcv_core()` (net/ipv4/ip_input.c) counts only a packet shorter than
   its total length (`IPSTATS_MIB_INTRUNCATEDPKTS`); a longer one is trimmed
   with `pskb_trim_rcsum()`. No MIB counter and no drop reason; for page
   fragments `___pskb_trim()` (net/core/skbuff.c) only releases the pages, so
   no `kfree_skb` event either; if the skb has a `frag_list`, `___pskb_trim()`
   frees the tail skbs through `kfree_skb_list()`, which does emit `kfree_skb`
   events (reason unspecified).

Other orders do not trim: an aggregate with `gso_segs` 0 that finds no packet
to merge into is completed at once (step 4) and is never held; a held packet
that already counts 2 or more keeps a count of 2 or more and goes through
`inet_gro_complete()`. ea4c1176871f sets `gso_segs` to the number of segments,
so the merged packet counts 1 + N and its total length is rewritten. The
commit's message ("prevents further coalescing ... marks the SKB for flush")
describes the case without a held packet; the merge in step 3 happens before
the flush decision in step 4, whose only effect then is to complete the held
packet at once. Both statements hold.

The measurements agree: the trimmed packet carries a single segment's IPv4
length, the excess equals the hole, and the trace shows `gso_segs` 0 and
`___pskb_trim` called from `ip_rcv_core` as often as the capture shows
over-long packets. The trace does not show the merge itself.

## Relation to issue #103

Issue #103 of GoogleCloudPlatform/compute-virtual-ethernet-linux (opened and
closed 2026-11-14) reports that with `rx-gro-hw` on, Ubuntu 24.04 with
7.0.0-1017-gcp silently drops forwarded TCP segments, and that
`ethtool -K ens3 rx-gro-hw off` fixes it. The maintainers attribute it to the
checksum state of hardware-GRO packets: when such packets are resegmented for
forwarding, the segments leave with bad TCP checksums and are dropped
downstream. They point to bda3c8381653 and said they are working on clean
backports.

This report concerns locally delivered traffic: any TCP receiver on a gVNIC
(DQO) with these kernels can be hit, not only routers and NAT gateways. Nothing is resegmented:
the receiving host itself cuts the payload off in `ip_rcv_core()`, through the
missing `gso_segs`, before TCP sees it. Same driver code, same kernels, same
workaround; a different failure path. The commit that closes it is
ea4c1176871f, which is not marked as a fix. No public statement of this path
was found (GitHub issues of that repository, the netdev threads of both
series, Launchpad; the lore full-text search could not be run).

`ip_rcv_core()` runs before the routing decision, so by source the trim can
also hit a forwarding VM; whether part of #103 is this path is not known.

## Ruled out

- The network and the sender, for the trimmed segments: capture and tx
  counters agree, and the receiver's capture holds the bytes that are then
  trimmed.
- The device or the receive ring losing data: the skb holds the bytes; all rx
  counters are 0.
- The device writing a wrong length: packets delivered alone, and hardware
  aggregates with software GRO off (s1, s2), are always consistent.
- Software GRO alone: with `rx-gro-hw off` no packet is trimmed and no
  received packet is longer than its IPv4 length, on c3 or c4.
- One machine type: c3 and c4 both show it.
- An unusual sender: the kernel's default sender with TSO on shows it too.
- Mainline v7.0 as such: it has no hardware GRO by default (source).
- The forwarding problem of issue #103: no forwarding takes place in these
  tests (see "Relation to issue #103").

## Workaround

On the receiver: `ethtool -K <if> rx-gro-hw off`.

On a running interface the driver re-creates its queues to apply this
(`gve_set_features()` calls `gve_adjust_config()`, v7.1 source), so expect a
short interruption of traffic: in a test with pings every 10 ms, replies
stopped for 88 ms when switching off and 77 ms when switching on.

What the workaround does and does not do: with `rx-gro-hw off` the trimming
stops completely; in every run checked by trace, tcpdump filter or capture
analysis, including runs with retransmissions, `trim.bt` counted no
hardware-merged packet and no trim, and the receiver's capture held no packet
longer than its IPv4 length. It does not make every run free of
retransmissions: in 12 of 54 later two-second runs with hardware GRO off, 58 to
2,119 segments were retransmitted that the receiver had not received, with no
drop counter set on either VM, and with every way of switching off. The one
such run on capture places the loss between the sender's capture point and the
receiver's ("Later sessions"). Its cause is not known, and it is not part of
this report.

`ethtool -K` does not survive a reboot, and netplan has no setting for
`rx-gro-hw`. Either of these, as root. Both were tested on c3-standard-8 with
7.0.0-1021-gcp and give the same state: after a reboot `ethtool -k` shows
`rx-gro-hw: off`, and the receiver's offload, ring, queue, RSS and interrupt
settings were identical field by field to those after `ethtool -K` by hand.

Option A, a udev rule, applied when the interface appears and before it is up
(so no queue re-creation). The file name sorts after `80-net-setup-link.rules`,
so `$name` is the final interface name:

    # /etc/udev/rules.d/81-gve-rx-gro-hw-off.rules
    # Hardware GRO off on gve until the kernel carries ea4c1176871f (LP: #2193565)
    ACTION=="add", SUBSYSTEM=="net", DRIVERS=="gve", RUN+="/usr/sbin/ethtool -K $name rx-gro-hw off"

Option B, a boot unit that runs once the network is up (this re-creates the
queues once during boot):

    # /usr/local/sbin/gve-rx-gro-hw-off   (chmod 755)
    #!/bin/sh
    for dev in /sys/class/net/*; do
        drv=$(basename "$(readlink -f "$dev/device/driver" 2>/dev/null)")
        [ "$drv" = gve ] && /usr/sbin/ethtool -K "$(basename "$dev")" rx-gro-hw off
    done
    exit 0

    # /etc/systemd/system/gve-rx-gro-hw-off.service
    [Unit]
    Description=Hardware GRO off on gve interfaces (LP: #2193565)
    Wants=network-online.target
    After=network-online.target

    [Service]
    Type=oneshot
    ExecStart=/usr/local/sbin/gve-rx-gro-hw-off
    RemainAfterExit=yes

    [Install]
    WantedBy=multi-user.target

    sudo systemctl daemon-reload && sudo systemctl enable gve-rx-gro-hw-off.service

Verify after a reboot: `ethtool -k "$IF" | grep rx-gro-hw` must show
`rx-gro-hw: off`.

To check whether an installed or offered kernel carries the fix (the full
changelog belongs to the `linux-modules-*` package, built from the
`linux-gcp-7.0` source; tested on 7.0.0-1021-gcp: the package exists, the
command needs no input and prints nothing there):

    apt-get changelog "linux-modules-$(uname -r)" | grep -E 'gve: fix (SW coalescing when hw-GRO is used|checksum state and gso_segs of HW-GRO packets)'
    apt list --upgradable 2>/dev/null | grep -E '^linux-modules-.*-gcp'    # then the same check with that version

A line of output means ea4c1176871f is in.

A sender can avoid most of it by setting PSH on the last segment of every
burst: in these runs 1 of 240,296 multi-segment packets that followed a PSH
segment was trimmed.

## Request

To the Ubuntu kernel team, for linux-gcp-7.0 (and any other Ubuntu kernel that
carries e637c244b954 and 3c398063ef01):

- Pick ea4c1176871f ("gve: fix SW coalescing when hw-GRO is used"),
  0c7025fd24db ("gve: pull network headers into skb linear part") and
  bda3c8381653 ("gve: fix checksum state and gso_segs of HW-GRO packets"), as
  stable 6.18.69 did, if possible ahead of the routine stable patchset.
  bda3c8381653 is written on top of the other two and does not replace
  ea4c1176871f.
- Record ea4c1176871f as a fix for loss of received data, not only for less
  coalescing, so that it is not dropped from backports for want of a `Fixes:`
  tag.

No request goes to the kernel.org stable trees: linux-7.0.y ended at 7.0.14
and never had hardware GRO; 6.18.69 and 7.3.10 already carry the fixes;
6.12.y has no hardware GRO.

## Not proven

- That the fix removes the loss on 7.0 itself: ea4c1176871f was tested only as
  part of 7.3.0-1005-gcp (Ubuntu 26.10), where the loss is gone; a 7.0 kernel
  with the backport, and bda3c8381653, were not tested.
- That the commit alone removes the loss: by source it closes the path above,
  but 7.3 differs from 7.0 in more than gve. The trace shows the driver change
  at work (`gso_segs` set, no trim).
- The shipped 7.0.0-1021 source was reconstructed from the package diff.gz on
  top of mainline v7.0; the orig tarball was not read.
- 7.0.0-1017, -1018 and -1019 (the changelog has no -1020) and stable 6.18.55 to 6.18.68: affected by source
  and changelog, not tested.
- The `rx_copybreak` case before bda3c8381653 and mainline v7.0 with LRO
  switched on: not examined.
- IPv6, the out-of-tree driver, other distributions' GCE images: not tested.
- Why the device delivers one segment alone just before an aggregate: device
  behaviour, legitimate in itself.
- The cause and location of the second, uncounted loss seen with
  `rx-gro-hw off` ("Later sessions"): unknown. The captures place it between
  the sender's capture point and the receiver's; nothing more is known. It is
  not part of this report's claim, and whether it also occurs with
  `rx-gro-hw` on was not measured.
