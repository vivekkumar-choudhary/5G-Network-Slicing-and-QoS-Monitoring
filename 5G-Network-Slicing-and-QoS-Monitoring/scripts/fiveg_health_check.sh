#!/usr/bin/env bash

set -u

PASS_COUNT=0
FAIL_COUNT=0

pass() {
    printf '[PASS] %s\n' "$1"
    PASS_COUNT=$((PASS_COUNT + 1))
}

fail() {
    printf '[FAIL] %s\n' "$1"
    FAIL_COUNT=$((FAIL_COUNT + 1))
}

printf '5G Lab Health Check - %s\n' "$(date -Iseconds)"
printf '%s\n' '----------------------------------------'

core_count=$(ps -eo comm= | awk '$1 ~ /^open5gs-.*d$/ {count++} END {print count+0}')
if [ "$core_count" -eq 11 ]; then
    pass "Open5GS core functions: $core_count/11"
else
    fail "Open5GS core functions: $core_count/11"
fi

if pgrep -x nr-gnb >/dev/null; then
    pass "UERANSIM gNB is running"
else
    fail "UERANSIM gNB is not running"
fi

ue_count=$(pgrep -xc nr-ue 2>/dev/null || true)
if [ "$ue_count" -eq 2 ]; then
    pass "UERANSIM UEs: $ue_count/2"
else
    fail "UERANSIM UEs: $ue_count/2"
fi

for namespace in ue1 ue2; do
    if ip netns list | awk '{print $1}' | grep -qx "$namespace"; then
        pass "Namespace $namespace exists"
    else
        fail "Namespace $namespace is missing"
        continue
    fi

    if sudo -n ip netns exec "$namespace" ping -c 1 -W 2 10.45.0.1 >/dev/null 2>&1; then
        pass "$namespace reaches the 5G gateway"
    else
        fail "$namespace cannot reach the 5G gateway"
    fi

    if sudo -n ip netns exec "$namespace" ping -c 1 -W 2 8.8.8.8 >/dev/null 2>&1; then
        pass "$namespace reaches the internet"
    else
        fail "$namespace cannot reach the internet"
    fi
done

if ss -ltn | awk '$4 ~ /:5201$/ {found=1} END {exit !found}'; then
    pass "iperf3 server is listening on TCP port 5201"
else
    fail "iperf3 server is not listening on TCP port 5201"
fi

ue1_qdisc=$(sudo -n ip netns exec ue1 tc qdisc show dev uesimtun0 2>/dev/null || true)
if [[ "$ue1_qdisc" == *"rate 300Mbit"* && "$ue1_qdisc" == *"delay 8ms"* ]]; then
    pass "SST 1 policy is active: 300 Mbit/s, 8 ms delay"
else
    fail "SST 1 policy does not match 300 Mbit/s, 8 ms delay"
fi

ue2_qdisc=$(sudo -n ip netns exec ue2 tc qdisc show dev uesimtun0 2>/dev/null || true)
if [[ "$ue2_qdisc" == *"rate 100Mbit"* && "$ue2_qdisc" == *"delay 2ms"* ]]; then
    pass "SST 2 policy is active: 100 Mbit/s, 2 ms delay"
else
    fail "SST 2 policy does not match 100 Mbit/s, 2 ms delay"
fi

for result_file in \
    "$HOME/fiveg-project/results/benchmarks.csv" \
    "$HOME/fiveg-project/results/repeated_tests.csv"; do
    if [ -s "$result_file" ]; then
        pass "Result file exists: $(basename "$result_file")"
    else
        fail "Result file is missing or empty: $(basename "$result_file")"
    fi
done

printf '%s\n' '----------------------------------------'
printf 'Summary: %d passed, %d failed\n' "$PASS_COUNT" "$FAIL_COUNT"

if [ "$FAIL_COUNT" -eq 0 ]; then
    printf 'OVERALL STATUS: HEALTHY\n'
    exit 0
fi

printf 'OVERALL STATUS: ATTENTION REQUIRED\n'
exit 1
