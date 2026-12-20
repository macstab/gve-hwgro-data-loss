# Reproducer: TCP data discarded on a gVNIC (gve, DQO) receiver with rx-gro-hw on

Two plain-socket C programs. No dependencies. Linux kernel TCP on both ends.

- `rsc_send.c` is the sender. It accepts connections and writes a byte stream to each one for N seconds,
  always with `MSG_MORE`, so PSH is rare. It also reads and discards what the peer sends.
- `rsc_recv.c` is the receiver. It opens C connections and reads each stream to EOF, checking every
  byte. Meanwhile it sends a 32-byte request every I microseconds (`TCP_NODELAY`), so the sender's
  ACK number changes in the middle of its runs.
- `trim.bt` (optional, bpftrace) shows on the receiver what the kernel trims away.

## Build

    sudo apt-get install -y gcc    # not on the Ubuntu cloud image; bpftrace is there
    gcc -O2 -Wall -o rsc_send rsc_send.c
    gcc -O2 -Wall -o rsc_recv rsc_recv.c

## Run

Use two VMs with gVNIC on the DQO queue format (for example c3-standard-8 or c4-standard-8, image
ubuntu-2404-noble-amd64-v20261217, kernel 7.0.0-1021-gcp). Leave the receiver at its defaults
(`rx-gro-hw: on`, `generic-receive-offload: on`).

For example:

    gcloud compute instances create snd rcv --zone europe-west4-a \
        --machine-type c3-standard-8 --image-project ubuntu-os-cloud \
        --image ubuntu-2404-noble-amd64-v20261217 \
        --network-interface=nic-type=GVNIC

The receiver must reach TCP port 7000 on the sender's internal address (the
default VPC's `default-allow-internal` rule allows it).

    # sender: start it first and wait for "listening on 7000"; it serves until Ctrl-C
    # (TSO/GSO off is optional: then a capture on the sender shows every wire segment)
    sudo ethtool -K ens3 tso off gso off
    nstat -n; ./rsc_send 7000 2

    # receiver, with the sender's internal address
    nstat -n; ./rsc_recv <sender-ip> 7000 4 50

    # sender, after the receiver has exited: Ctrl-C rsc_send, then
    nstat | grep -E 'TcpRetransSegs|TCPDSACKRecvSegs'

Each connection prints `sent <bytes> recv <bytes>` on the sender and `recv <bytes> req <n> bad <bytes>` on the
receiver, in any order. The data always arrives complete (`bad 0`, same byte counts), because TCP retransmits what
was lost.

On the affected setup, the sender shows hundreds of `TcpRetransSegs` per 2-second run that are not
spurious: `TcpRetransSegs` less `TCPDSACKRecvSegs` (the latter is usually a
handful, and was 213 in one run). The receiver's rx drop counters stay 0: `ethtool -S`,
`/proc/net/softnet_stat`, and the nstat drop and truncation counters; the kernel trims the data
without counting it.

To see where the data goes, run `sudo bpftrace trim.bt` on the receiver in a second shell: start it
before the load and press Ctrl-C after it to print the maps. The probes load the receiver; with them
running `TCPBacklogDrop` can be non-zero. When the bug occurs:

- `@hwgro_segs` shows only key 0: the driver leaves `gso_segs` unset on hardware-coalesced packets.
- `@trim_bytes` shows ip_rcv_core cutting kilobytes off skbs.

Control: `sudo ethtool -K ens3 rx-gro-hw off` on the receiver brings the non-spurious retransmissions
to 0 or a few. With `sudo ethtool -K ens3 gro off` and `rx-gro-hw` left on, no packet is trimmed, but
the receiver counts TCP backlog drops of its own and the sender still retransmits (440 and 77
non-spurious in two runs); that setting is no clean control.

Affected kernels: Ubuntu linux-gcp-7.0 (7.0.0-1021-gcp measured; 7.0.0-1017, -1018 and -1019 by changelog).
Mainline v7.0 has no hardware GRO by default and does not show this. See the top-level README.
