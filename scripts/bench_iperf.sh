#!/bin/bash
# iperf3 through the USG with its CPU load sampled over SSH (read-only on the USG).
# Usage: USG_IF=<laptop iface> scripts/bench_iperf.sh <iperf3-server-on-WAN-side> <output-dir>
#        [env USG_SRC=<bind address> USG_HOST=<USG LAN address>]
# Needs SSH key login to ubnt@USG; host keys kept in work/bench/known_hosts_edgeos.
T=$1; D=$2; mkdir -p "$D"
SRC=${USG_SRC:-192.168.1.253}   # laptop address on the USG's LAN; <addr>%<iface> binds to an interface (e.g. a VLAN)
HOST=${USG_HOST:-192.168.1.1}   # the USG's LAN address
IF=${USG_IF:?set USG_IF to the laptop interface cabled to the USG}
usg() { timeout 20 ssh -o ProxyCommand="python3 -I scripts/bindnc.py $IF %h %p" -o BatchMode=yes -o LogLevel=ERROR \
  -o UserKnownHostsFile=work/bench/known_hosts_edgeos ubnt@$HOST "$@"; }
usg true 2>/dev/null || { echo "cannot log in to the USG"; exit 1; }
report() { python3 -I - "$1" "$2" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
if "error" in d:
    print("ERROR", d["error"]); sys.exit()
e = d["end"]
s = [l.split() for l in open(sys.argv[2]) if l.startswith("cpu")]
half = len(s) // 2
out = []
for a, b in zip(s[:half], s[half:]):
    v = [int(y) - int(x) for x, y in zip(a[1:9], b[1:9])]
    t = sum(v) or 1
    out.append("%s busy %.0f%% (softirq %.0f%%)" % (a[0], 100 * (t - v[3] - v[4]) / t, 100 * v[6] / t))
print("%.0f Mb/s, retransmits %s | USG %s" % (e["sum_received"]["bits_per_second"] / 1e6,
      e["sum_sent"].get("retransmits"), "; ".join(out)))
PY
}
usg 'grep ^cpu /proc/stat; sleep 4; grep ^cpu /proc/stat' 2>/dev/null > "$D/idle.cpu"
echo '{"end":{"sum_received":{"bits_per_second":0},"sum_sent":{}}}' > "$D/idle.json"
echo -n "idle:  "; report "$D/idle.json" "$D/idle.cpu"
for x in "up1" "up8 -P 8" "down1 -R" "down8 -R -P 8"; do
  set -- $x; n=$1; shift
  # sample 5 s in the middle of a 9 s run
  (sleep 2; usg 'grep ^cpu /proc/stat; sleep 5; grep ^cpu /proc/stat' 2>/dev/null > "$D/$n.cpu") &
  timeout 15 iperf3 -c "$T" -B "$SRC" -J -t 9 "$@" > "$D/$n.json"; wait
  echo -n "$n: "; report "$D/$n.json" "$D/$n.cpu"
done
