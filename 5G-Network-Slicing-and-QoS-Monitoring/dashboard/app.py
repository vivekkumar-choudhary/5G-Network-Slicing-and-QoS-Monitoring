import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st


def udp_receiver(payload):
    """Never substitute a sender rate for receiver throughput."""
    for block in (payload.get('server_output_json', {}).get('end', {}), payload.get('end', {})):
        for key in ('sum_received', 'sum'):
            item = block.get(key)
            if isinstance(item, dict) and item.get('sender') is False:
                return dict(item)
    text = payload.get('server_output_text', '')
    pattern = (r'\[\s*(?:\d+|SUM)\s*\]\s+[\d.]+\s*-\s*[\d.]+\s+sec\s+'
               r'[\d.]+\s+\S+\s+([\d.]+)\s+([KMGT]?)bits/sec\s+'
               r'([\d.]+)\s+ms\s+(\d+)\s*/\s*(\d+)\s+\(([\d.]+)%\)\s+receiver')
    matches = list(re.finditer(pattern, text))
    if matches:
        m = matches[-1]
        return dict(bits_per_second=float(m[1])*({'':1,'K':1e3,'M':1e6,'G':1e9,'T':1e12}[m[2]]),
                    jitter_ms=float(m[3]), lost_packets=int(m[4]), packets=int(m[5]),
                    lost_percent=float(m[6]), sender=False, source='server_text_rounded')
    raise ValueError('Receiver-side UDP summary unavailable; sender rate was not used.')


st.set_page_config(page_title="5G Application Performance Lab", layout="wide")
st.title("Interactive 5G Network Slicing Monitor")
st.caption("Open5GS Core + UERANSIM gNB + two virtual 5G phones")
st.info("Live 5G lab · Healthcare and Smart Factory workloads · Measured FIFO vs priority comparisons. "
        "For the main experiment, scroll to Controlled shared-bottleneck experiments.")

RESULTS_FILE = Path("/home/ubuntu/fiveg-project/results/benchmarks.csv")
REPEATED_RESULTS_FILE = Path("/home/ubuntu/fiveg-project/results/repeated_tests.csv")
SLICES = {
    "SST 1 - eMBB profile (UE1)": {"namespace": "ue1"},
    "SST 2 - Low-latency profile (UE2)": {"namespace": "ue2"},
}


def run(command, timeout=8):
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return subprocess.CompletedProcess(command, 1, "", str(exc))


def namespace_ip(namespace):
    result = run(
        [
            "ip",
            "netns",
            "exec",
            namespace,
            "ip",
            "-4",
            "-o",
            "address",
            "show",
            "dev",
            "uesimtun0",
        ],
        timeout=3,
    )
    match = re.search(r"\binet\s+([0-9.]+)/", result.stdout)
    return match.group(1) if match else None


def ping_latency(namespace):
    result = run(
        ["ip", "netns", "exec", namespace, "ping", "-c", "1", "-W", "1", "8.8.8.8"],
        timeout=3,
    )
    match = re.search(r"time[=<]([0-9.]+)", result.stdout)
    return float(match.group(1)) if match else None


def network_status():
    process_names = run(["ps", "-eo", "comm="]).stdout.splitlines()
    core_count = sum(
        1
        for name in process_names
        if re.fullmatch(r"open5gs-.*d", name.strip())
    )
    gnb_count = len(run(["ps", "-C", "nr-gnb", "-o", "pid="]).stdout.splitlines())
    ue_count = len(run(["ps", "-C", "nr-ue", "-o", "pid="]).stdout.splitlines())
    return core_count, gnb_count, ue_count


if "latency_history" not in st.session_state:
    st.session_state.latency_history = []


@st.fragment(run_every="2s")
def live_panel():
    latency_1 = ping_latency("ue1")
    latency_2 = ping_latency("ue2")
    core_count, gnb_count, ue_count = network_status()

    now = datetime.now()
    st.session_state.latency_history.append(
        {"Time": now, "SST 1 latency (ms)": latency_1, "SST 2 latency (ms)": latency_2}
    )
    st.session_state.latency_history = st.session_state.latency_history[-90:]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Core Functions", f"{core_count}/11")
    c2.metric("gNB process", "Running" if gnb_count else "Offline")
    c3.metric("UE processes", f"{ue_count}/2")
    c4.metric("SST 1 Latency", f"{latency_1:.2f} ms" if latency_1 else "Offline")
    c5.metric("SST 2 Latency", f"{latency_2:.2f} ms" if latency_2 else "Offline")

    if latency_1 is not None and latency_2 is not None:
        st.success("Both UE data paths respond to internet ping; process counts do not independently verify registration")
    else:
        st.warning("One or more slice data paths are not responding")

    history = pd.DataFrame(st.session_state.latency_history).set_index("Time")
    st.line_chart(history, height=330)


live_panel()

st.subheader("Interactive Slice Benchmark")
left, middle, right = st.columns(3)
selected_slice = left.selectbox("Select slice", list(SLICES))
protocol = middle.selectbox("Traffic type", ["TCP", "UDP"])
udp_rate = right.slider("UDP target rate (Mbps)", 10, 500, 100, 10)

if st.button("Run live 5G test", type="primary"):
    selection = SLICES[selected_slice]
    command = [
        "ip",
        "netns",
        "exec",
        selection["namespace"],
        "iperf3",
        "-c",
        "10.45.0.1",
        "-J",
        "--get-server-output",
        "-t",
        "5",
    ]
    if protocol == "UDP":
        command.extend(["-u", "-b", f"{udp_rate}M"])
    else:
        command.extend(["-P", "4"])

    with st.spinner(f"Running {protocol} test through {selected_slice}..."):
        result = run(command, timeout=15)

    try:
        payload = json.loads(result.stdout)
        end = payload["end"]
        if protocol == "TCP":
            summary = end["sum_received"]
            speed = summary["bits_per_second"] / 1_000_000
            retransmits = end.get("sum_sent", {}).get("retransmits", 0)
            jitter = 0.0
            loss = 0.0
        else:
            summary = udp_receiver(payload)
            speed = summary["bits_per_second"] / 1_000_000
            jitter = summary.get("jitter_ms", 0.0)
            loss = summary.get("lost_percent", 0.0)
            retransmits = 0

        result_row = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "slice": selected_slice,
            "protocol": protocol,
            "throughput_mbps": round(speed, 2),
            "jitter_ms": round(jitter, 3),
            "packet_loss_percent": round(loss, 3),
            "retransmits": retransmits,
            "ue_ip": namespace_ip(selection["namespace"]) or "unknown",
        }

        RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame([result_row]).to_csv(
            RESULTS_FILE,
            mode="a",
            header=not RESULTS_FILE.exists(),
            index=False,
        )

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Throughput", f"{speed:.2f} Mbps")
        m2.metric("Jitter", f"{jitter:.3f} ms")
        m3.metric("Packet Loss", f"{loss:.3f}%")
        m4.metric("Retransmits", str(retransmits))
        st.success("Benchmark completed and saved")
    except Exception:
        st.error("The benchmark could not run. Confirm that the iperf3 server is running on 10.45.0.1.")
        if result.stderr:
            st.code(result.stderr)

if RESULTS_FILE.exists():
    results = pd.read_csv(RESULTS_FILE)
    st.subheader("Saved Test Results")
    st.dataframe(results.tail(20), use_container_width=True, hide_index=True)
    st.download_button(
        "Download results as CSV",
        data=results.to_csv(index=False),
        file_name="5g_slice_benchmarks.csv",
        mime="text/csv",
    )

if REPEATED_RESULTS_FILE.exists():
    repeated = pd.read_csv(REPEATED_RESULTS_FILE)
    numeric_columns = [
        "throughput_mbps",
        "jitter_ms",
        "packet_loss_percent",
        "retransmits",
    ]
    repeated[numeric_columns] = repeated[numeric_columns].apply(
        pd.to_numeric, errors="coerce"
    )

    summary = (
        repeated.groupby(["slice", "protocol"], as_index=False)
        .agg(
            tests=("run", "count"),
            avg_throughput_mbps=("throughput_mbps", "mean"),
            avg_jitter_ms=("jitter_ms", "mean"),
            avg_packet_loss_percent=("packet_loss_percent", "mean"),
            avg_retransmits=("retransmits", "mean"),
        )
        .round(3)
    )

    st.subheader("Repeated Test Analysis")
    st.caption("Averages of the saved runs per protocol and slice")
    st.dataframe(summary, use_container_width=True, hide_index=True)

    tcp_summary = summary[summary["protocol"] == "TCP"].set_index("slice")
    udp_summary = summary[summary["protocol"] == "UDP"].set_index("slice")

    chart_1, chart_2 = st.columns(2)
    chart_1.markdown("#### Average TCP throughput")
    chart_1.bar_chart(tcp_summary[["avg_throughput_mbps"]], height=300)
    chart_2.markdown("#### Average TCP retransmissions")
    chart_2.bar_chart(tcp_summary[["avg_retransmits"]], height=300)

    chart_3, chart_4 = st.columns(2)
    chart_3.markdown("#### Average UDP throughput")
    chart_3.bar_chart(udp_summary[["avg_throughput_mbps"]], height=300)
    chart_4.markdown("#### Average UDP packet loss")
    chart_4.bar_chart(udp_summary[["avg_packet_loss_percent"]], height=300)

    st.download_button(
        "Download repeated tests as CSV",
        data=repeated.to_csv(index=False),
        file_name="5g_slice_repeated_tests.csv",
        mime="text/csv",
    )

# Application experiments: no changes to Open5GS configuration or traffic policies.
import socket
import threading
import time
import sys
import uuid
import fcntl
from contextlib import contextmanager
from datetime import timezone

DOMAIN_FILE = RESULTS_FILE.with_name("domain_experiments.csv")
PROFILES = {
    "Healthcare": {"message": "Synthetic patient-monitoring messages", "bytes": 128,
                   "interval": 0.1, "video_mbps": 20},
    "Smart factory": {"message": "Synthetic machine-control messages", "bytes": 64,
                      "interval": 0.02, "video_mbps": 40},
}

# Executed in UE2 so packets traverse its existing 5G tunnel.
MESSAGE_CLIENT = r'''
import socket, time, json, sys, statistics
host, port, size, interval, duration = sys.argv[1:]
port, size = int(port), int(size)
interval, duration = float(interval), float(duration)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.connect((host, port))
s.settimeout(0.25)
sent = received = 0
rtts = []
start = time.monotonic()
while time.monotonic() - start < duration:
    scheduled = start + sent * interval
    if scheduled > time.monotonic():
        time.sleep(scheduled - time.monotonic())
    if time.monotonic() - start >= duration:
        break
    packet = str(sent).encode().ljust(size, b'x')
    tick = time.monotonic()
    s.send(packet)
    sent += 1
    deadline = tick + 0.25
    while time.monotonic() < deadline:
        s.settimeout(max(0.001, deadline-time.monotonic()))
        try:
            reply = s.recv(2048)
        except socket.timeout:
            break
        if reply == packet:
            received += 1
            rtts.append((time.monotonic()-tick)*1000)
            break
s.close()
ordered = sorted(rtts)
p95 = ordered[max(0, __import__('math').ceil(len(ordered)*0.95)-1)] if ordered else None
print(json.dumps(dict(sent=sent, received=received,
    delivery_percent=100*received/sent if sent else None,
    mean_rtt_ms=statistics.mean(rtts) if rtts else None,
    p95_rtt_ms=p95, max_rtt_ms=max(rtts) if rtts else None,
    actual_duration_s=time.monotonic()-start)))
'''


@contextmanager
def echo_endpoint(host="10.45.0.1"):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, 0))
    sock.settimeout(0.1)
    stopped = threading.Event()

    def serve():
        while not stopped.is_set():
            try:
                data, peer = sock.recvfrom(2048)
                sock.sendto(data, peer)
            except socket.timeout:
                continue
            except OSError:
                break

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    try:
        yield sock.getsockname()[1]
    finally:
        stopped.set()
        worker.join(timeout=1)
        sock.close()


def message_trial(profile, port, duration):
    result = run(["ip", "netns", "exec", "ue2", sys.executable, "-c",
                  MESSAGE_CLIENT, "10.45.0.1", str(port), str(profile["bytes"]),
                  str(profile["interval"]), str(duration)], timeout=duration+5)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout or "Message client failed")
    metrics = json.loads(result.stdout)
    if not metrics["received"]:
        raise RuntimeError("No application echo replies received; check UE2 connectivity")
    return metrics


def experiment_pair(domain, duration, repetition, batch):
    profile = PROFILES[domain]
    rows = []
    with echo_endpoint() as port:
        for condition in ("baseline", "video_load"):
            load = None
            try:
                if condition == "video_load":
                    load = subprocess.Popen(
                        ["ip", "netns", "exec", "ue1", "iperf3", "-c", "10.45.0.1",
                         "-u", "-b", str(profile["video_mbps"])+"M", "-t", str(duration+3), "-J", "--get-server-output"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    time.sleep(1)
                    if load.poll() is not None:
                        out, err = load.communicate()
                        raise RuntimeError("Video load exited early: " + (err or out)[-500:])
                metrics = message_trial(profile, port, duration)
                video = {}
                if load is not None:
                    out, err = load.communicate(timeout=duration+8)
                    payload = json.loads(out)
                    if load.returncode or payload.get("error"):
                        raise RuntimeError(payload.get("error") or err or "Video load failed")
                    end = payload["end"]
                    video = udp_receiver(payload)
                    if not video or not video.get("bits_per_second", 0):
                        raise RuntimeError("No received video-load throughput recorded")
                rows.append(dict(
                    timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    batch=batch, domain=domain, repetition=repetition, condition=condition,
                    message_bytes=profile["bytes"], requested_interval_ms=profile["interval"]*1000,
                    requested_duration_s=duration, message_namespace="ue2", video_namespace="ue1",
                    message_ue_ip=namespace_ip("ue2"), video_ue_ip=namespace_ip("ue1"),
                    video_target_mbps=profile["video_mbps"] if load else 0,
                    video_received_mbps=video.get("bits_per_second", 0)/1e6 if load else None,
                    video_loss_percent=video.get("lost_percent") if load else None,
                    ue1_qdisc=run(["ip", "netns", "exec", "ue1", "tc", "qdisc", "show", "dev", "uesimtun0"]).stdout.strip(),
                    ue2_qdisc=run(["ip", "netns", "exec", "ue2", "tc", "qdisc", "show", "dev", "uesimtun0"]).stdout.strip(),
                    **metrics))
            finally:
                if load is not None and load.poll() is None:
                    load.terminate()
                    try:
                        load.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        load.kill()
                        load.communicate()
    return rows


st.divider()
st.header("Exploratory domain tests — original local-gateway path")
st.caption("Synthetic workloads over existing 5G UE sessions; service differentiation is emulated by Linux tc/netem.")
domain = st.selectbox("Application domain", list(PROFILES))
profile = PROFILES[domain]
st.write(f"UE2: {profile['message']}, {profile['bytes']} payload bytes, requested every "
         f"{profile['interval']*1000:.0f} ms. UE1: {profile['video_mbps']} Mbps video-like UDP load.")
st.info("These are illustrative lab settings, not clinical or industrial requirements. "
        "Messages use stop-and-wait UDP echo (250 ms timeout); achieved sending rate can decrease under loss. "
        "RTT includes both directions. No actual video is decoded and no patient data is used.")
duration = st.select_slider("Message-test duration per condition (seconds)", options=[5, 10, 20], value=5)
repetitions = st.selectbox("Repetitions", [1, 3, 5], index=0)
st.warning("Run only one experiment at a time. Do not run other dashboard or terminal iperf tests during this experiment. "
           "Baseline and load use the SAME existing policies: this does not compare slicing on/off or prove guaranteed isolation.")
if st.button("Run domain baseline + video-load experiment"):
    DOMAIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(DOMAIN_FILE.with_suffix(".lock"), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            st.error("Another domain experiment is running. Wait for it to finish.")
        else:
            try:
                batch = uuid.uuid4().hex[:12]
                progress = st.progress(0)
                with st.spinner("Measuring synthetic messages, first alone and then with UE1 traffic..."):
                    for repetition in range(1, repetitions+1):
                        rows = experiment_pair(domain, duration, repetition, batch)
                        pd.DataFrame(rows).to_csv(DOMAIN_FILE, mode="a", index=False,
                            header=not DOMAIN_FILE.exists() or DOMAIN_FILE.stat().st_size == 0)
                        progress.progress(repetition/repetitions)
                st.success("Experiment completed. Measured results saved; inspect them below.")
            except Exception as exc:
                st.error(f"Experiment failed: {exc}. Any earlier completed pairs remain saved.")
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

if DOMAIN_FILE.exists():
    domain_results = pd.read_csv(DOMAIN_FILE)
    st.subheader("Saved domain measurements")
    batches = domain_results["batch"].drop_duplicates().tolist()[::-1]
    selected_batch = st.selectbox("Experiment batch", batches)
    selected = domain_results[domain_results["batch"] == selected_batch]
    st.dataframe(selected, use_container_width=True, hide_index=True)
    domain_summary = selected.groupby(["domain", "condition"]).agg(
        trials=("repetition", "count"), mean_rtt_ms=("mean_rtt_ms", "mean"),
        mean_trial_p95_rtt_ms=("p95_rtt_ms", "mean"),
        mean_delivery_percent=("delivery_percent", "mean"),
        received_video_mbps=("video_received_mbps", "mean"))
    st.dataframe(domain_summary.round(3), use_container_width=True)
    st.line_chart(domain_summary.reset_index().set_index("condition")[["mean_rtt_ms", "mean_trial_p95_rtt_ms"]])
    st.caption("P95 summary is the mean of trial P95 values, not a pooled packet P95. "
               "UE1 and UE2 have separate qdiscs; this load is not necessarily a shared bottleneck. "
               "A small latency change is a valid result, not proof of production slice isolation.")
    st.download_button("Download domain measurements CSV", domain_results.to_csv(index=False),
                       file_name="5g_domain_experiments.csv", mime="text/csv")

# Controlled shared-link comparison. Only app-link's leaf qdisc is modified.
CONTROLLED_FILE = RESULTS_FILE.with_name("controlled_domain_results.csv")
ECHO_SERVER = r'''
import socket
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
s.bind(('192.0.2.2',9999))
print('READY',flush=True)
while True:
    data,peer=s.recvfrom(2048)
    s.sendto(data,peer)
'''


def checked(args, timeout=8):
    result = run(args, timeout)
    if result.returncode:
        raise RuntimeError(' '.join(args[:6])+': '+(result.stderr or result.stdout))
    return result.stdout


def shared_policy(mode):
    prefix = ["tc", "qdisc", "replace", "dev", "app-link"]
    if mode == "fifo":
        checked(prefix+["parent", "1:10", "handle", "10:", "pfifo", "limit", "100"])
    else:
        checked(prefix+["parent", "1:10", "handle", "20:", "prio", "bands", "2",
                        "priomap"]+["1"]*16)
        checked(prefix+["parent", "20:1", "handle", "21:", "pfifo", "limit", "20"])
        checked(prefix+["parent", "20:2", "handle", "22:", "pfifo", "limit", "80"])
        # Keep the verified ping priority rule and add UDP message-port classification.
        checked(["tc", "filter", "replace", "dev", "app-link", "parent", "20:",
                 "protocol", "ip", "prio", "1", "handle", "800::1", "u32",
                 "match", "ip", "protocol", "1", "0xff", "flowid", "20:1"])
        checked(["tc", "filter", "replace", "dev", "app-link", "parent", "20:",
                 "protocol", "ip", "prio", "2", "handle", "801::1", "u32",
                 "match", "ip", "protocol", "17", "0xff",
                 "match", "ip", "dport", "9999", "0xffff", "flowid", "20:1"])


def stop_child(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()


def controlled_run(domain, mode, duration, repetition, batch, raw_dir):
    import select
    profile = PROFILES[domain]
    echo = load = None
    shared_policy(mode)
    stem = domain.lower().replace(' ', '_')+f"_{repetition}_{mode}"
    evidence = {"domain": domain, "mode": mode}
    try:
        echo = subprocess.Popen(["ip", "netns", "exec", "appserver", sys.executable,
                                 "-u", "-c", ECHO_SERVER], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        ready, _, _ = select.select([echo.stdout], [], [], 3)
        if not ready or echo.stdout.readline().strip() != "READY":
            raise RuntimeError("Application echo server could not start on UDP 9999")
        evidence['qdisc_before'] = checked(["tc", "-s", "qdisc", "show", "dev", "app-link"])
        evidence['filters'] = checked(["tc", "filter", "show", "dev", "app-link", "parent", "20:"]) if mode == 'priority' else ''
        load = subprocess.Popen(["ip", "netns", "exec", "ue1", "iperf3", "-c", "192.0.2.2",
                                 "-u", "-b", str(profile['video_mbps'])+"M", "-t", str(duration+4), "-J", "--get-server-output"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(2)
        if load.poll() is not None:
            out, err = load.communicate()
            raise RuntimeError("Background load exited early: "+(err or out)[-500:])
        client = checked(["ip", "netns", "exec", "ue2", sys.executable, "-c", MESSAGE_CLIENT,
                          "192.0.2.2", "9999", str(profile['bytes']), str(profile['interval']), str(duration)], duration+5)
        metrics = json.loads(client)
        evidence['messages'] = metrics
        # All-timeout trials are still legitimate measurements, not silently discarded.
        out, err = load.communicate(timeout=duration+10)
        evidence['iperf'] = json.loads(out)
        if load.returncode or evidence['iperf'].get('error'):
            raise RuntimeError(evidence['iperf'].get('error') or err or 'iperf failed')
        end = evidence['iperf']['end']
        video = udp_receiver(evidence['iperf'])
        if not video or video.get('bits_per_second', 0) <= 0:
            raise RuntimeError('No received background traffic measured')
        evidence['qdisc_after'] = checked(["tc", "-s", "qdisc", "show", "dev", "app-link"])
        evidence['class_after'] = checked(["tc", "-s", "class", "show", "dev", "app-link"])
        return dict(timestamp=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                    batch=batch, domain=domain, repetition=repetition, policy=mode,
                    bottleneck_mbps=10, message_bytes=profile['bytes'],
                    requested_interval_ms=profile['interval']*1000, duration_s=duration,
                    offered_video_mbps=profile['video_mbps'],
                    received_video_mbps=video['bits_per_second']/1e6,
                    video_loss_percent=video.get('lost_percent'),
                    message_ue_ip=namespace_ip('ue2'), video_ue_ip=namespace_ip('ue1'),
                    evidence_file=str(raw_dir/(stem+'.json')), **metrics)
    except Exception as exc:
        evidence['error'] = str(exc)
        raise
    finally:
        stop_child(load)
        stop_child(echo)
        (raw_dir/(stem+'.json')).write_text(json.dumps(evidence, indent=2))


def comparison_insights(frame):
    """Only compare complete, matched repetitions with identical offered settings."""
    reports = []
    for name in frame['domain'].unique():
        group = frame[frame['domain'] == name]
        fifo = group[group['policy'] == 'fifo'].set_index('repetition')
        priority = group[group['policy'] == 'priority'].set_index('repetition')
        common = fifo.index.intersection(priority.index)
        if fifo.index.has_duplicates or priority.index.has_duplicates or not len(common):
            reports.append(dict(domain=name, verdict='Comparison incomplete', detail='No unique matched FIFO/priority pairs available.'))
            continue
        left, right = fifo.loc[common], priority.loc[common]
        settings = ['bottleneck_mbps', 'message_bytes', 'requested_interval_ms', 'duration_s', 'offered_video_mbps']
        if not all((left[c] == right[c]).all() for c in settings):
            reports.append(dict(domain=name, verdict='Settings differ — no verdict', detail='Repeat both policies with identical workload settings.'))
            continue
        a, b = left['mean_rtt_ms'].mean(), right['mean_rtt_ms'].mean()
        p95a, p95b = left['p95_rtt_ms'].mean(), right['p95_rtt_ms'].mean()
        da = 100*left['received'].sum()/left['sent'].sum() if left['sent'].sum() else float('nan')
        db = 100*right['received'].sum()/right['sent'].sum() if right['sent'].sum() else float('nan')
        change = 100*(a-b)/a if pd.notna(a) and pd.notna(b) and a > 0 else None
        delivery_change = db-da
        if change is None:
            verdict = 'Insufficient reply data for a latency verdict'
        elif change > 5 and delivery_change >= -0.5:
            verdict = 'Priority: lower observed mean message RTT'
            if pd.notna(p95a) and pd.notna(p95b) and p95b > p95a*1.05:
                verdict = 'Mixed: lower mean RTT, but worse P95 RTT'
        elif change < -5 and delivery_change <= 0.5:
            verdict = 'FIFO: lower observed mean message RTT'
        elif (change > 5 and delivery_change < -0.5) or (change < -5 and delivery_change > 0.5):
            verdict = 'Mixed: latency and delivery trade off'
        elif delivery_change > 0.5:
            verdict = 'Priority: higher observed message delivery'
        elif delivery_change < -0.5:
            verdict = 'FIFO: higher observed message delivery'
        else:
            verdict = 'No clear practical difference in this batch'
        pairs = len(common)
        missing = len(fifo)+len(priority)-2*pairs
        reports.append(dict(domain=name, verdict=verdict, pairs=pairs,
            fifo_mean_rtt_ms=a, priority_mean_rtt_ms=b, mean_rtt_reduction_percent=change,
            fifo_mean_trial_p95_ms=p95a, priority_mean_trial_p95_ms=p95b,
            fifo_delivery_percent=da, priority_delivery_percent=db,
            fifo_video_mbps=left['received_video_mbps'].mean(),
            priority_video_mbps=right['received_video_mbps'].mean(),
            fifo_video_loss_percent=left['video_loss_percent'].mean(),
            priority_video_loss_percent=right['video_loss_percent'].mean(),
            detail=f'{pairs} matched repetition(s); {missing} unmatched row(s) excluded. '+
                   ('Preliminary single-pair result. ' if pairs == 1 else 'Repeated descriptive result; not a statistical significance claim. ')))
    return reports


def show_insights(frame):
    for report in comparison_insights(frame):
        st.subheader(report['domain'])
        st.write('**'+report['verdict']+'**')
        st.caption(report['detail'])
        if 'pairs' not in report:
            continue
        a, b = report['fifo_mean_rtt_ms'], report['priority_mean_rtt_ms']
        change = report['mean_rtt_reduction_percent']
        one, two = st.columns(2)
        one.metric('FIFO mean message RTT', f'{a:.3f} ms' if pd.notna(a) else 'No replies')
        two.metric('Priority mean message RTT', f'{b:.3f} ms' if pd.notna(b) else 'No replies')
        if change is not None:
            st.write(f"Mean RTT was **{abs(change):.1f}% {'lower' if change >= 0 else 'higher'}** with priority.")
        table = pd.DataFrame({
            'Measurement': ['Mean of trial P95 RTT (ms)', 'Message reply delivery (%)',
                            'Received background throughput (Mbps)', 'Background UDP loss (%)'],
            'FIFO': [report['fifo_mean_trial_p95_ms'], report['fifo_delivery_percent'],
                     report['fifo_video_mbps'], report['fifo_video_loss_percent']],
            'Priority': [report['priority_mean_trial_p95_ms'], report['priority_delivery_percent'],
                         report['priority_video_mbps'], report['priority_video_loss_percent']]})
        st.dataframe(table.round(3), hide_index=True, use_container_width=True)
        st.markdown('**Why this can help:** FIFO places small messages behind queued background packets. '
                    'The priority policy classifies UDP destination port 9999 into a queue served before background traffic, '
                    'while retaining the same 10 Mbps shared capacity. This is the tested mechanism, not proof that every latency change has that cause.')
        video_delta = report['priority_video_mbps']-report['fifo_video_mbps']
        if pd.notna(video_delta):
            st.write(f'**Trade-off:** background throughput changed by {video_delta:+.3f} Mbps with priority. '
                     'Check background loss as well; protecting messages does not remove the overload.')
        else:
            st.warning('Receiver throughput is unavailable for this older batch; no throughput trade-off conclusion can be drawn.')
        st.caption('Verdict uses transparent display heuristics: 5% mean-RTT change and 0.5 percentage-point delivery change. '
                   'These are not clinical limits, industrial requirements, or significance tests. '
                   'RTT covers replies received within 250 ms; missing replies remain in delivery counts. '
                   'The stop-and-wait client can reduce its achieved message rate during congestion. '
                   'Buffer allocation also changes (100 FIFO packets versus 20+80 priority packets). '
                   'This demonstrates transport QoS over a virtual 5G path, not guaranteed end-to-end slice isolation.')


@st.dialog('Measured comparison — result and explanation')
def results_dialog(frame):
    show_insights(frame)


st.divider()
st.header("Controlled shared-bottleneck experiments")
st.write("Both UEs send through app-link to 192.0.2.2. Compare FIFO with UDP-message priority "
         "at the same 10 Mbps shared uplink capacity and identical offered traffic within each domain.")
st.caption("Healthcare: 128-byte messages every 100 ms, 20 Mbps video-like UDP. "
           "Smart factory: 64-byte messages every 20 ms, 40 Mbps video-like UDP. "
           "Illustrative workload settings, not application standards. Priority is Linux transport QoS, not end-to-end 5G slice isolation.")
chosen = st.selectbox("Controlled experiment domain", ['Healthcare', 'Smart factory', 'Both domains'])
seconds = st.select_slider("Controlled trial duration (seconds)", [5, 10, 20], value=10)
count = st.selectbox("Controlled repetitions per policy", [1, 3, 5], index=0)
st.warning("Do not run any other benchmark concurrently. FIFO uses 100 packets; priority partitions "
           "the same total budget into 20 message / 80 background packets. Results reflect scheduling AND buffer partitioning. "
           "Policy order alternates across repetitions. The original UE tc/netem settings remain active in both conditions.")
if st.button("Run controlled FIFO vs priority comparison", type='primary'):
    CONTROLLED_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(DOMAIN_FILE.with_suffix('.lock'), 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            st.error('Another domain experiment is running.')
        else:
            started = False
            try:
                qdisc = checked(['tc', 'qdisc', 'show', 'dev', 'app-link'])
                classes = checked(['tc', 'class', 'show', 'dev', 'app-link'])
                if 'htb 1:' not in qdisc or 'htb 1:10' not in classes or 'rate 10Mbit' not in classes or 'ceil 10Mbit' not in classes:
                    raise RuntimeError('Expected app-link HTB class 1:10 at 10 Mbit/s is missing; do not change other interfaces.')
                checked(['ip', 'netns', 'exec', 'appserver', 'ip', '-4', 'address', 'show', 'dev', 'app-peer'])
                for ns in ['ue1', 'ue2']:
                    checked(['ip', 'netns', 'exec', ns, 'ping', '-n', '-c', '2', '-W', '2', '192.0.2.2'], 6)
                batch = uuid.uuid4().hex[:12]
                raw_dir = CONTROLLED_FILE.parent/'controlled_evidence'/batch
                raw_dir.mkdir(parents=True)
                (raw_dir/'initial_qdisc.txt').write_text(qdisc+'\n'+classes)
                domains = list(PROFILES) if chosen == 'Both domains' else [chosen]
                bar = st.progress(0)
                status = st.empty()
                done = 0
                started = True
                for name in domains:
                    for repetition in range(1, count+1):
                        order = ['fifo', 'priority'] if repetition % 2 else ['priority', 'fifo']
                        for mode in order:
                            status.write(f'{name}: repetition {repetition}/{count}, {mode}')
                            row = controlled_run(name, mode, seconds, repetition, batch, raw_dir)
                            pd.DataFrame([row]).to_csv(CONTROLLED_FILE, mode='a', index=False,
                                header=not CONTROLLED_FILE.exists() or CONTROLLED_FILE.stat().st_size == 0)
                            done += 1
                            bar.progress(done/(len(domains)*count*2))
                st.success('Controlled trials completed and saved. Review results before drawing conclusions.')
                st.session_state['insight_popup_batch'] = batch
            except Exception as exc:
                st.error(f'Controlled experiment stopped: {exc}. Completed rows remain saved.')
            finally:
                if started:
                    try:
                        shared_policy('priority')
                        st.caption('app-link left in priority mode (including ICMP and UDP 9999).')
                    except Exception as exc:
                        st.error(f'Could not restore priority mode: {exc}')
                fcntl.flock(lock, fcntl.LOCK_UN)

if CONTROLLED_FILE.exists():
    measurements = pd.read_csv(CONTROLLED_FILE)
    # Correct the displayed/exported view from raw evidence, without rewriting historical CSVs.
    for idx, row in measurements.iterrows():
        try:
            raw = json.loads(Path(row['evidence_file']).read_text())
            receiver = udp_receiver(raw['iperf'])
            measurements.at[idx, 'received_video_mbps'] = receiver['bits_per_second']/1e6
            measurements.at[idx, 'video_loss_percent'] = receiver.get('lost_percent')
        except (OSError, ValueError, KeyError, TypeError):
            measurements.at[idx, 'received_video_mbps'] = float('nan')
    st.caption('Background throughput is receiver-verified. Blank older values lack receiver evidence. '
               'Text-format receiver values are rounded by iperf3. Historical CSV files are not overwritten.')
    batch_id = st.selectbox('Controlled results batch', measurements['batch'].drop_duplicates().tolist()[::-1])
    view = measurements[measurements['batch'] == batch_id]
    st.dataframe(view, use_container_width=True, hide_index=True)
    summary = view.groupby(['domain', 'policy'], as_index=False).agg(
        trials=('repetition','count'), mean_rtt_ms=('mean_rtt_ms','mean'),
        trial_mean_rtt_std_ms=('mean_rtt_ms','std'), mean_trial_p95_ms=('p95_rtt_ms','mean'),
        sent=('sent','sum'), received=('received','sum'),
        mean_video_mbps=('received_video_mbps','mean'), mean_video_loss_percent=('video_loss_percent','mean'))
    summary['delivery_percent'] = 100*summary['received']/summary['sent']
    st.dataframe(summary.round(3), use_container_width=True, hide_index=True)
    st.caption('Latency statistics cover received replies only; delivery counts include timeouts. '
               'P95 shown is the mean of trial P95 values. One-trial standard deviation is unavailable.')
    for name in view['domain'].unique():
        plot = summary[summary['domain'] == name].set_index('policy')
        st.subheader(name+' — message RTT (ms)')
        first, second = st.columns(2)
        first.caption('Mean RTT — not stacked')
        first.bar_chart(plot[['mean_rtt_ms']])
        second.caption('Mean of trial P95 RTT — not stacked')
        second.bar_chart(plot[['mean_trial_p95_ms']])
    st.download_button('Download controlled results CSV', measurements.to_csv(index=False),
                       file_name='controlled_domain_results.csv', mime='text/csv')
    st.subheader('Which policy performed better — and why?')
    show_insights(view)
    if st.button('Open comparison results popup'):
        results_dialog(view)
    reports = comparison_insights(view)
    st.download_button('Download comparison summary', pd.DataFrame(reports).to_json(orient='records', indent=2),
                       file_name='5g_comparison_summary.json', mime='application/json')
    pending = st.session_state.pop('insight_popup_batch', None)
    if pending is not None:
        results_dialog(measurements[measurements['batch'] == pending])
