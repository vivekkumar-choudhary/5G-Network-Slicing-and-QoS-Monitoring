#!/usr/bin/env bash

set -euo pipefail

OUTPUT="$HOME/fiveg-project/results/repeated_tests.csv"

if [ ! -f "$OUTPUT" ]; then
    echo "timestamp,run,slice,namespace,protocol,throughput_mbps,jitter_ms,packet_loss_percent,retransmits" > "$OUTPUT"
fi


for run in 1 2 3; do
    for item in "ue1,SST1-eMBB" "ue2,SST2-LowLatency"; do
        IFS=',' read -r namespace slice <<< "$item"

        echo "Run $run: testing $slice TCP"

        tcp_json=$(sudo ip netns exec "$namespace" timeout 15 \
            iperf3 -c 10.45.0.1 -P 4 -t 5 -J)

        tcp_rate=$(echo "$tcp_json" | jq -r \
            '(.end.sum_received.bits_per_second // 0) / 1000000')

        retransmits=$(echo "$tcp_json" | jq -r \
            '.end.sum_sent.retransmits // 0')

        echo "$(date -Iseconds),$run,$slice,$namespace,TCP,$tcp_rate,0,0,$retransmits" >> "$OUTPUT"

        echo "Run $run: testing $slice UDP"

        udp_json=$(sudo ip netns exec "$namespace" timeout 15 \
            iperf3 -c 10.45.0.1 -u -b 100M -t 5 -J)

        udp_rate=$(echo "$udp_json" | jq -r \
            '(.end.sum.bits_per_second // .end.sum_received.bits_per_second // 0) / 1000000')

        jitter=$(echo "$udp_json" | jq -r \
            '.end.sum.jitter_ms // 0')

        loss=$(echo "$udp_json" | jq -r \
            '.end.sum.lost_percent // 0')

        echo "$(date -Iseconds),$run,$slice,$namespace,UDP,$udp_rate,$jitter,$loss,0" >> "$OUTPUT"
    done
done

echo "Repeated testing completed."
echo "Results saved to: $OUTPUT"
