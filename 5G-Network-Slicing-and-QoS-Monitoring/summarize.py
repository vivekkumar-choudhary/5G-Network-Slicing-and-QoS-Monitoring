"""Offline analysis of the controlled experiments. Python standard library only."""
import csv
import json
from pathlib import Path
from collections import defaultdict
from statistics import mean

root = Path(__file__).resolve().parent / 'results'
groups = defaultdict(list)
with (root / 'controlled_domain_results.csv').open() as f:
    for row in csv.DictReader(f):
        evidence = root / 'controlled_evidence' / row['batch'] / Path(row['evidence_file']).name
        data = json.loads(evidence.read_text())
        if data['domain'] != row['domain'] or data['mode'] != row['policy']:
            raise ValueError(f'Inconsistent evidence in {evidence}')
        groups[row['batch'], row['domain'], row['policy']].append(row)

print('Batch         Domain         Policy    Runs   Delivery   Mean RTT   Avg trial p95')
for (batch, domain, policy), rows in sorted(groups.items()):
    delivery = 100 * sum(int(r['received']) for r in rows) / sum(int(r['sent']) for r in rows)
    avg = mean(float(r['mean_rtt_ms']) for r in rows)
    p95 = mean(float(r['p95_rtt_ms']) for r in rows)
    print(f'{batch}  {domain:14} {policy:9} {len(rows):3} {delivery:9.2f}% {avg:8.2f} ms {p95:10.2f} ms')
