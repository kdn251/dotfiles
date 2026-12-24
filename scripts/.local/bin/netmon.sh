#!/usr/bin/env bash
# netmon: log network-path state changes to spot ISP/router outages.
# Probes every 5 s; writes a line only when something changes (+ heartbeat every 10 min).
LOG=~/.local/share/netmon/netmon.log
GW=192.168.1.1
WIRED=enp85s0; WIFI=wlan0
declare -A prev
hb=0
probe() {  # name, cmd...
  local name=$1; shift
  if "$@" >/dev/null 2>&1; then echo "$name=UP"; else echo "$name=DOWN"; fi
}
while :; do
  now=$(date '+%F %T')
  results=$(
    probe wired_gw   ping -c1 -W1 -I $WIRED $GW
    probe wifi_gw    ping -c1 -W1 -I $WIFI  $GW
    probe router_web curl -sk -m 2 -o /dev/null https://$GW/
    probe inet_1111  ping -c1 -W2 1.1.1.1
    probe inet_8888  ping -c1 -W2 8.8.8.8
    probe dns        getent hosts verizon.com
  )
  assoc=$(iw dev $WIFI link 2>/dev/null | grep -q '^Connected' && echo assoc=YES || echo assoc=NO)
  for kv in $results $assoc; do
    k=${kv%%=*}; v=${kv##*=}
    if [[ ${prev[$k]:-} != "$v" ]]; then
      echo "$now  $k -> $v" >> "$LOG"
      prev[$k]=$v
    fi
  done
  if (( $(date +%s) - hb >= 600 )); then
    echo "$now  heartbeat: $(echo $results $assoc | tr '\n' ' ')" >> "$LOG"; hb=$(date +%s)
  fi
  sleep 5
done
