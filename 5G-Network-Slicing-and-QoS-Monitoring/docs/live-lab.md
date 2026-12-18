# Live dashboard on an existing lab VM

Use a dedicated disposable Ubuntu lab VM. These scripts change network interfaces and queue settings and can stop lab processes. Keep the dashboard private. The included launcher binds Streamlit to localhost.

1. Use an existing Open5GS installation in ~/open5gs/install and UERANSIM in ~/UERANSIM with a configured gNB, two provisioned test UEs, MongoDB, iproute2, iperf3 and jq. Provide your own subscriber credentials. The repository omits private configurations, captures and database backups.
2. Place the repository at /home/ubuntu/fiveg-project under the ubuntu user. Keep this path for the archived evidence links. Back up the original results before new runs.
3. From that directory run `python3 -m venv venv`, then `venv/bin/python -m pip install -r requirements.txt`. Create the runtime folders with `mkdir -p logs captures`. Use `chmod +x scripts/*.sh` if ZIP extraction dropped executable permissions.
4. On a running lab, use `bash scripts/fiveg_health_check.sh` to check the core, gNB, UE namespaces, connectivity and policies. The script expects noninteractive sudo for namespace checks.
5. Controlled runs additionally require a reachable appserver namespace with app-peer at 192.0.2.2, iperf3 listening there, and app-link with HTB class 1:10 set to 10 Mbps rate and ceiling. The supplied lab controller does not provision this extra topology. Both UE namespaces must reach the server. The dashboard needs permission to enter namespaces and manage traffic control.
6. Launch locally with `venv/bin/python -m streamlit run dashboard/app.py --server.address 127.0.0.1`. Open http://127.0.0.1:8501 inside the VM or use a private tunnel. Running controlled tests changes the queue and leaves it in priority mode.

The offline analysis is independent of live networking. The live environment and package versions are not bundled.
