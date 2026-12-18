![5G network slicing and QoS monitoring by Vivek Kumar Choudhary](assets/network.png)

# 5G Network Slicing and QoS Monitoring

[Explore the dashboard code](dashboard/app.py) · [View the measurements](results/controlled_domain_results.csv) · [Set up the live lab](docs/live-lab.md) · [LinkedIn](https://www.linkedin.com/in/choudhary1997/)

**Can small messages get through when video fills the link?** I used Open5GS and UERANSIM to send two traffic streams through a shared 10 Mbps link. With a first-in, first-out queue (FIFO), only 55.52% of the synthetic healthcare messages received replies. Giving those messages priority raised delivery to **100%** and reduced mean round-trip time from **114.65 ms to 4.51 ms** across five runs per policy.

![Comparison of FIFO and priority scheduling for healthcare and smart factory messages. Exact values follow.](assets/comparison.png)

<details>
<summary>View the exact results and measurement method</summary>

### November 30 repeated experiment

Batch `15369aa1f7b3` has five runs per condition. Delivery is total replies divided by total messages sent. RTT is the average of the five trial means for received replies.

| Workload | FIFO delivery | Priority delivery | FIFO RTT | Priority RTT |
|---|---:|---:|---:|---:|
| Healthcare | 55.52% | 100.00% | 114.65 ms | 4.51 ms |
| Smart factory | 51.08% | 99.96% | 115.18 ms | 4.84 ms |

The December 8 batch `3570248f30dd` adds one run per condition. Both priority runs delivered all messages. The comparison measures queue scheduling on an emulated link. It cannot establish the effect of slice selection alone or predict performance on a physical radio network. Prioritizing messages can reduce bandwidth available to video.

</details>

## Reproduce the results in seconds

From the repository root, run the following command with Python 3.10 or later. The analysis runs offline using the standard library.

```bash
python3 summarize.py
```

The [analysis script](summarize.py) checks each trial’s workload and policy against its JSON record, then prints delivery, mean RTT and the average of trial-level 95th percentile RTTs for all five batches.

## What the lab measures

| Simulated workload | Message size | Send interval | Competing video load |
|---|---:|---:|---:|
| Patient monitoring | 128 bytes | 100 ms | 20 Mbps |
| Machine control | 64 bytes | 20 ms | 40 Mbps |

UE1 sends video-like UDP traffic. UE2 sends short messages and waits for replies from an echo server. The dashboard compares FIFO against a Linux traffic control policy that gives UDP port 9999 priority. It also tracks TCP and UDP benchmarks for the two slice profiles.

## Controlled test path

```mermaid
flowchart TD
    A["UE1 · iperf3 video load"] --> C["UERANSIM gNB"]
    B["UE2 · synthetic messages"] --> C
    C --> D["Open5GS UPF"]
    D --> E["app-link · 10 Mbps"]
    E --> F["appserver · 192.0.2.2"]
    F --> G["UDP echo · port 9999"]
    F --> H["iperf3 · port 5201"]
```

## Explore the project

| Component | What to look for |
|---|---|
| [Streamlit dashboard](dashboard/app.py) | Live monitoring, repeated benchmarks and queue comparisons |
| [Lab controller](scripts/fiveg_lab_control.sh) | Open5GS processes, simulated devices and network namespaces |
| [Infrastructure health check](scripts/fiveg_health_check.sh) | Connectivity and policy checks · [September checkpoint](results/final_health_check_20260912_154803.txt) |
| [Benchmark runner](scripts/run_repeated_tests.sh) | [12 repeated TCP and UDP runs](results/repeated_tests.csv) |
| [Controlled evidence](results/controlled_evidence/) | 30 trial records with queue statistics and iperf3 output |
| [Live lab guide](docs/live-lab.md) | Existing VM prerequisites, launch commands and limitations |

<details>
<summary>Data quality and historical files</summary>


- `dashboard/app.py` contains the November receiver fix, interactive benchmarks, exploratory workloads and controlled tests. The controlled view reads receiver data from iperf3 evidence.
- `results/controlled_domain_results.csv` includes 30 trials. This publication copy recalculates video rate and loss from receiver evidence using the dashboard parser. Four older trials lack receiver summaries and have blank video fields. Message RTT and delivery remain available.
- `results/controlled_evidence/` contains 30 JSON records and five initial queue snapshots. Session cookies have been removed.
- `results/domain_experiments.csv` contains 16 exploratory runs through the local gateway. Keep them separate from controlled shared-link comparisons. Treat historical background rates as unverified.
- `results/benchmarks.csv` and `results/repeated_tests.csv` contain 23 individual and 12 repeated benchmark records respectively.
- `scripts/` contains lab control, repeated tests and the infrastructure health check. The saved 14/14 health report is from September 12, not a current status check.

</details>

---

**Vivek Kumar Choudhary** · MS in Telecommunication Networks · Northeastern University
