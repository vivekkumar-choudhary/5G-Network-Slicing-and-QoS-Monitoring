#!/usr/bin/env bash

set -u

LAB_USER="${SUDO_USER:-${USER:-ubuntu}}"
if [ "$LAB_USER" = "root" ]; then
    LAB_USER="ubuntu"
fi
LAB_HOME="$(getent passwd "$LAB_USER" | cut -d: -f6)"

OPEN5GS_BIN="$LAB_HOME/open5gs/install/bin"
OPEN5GS_CONFIG="$LAB_HOME/open5gs/install/etc/open5gs"
UERANSIM_BIN="$LAB_HOME/UERANSIM/build"
UERANSIM_CONFIG="$LAB_HOME/UERANSIM/config"
PROJECT="$LAB_HOME/fiveg-project"
LOG_DIR="$PROJECT/logs"
DASHBOARD_APP="$PROJECT/dashboard/app.py"
HEALTH_CHECK="$PROJECT/scripts/fiveg_health_check.sh"

CORE_FUNCTIONS=(nrf scp amf smf upf ausf udm udr pcf nssf bsf)

require_root() {
    if [ "$EUID" -ne 0 ]; then
        exec sudo "$0" "$@"
    fi
}

prepare_log() {
    local log_file="$1"
    mkdir -p "$LOG_DIR"
    touch "$log_file"
    chown "$LAB_USER:$LAB_USER" "$log_file"
}

configure_network() {
    echo "Configuring ogstun, forwarding, and NAT..."

    if ! ip link show ogstun >/dev/null 2>&1; then
        ip tuntap add name ogstun mode tun
    fi
    ip address replace 10.45.0.1/16 dev ogstun
    ip -6 address replace 2001:db8:cafe::1/48 dev ogstun
    ip link set ogstun up

    sysctl -q -w net.ipv4.ip_forward=1
    sysctl -q -w net.ipv4.conf.all.rp_filter=0
    sysctl -q -w net.ipv4.conf.ogstun.rp_filter=0

    iptables -C INPUT -i ogstun -j ACCEPT >/dev/null 2>&1 || \
        iptables -I INPUT 1 -i ogstun -j ACCEPT
    iptables -C FORWARD -i ogstun -j ACCEPT >/dev/null 2>&1 || \
        iptables -I FORWARD 1 -i ogstun -j ACCEPT
    iptables -C FORWARD -o ogstun -j ACCEPT >/dev/null 2>&1 || \
        iptables -I FORWARD 1 -o ogstun -j ACCEPT
    iptables -t nat -C POSTROUTING -s 10.45.0.0/16 ! -o ogstun -j MASQUERADE >/dev/null 2>&1 || \
        iptables -t nat -A POSTROUTING -s 10.45.0.0/16 ! -o ogstun -j MASQUERADE
}

start_nf() {
    local nf="$1"
    local binary="$OPEN5GS_BIN/open5gs-${nf}d"
    local config="$OPEN5GS_CONFIG/${nf}.yaml"
    local log_file="$LOG_DIR/${nf}-console.log"

    if pgrep -f "$binary" >/dev/null; then
        echo "Open5GS $nf is already running"
        return 0
    fi

    prepare_log "$log_file"
    sudo -u "$LAB_USER" env HOME="$LAB_HOME" \
        nohup "$binary" -c "$config" >>"$log_file" 2>&1 &
    sleep 1

    if pgrep -f "$binary" >/dev/null; then
        echo "Started Open5GS $nf"
        return 0
    fi

    echo "Failed to start Open5GS $nf; inspect $log_file" >&2
    return 1
}

start_core() {
    systemctl start mongod

    start_nf nrf || return 1
    start_nf scp || return 1
    sleep 2

    local nf
    for nf in amf smf upf ausf udm udr pcf nssf bsf; do
        start_nf "$nf" || return 1
    done
    sleep 3
}

start_iperf() {
    local log_file="$LOG_DIR/iperf3-server.log"
    if ss -ltn | awk '$4 ~ /:5201$/ {found=1} END {exit !found}'; then
        echo "iperf3 server is already running"
        return 0
    fi

    prepare_log "$log_file"
    sudo -u "$LAB_USER" env HOME="$LAB_HOME" \
        setsid -f iperf3 -s -B 10.45.0.1 >>"$log_file" 2>&1 < /dev/null
    sleep 2
    if ss -ltn | awk '$4 ~ /:5201$/ {found=1} END {exit !found}'; then
        echo "Started detached iperf3 server"
        return 0
    fi

    echo "Failed to start iperf3 server; inspect $log_file" >&2
    return 1
}

start_gnb() {
    local log_file="$LOG_DIR/gnb-console.log"
    if pgrep -x nr-gnb >/dev/null; then
        echo "UERANSIM gNB is already running"
        return 0
    fi

    prepare_log "$log_file"
    sudo -u "$LAB_USER" env HOME="$LAB_HOME" \
        nohup "$UERANSIM_BIN/nr-gnb" -c "$UERANSIM_CONFIG/open5gs-gnb.yaml" \
        >>"$log_file" 2>&1 &
    sleep 3

    if pgrep -x nr-gnb >/dev/null; then
        echo "Started UERANSIM gNB"
        return 0
    fi

    echo "Failed to start gNB; inspect $log_file" >&2
    return 1
}

wait_for_tun() {
    local attempt
    local cidr=""
    for attempt in $(seq 1 40); do
        cidr=$(ip -4 -o address show dev uesimtun0 2>/dev/null | awk '{print $4; exit}')
        if [ -n "$cidr" ]; then
            printf '%s\n' "$cidr"
            return 0
        fi
        sleep 1
    done
    return 1
}

start_one_ue() {
    local label="$1"
    local config="$2"
    local namespace="$3"
    local rate="$4"
    local delay="$5"
    local log_file="$LOG_DIR/${namespace}-console.log"
    local cidr=""

    prepare_log "$log_file"
    nohup "$UERANSIM_BIN/nr-ue" -c "$config" >>"$log_file" 2>&1 &
    local ue_pid=$!

    if ! cidr=$(wait_for_tun); then
        echo "$label did not create uesimtun0; inspect $log_file" >&2
        kill "$ue_pid" 2>/dev/null || true
        return 1
    fi

    ip netns add "$namespace"
    ip link set uesimtun0 netns "$namespace"
    ip netns exec "$namespace" ip link set lo up
    ip netns exec "$namespace" ip link set uesimtun0 up
    ip netns exec "$namespace" ip address replace "$cidr" dev uesimtun0
    ip netns exec "$namespace" ip route replace default dev uesimtun0
    ip netns exec "$namespace" tc qdisc replace dev uesimtun0 root netem \
        rate "$rate" delay "$delay"

    echo "Started $label in $namespace with address $cidr"
}

start_ues() {
    local ue_count
    ue_count=$(pgrep -xc nr-ue 2>/dev/null || true)

    if [ "$ue_count" -eq 2 ] && \
       ip netns list | awk '{print $1}' | grep -qx ue1 && \
       ip netns list | awk '{print $1}' | grep -qx ue2; then
        echo "Both UEs and namespaces are already running"
        ip netns exec ue1 tc qdisc replace dev uesimtun0 root netem rate 300mbit delay 8ms
        ip netns exec ue2 tc qdisc replace dev uesimtun0 root netem rate 100mbit delay 2ms
        return 0
    fi

    pkill -x nr-ue 2>/dev/null || true
    sleep 2
    ip netns del ue1 2>/dev/null || true
    ip netns del ue2 2>/dev/null || true
    ip link del uesimtun0 2>/dev/null || true

    start_one_ue \
        "UE1/SST1" "$UERANSIM_CONFIG/open5gs-ue.yaml" ue1 300mbit 8ms || return 1
    start_one_ue \
        "UE2/SST2" "$UERANSIM_CONFIG/slice2-ue.yaml" ue2 100mbit 2ms || return 1
}

start_dashboard() {
    local log_file="$LOG_DIR/dashboard-console.log"
    local python_bin="$PROJECT/venv/bin/python"

    if pgrep -f "streamlit run $DASHBOARD_APP" >/dev/null; then
        echo "Dashboard is already running"
        return 0
    fi

    prepare_log "$log_file"
    nohup "$python_bin" -m streamlit run "$DASHBOARD_APP" \
        --server.address 127.0.0.1 >>"$log_file" 2>&1 &
    sleep 3
    echo "Started dashboard"
}

show_status() {
    if [ ! -x "$HEALTH_CHECK" ]; then
        echo "Health-check script is missing: $HEALTH_CHECK" >&2
        return 1
    fi

    if [ "$EUID" -eq 0 ]; then
        sudo -u "$LAB_USER" env HOME="$LAB_HOME" "$HEALTH_CHECK"
    else
        "$HEALTH_CHECK"
    fi
}

start_lab() {
    require_root start
    mkdir -p "$LOG_DIR"
    chown "$LAB_USER:$LAB_USER" "$PROJECT" "$LOG_DIR"

    configure_network || return 1
    start_core || return 1
    start_iperf || return 1
    start_gnb || return 1
    start_ues || return 1
    start_dashboard || return 1

    echo "Waiting for final registration checks..."
    sleep 5
    show_status
}

stop_lab() {
    require_root stop
    echo "Stopping dashboard, UEs, gNB, iperf3, and Open5GS..."

    pkill -f "streamlit run $DASHBOARD_APP" 2>/dev/null || true
    pkill -x nr-ue 2>/dev/null || true
    sleep 2
    ip netns del ue1 2>/dev/null || true
    ip netns del ue2 2>/dev/null || true
    ip link del uesimtun0 2>/dev/null || true
    pkill -x nr-gnb 2>/dev/null || true
    pkill -f "iperf3 -s -B 10.45.0.1" 2>/dev/null || true

    local nf
    for nf in bsf nssf pcf udr udm ausf upf smf amf scp nrf; do
        pkill -f "$OPEN5GS_BIN/open5gs-${nf}d" 2>/dev/null || true
    done

    echo "5G lab processes stopped. MongoDB and ogstun were left available."
}

usage() {
    echo "Usage: $0 {start|stop|restart|status}"
}

case "${1:-}" in
    start)
        start_lab
        ;;
    stop)
        stop_lab
        ;;
    restart)
        require_root restart
        stop_lab
        sleep 3
        start_lab
        ;;
    status)
        show_status
        ;;
    *)
        usage
        exit 2
        ;;
esac
