# Reproducer: TCP data discarded on a gVNIC (gve, DQO) receiver with rx-gro-hw on

Two plain-socket C programs. No dependencies. Linux kernel TCP on both ends.

- `rsc_send.c` is the sender. It accepts connections and writes a byte stream to each one for N seconds,
  always with `MSG_MORE`, so PSH is rare. It also reads and discards what the peer sends.
- `rsc_recv.c` is the receiver. It opens C connections and reads each stream to EOF, checking every
  byte. Meanwhile it sends a 32-byte request every I microseconds (`TCP_NODELAY`), so the sender's
  ACK number changes in the middle of its runs.
- `trim.bt` (optional, bpftrace) shows on the receiver what the kernel trims away.

## Time and cost

Two c3-standard-8 VMs for about 15 minutes by hand (the scripted clean-room check had them
for 4 minutes). The load itself runs 2 seconds per run.

## 1. Create two VMs

Any zone with c3 (or c4) machines. The image is pinned so that the kernel is
7.0.0-1021-gcp; if it has been retired, use `--image-family ubuntu-2404-lts-amd64` and check
`uname -r` (a newer kernel may already carry the fix).

    gcloud compute instances create snd rcv --zone europe-west4-a \
        --machine-type c3-standard-8 --image-project ubuntu-os-cloud \
        --image ubuntu-2404-noble-amd64-v20261217 \
        --network-interface=nic-type=GVNIC

The receiver must reach TCP port 7000 on the sender's internal address. The `default`
network's `default-allow-internal` rule allows it. Without a `default` network, add
`network=<net>,subnet=<subnet>` to `--network-interface` and `--tags rsc` to the command,
then:

    gcloud compute firewall-rules create rsc-7000 --network <net> \
        --allow tcp:7000 --source-tags rsc --target-tags rsc

Log in with `gcloud compute ssh snd --zone europe-west4-a` (and `rcv`).

## 2. Build, on both VMs

    sudo apt-get update -qq && sudo apt-get install -y gcc git   # gcc is not on the image; git and bpftrace are
    git clone https://github.com/macstab/gve-hwgro-data-loss && cd gve-hwgro-data-loss/repro
    gcc -O2 -Wall -o rsc_send rsc_send.c
    gcc -O2 -Wall -o rsc_recv rsc_recv.c
    IF=$(ip route show default | awk '{print $5; exit}')         # ens3 on c3
    uname -r                                                     # 7.0.0-1021-gcp
    ethtool -k "$IF" | grep -E 'rx-gro-hw|generic-receive'       # both: on

## 3. Run

Sender (note its address with `hostname -I`; start it first):

    sudo ethtool -K "$IF" tso off gso off    # as in the published runs; lets a sender capture show every wire segment
    nstat -n; ./rsc_send 7000 2              # prints "listening on 7000"; serves until Ctrl-C

Receiver:

    nstat -n; ./rsc_recv <sender-internal-ip> 7000 4 50
    nstat | grep -E 'InDiscards|InTruncated|InHdrErrors|BacklogDrop'   # usually no output (one of 22 validation runs showed TCPBacklogDrop 17)

Sender, after the receiver has exited: Ctrl-C `rsc_send`, then

    nstat | grep -E 'TcpRetransSegs|TCPDSACKRecvSegs'

For the next run, start `rsc_send` again and repeat. Arguments: `rsc_send <port> <seconds>
[chunk_bytes]`, `rsc_recv <sender_ip> <port> <connections> <request_interval_us>`.

## 4. What the output means

Sample from the clean-room run d1 (affected kernel, defaults):

    receiver:  recv 1113324801 req 39947 bad 0      (one line per connection)
    sender:    sent 1113324801 recv 1278304         (one line per connection, any order)
               TcpRetransSegs                  305
               TcpExtTCPDSACKRecvSegs          2

- `bad 0` on every receiver line and each `recv` byte count equal to a `sent` count: the
  data arrived complete. It always does; TCP retransmits what was lost.
- Non-spurious retransmissions = `TcpRetransSegs` less `TCPDSACKRecvSegs` (an approximation:
  D-SACK reports duplicates the receiver got, i.e. retransmissions that were not needed).
  Affected: `TcpRetransSegs` from about a hundred to over a thousand, `TCPDSACKRecvSegs`
  from a few to a few hundred, leaving tens to hundreds of non-spurious retransmissions per
  2-second run (clean room: 305/2, 279/3, 825/213; validation run: 175/102, 103/19, 223/2).
  With `rx-gro-hw off`: usually 0 to 2 (clean room: 6 retransmitted, 5 of them spurious),
  but in 12 of 54 later runs 58 to 2,119, from a loss that is not the trim (section 6).
- The count varies between runs; do two or three. It is a secondary sign only: whether
  the kernel trims is decided by section 5.
- The receiver's drop counters stay 0: `ethtool -S`, `/proc/net/softnet_stat`, and the
  nstat IP drop and truncation counters. The kernel trims the data without counting it.

## 5. See the trim (the decisive check)

On the receiver, in a second shell, before the load:

    cd gve-hwgro-data-loss/repro && sudo bpftrace trim.bt   # wait for "Attaching 2 probes..."

Run the load, then Ctrl-C bpftrace; it prints its maps only then. Sample (clean-room b1):

    @hwgro_segs[0]: 60138                 <- every hardware-merged packet has gso_segs 0
    @trim_bytes:
    [1K, 2K)              23 |@@@@...|
    ...
    [32K, 64K)             2 |@@@@   |    <- 36 trims of 1 KB to 64 KB
    @trim_stack[
        ___pskb_trim+1
        ip_rcv_core+829                   <- the caller: IP input trims to the IPv4 total length
        ...

On a kernel with the fix, `@hwgro_segs` shows keys from 1 to about 46 and `@trim_stack`
does not appear. The probes load the receiver (`TCPBacklogDrop` 65 in the clean-room run
with them attached, 0 in the validation run), so do not compare retransmission counts of
traced runs with others.

## 6. Control

    sudo ethtool -K "$IF" rx-gro-hw off      # on the receiver; run again, with trim.bt
    sudo ethtool -K "$IF" rx-gro-hw on       # afterwards

The control is the trace: with `rx-gro-hw off`, `trim.bt` prints no `@hwgro_segs` entry
and no `@trim_bytes` or `@trim_stack` on Ctrl-C (no hardware-merged packets, no trims), and
a receiver capture holds no packet longer than its IPv4 length. Retransmissions usually fall
to a handful, all spurious (0 to 2 non-spurious in 42 of 54 later runs). In about one run in
five (12 of 54) they stayed in the tens to thousands (58 to 2,119 non-spurious), with no
drop counter set on either VM and, where checked, nothing trimmed: a loss outside the receiver's stack whose
cause is not known (see "Later sessions" in the top-level README). So a single run's
retransmission count does not separate affected from unaffected; the trace does.

With `sudo ethtool -K "$IF" gro off` and `rx-gro-hw` left on, no packet is trimmed, but the
receiver counts TCP backlog drops of its own and the sender still retransmits (440 and 77
non-spurious in two runs); that setting is no clean control.

## 7. Clean up

    gcloud compute instances delete snd rcv --zone europe-west4-a --quiet
    gcloud compute firewall-rules delete rsc-7000 --quiet    # only if you created it

Affected kernels: Ubuntu linux-gcp-7.0 (7.0.0-1021-gcp measured; 7.0.0-1017, -1018 and -1019 by changelog).
Mainline v7.0 has no hardware GRO by default and does not show this. See the top-level README.
