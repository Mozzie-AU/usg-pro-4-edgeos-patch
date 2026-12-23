# Read-only checks for EdgeOS on the USG-Pro-4 bench unit. Changes nothing on the device.
# Run from the repo root (see notes/04-bench-boot.md, Phase 4).
s(){ echo; echo "=== $1"; }
s version; cat /etc/version; uname -a; uptime; cat /etc/ubnt-compat
s board; grep -E 'board_type|ubnt_r' /proc/octeon_info
for c in getBoardIdE getPortCountE; do echo "$c: $(/usr/sbin/ubnt-hal-e $c 2>&1)"; done
for c in getBoardId getBoardShortName; do echo "$c: $(/usr/sbin/ubnt-hal $c 2>&1)"; done
/usr/sbin/ubnt-hal compatLevelSupported 20005:7; echo compat7 rc=$?
/usr/sbin/ubnt-hal compatLevelSupported 20003:7; echo compat20003 rc=$?
s modules; lsmod
s links; ip -o link; ip -o -4 addr
s platform; ls /sys/module/ubnt_platform/
for p in 0 1 2 3; do for f in carrier speed duplex sfp_present; do echo "eth$p $f: $(cat /sys/module/ubnt_platform/eth$p/$f 2>&1)"; done; done
echo "temp: $(cat /sys/module/ubnt_platform/global/temp 2>&1)"; echo "fan: $(cat /sys/module/ubnt_platform/global/fan_ctrl 2>&1)"
s interfaces; /opt/vyatta/bin/vyatta-op-cmd-wrapper show interfaces
s offload; /opt/vyatta/bin/vyatta-op-cmd-wrapper show ubnt offload
s failed; systemctl --failed --no-pager 2>&1
s dmesg; sudo -n dmesg | grep -iE 'error|fail|warn|phy|sfp|eth[0-3]|oops|offload' | tail -50
s nor; for m in 0 1 2; do sudo -n sha256sum /dev/mtdblock$m; done
s mounts; grep -E 'mmcblk|overlay|squash' /proc/mounts; ls -la /root.dev 2>&1
s sshkey; id; ls -lad ~ ~/.ssh ~/.ssh/authorized_keys; wc ~/.ssh/authorized_keys; cut -c1-30 ~/.ssh/authorized_keys
sudo -n grep -hE 'sshd' /var/log/auth.log /var/log/messages 2>/dev/null | tail -8
s temps; for d in /sys/module/ubnt_platform/global /sys/module/ubnt_platform/eth2; do ls $d; done
s end
