#!/bin/bash
# Runs on the NAS as the forced command for the Pi watchdog's SSH key
# (authorized_keys: restrict,command="/usr/local/bin/nas-health-report.sh").
# Read-only: prints key=value / ctr| lines, takes no input and changes nothing.
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/syno/bin
DOCKER="sudo /usr/local/bin/docker"

echo "ts=$(date +%s)"
echo "uptime_s=$(cut -d. -f1 /proc/uptime)"
echo "load1=$(cut -d' ' -f1 /proc/loadavg)"
echo "mem_avail_mb=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"
echo "vol1_pct=$(df --output=pcent /volume1 2>/dev/null | tail -1 | tr -dc 0-9)"
echo "docker_root=$($DOCKER info --format '{{.DockerRootDir}}' 2>/dev/null)"
$DOCKER ps -a --format 'ctr|{{.Names}}|{{.State}}|{{.Status}}' 2>/dev/null
# qbittorrent shares gluetun's network namespace; it goes stale if gluetun was recreated.
# No line at all if Docker is too slow to answer: unknown is not a fault.
gid=$(timeout 20 $DOCKER inspect -f '{{.Id}}' gluetun 2>/dev/null)
qnet=$(timeout 20 $DOCKER inspect -f '{{.HostConfig.NetworkMode}}' qbittorrent 2>/dev/null)
if [ -n "$gid" ] && [ -n "$qnet" ]; then
    if [ "$qnet" = "container:$gid" ]; then echo "qbt_netns_ok=1"; else echo "qbt_netns_ok=0"; fi
fi
