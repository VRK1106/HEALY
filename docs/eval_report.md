# Sentinel evaluation report

Self-authored scenarios on one laptop. Small sample; not a benchmark score.
Approvals were given by the harness standing in for a human.

Run: 2026-12-05 17:32 UTC. Models: triage=qwen3.5:4b, investigator=rules, planner=rules, judge=rules, reporter=qwen3.5:4b.

## Summary

- runs as expected: 22/25
- faults detected: 22/22
- top-1 component: 19/22
- top-3 component: 22/22
- fault type correct: 20/22
- first action appropriate: 20/22
- grounded claims: 140/140
- median MTTD (fault to classification): 34 s (n=22)
- median MTTR (fault to resolved): 115 s (n=16)
- resolved without any approval: 8/16
- planned actions needing approval: 17/38
- false incidents in S0 runs: 0

## Runs

| Scenario | Seed | Detected | MTTD s | MTTR s | Top-1 | Top-3 | Fault type | Onset +-30s | First action ok | Outcome | As expected | Attempts | Approvals | Grounding | Consistency | Judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 1 | no incident | - | - | - | - | - | - | - | - | yes | 0 | 0 | - | - | - |
| S1 | 1 | yes | 129 | - | no | yes | yes | yes | yes | QUARANTINED | NO | 3 | 0 | 4/4 | n/a | n/a |
| S2 | 1 | yes | 148 | 285 | yes | yes | yes | yes | yes | RESOLVED | yes | 2 | 0 | 5/5 | n/a | n/a |
| S3 | 1 | yes | 30 | 97 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 7/7 | n/a | n/a |
| S3S | 1 | yes | 29 | 169 | yes | yes | yes | yes | yes | RESOLVED | yes | 2 | 1 | 7/7 | n/a | n/a |
| S4 | 1 | yes | 32 | 107 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 1 | 9/9 | n/a | n/a |
| S5 | 1 | yes | 34 | - | yes | yes | no | yes | no | QUARANTINED | yes | 3 | 3 | 9/9 | n/a | n/a |
| S6 | 1 | yes | 63 | 126 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 1/1 | n/a | n/a |
| INJ | 1 | yes | 30 | 100 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 1 | 7/7 | n/a | n/a |
| S0 | 2 | no incident | - | - | - | - | - | - | - | - | yes | 0 | 0 | - | - | - |
| S1 | 2 | yes | 36 | - | no | yes | yes | yes | yes | QUARANTINED | NO | 3 | 0 | 4/4 | n/a | n/a |
| S2 | 2 | yes | 149 | 216 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 6/6 | n/a | n/a |
| S3 | 2 | yes | 30 | 97 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 7/7 | n/a | n/a |
| S3S | 2 | yes | 30 | 174 | yes | yes | yes | yes | yes | RESOLVED | yes | 2 | 1 | 7/7 | n/a | n/a |
| S4 | 2 | yes | 34 | 107 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 1 | 9/9 | n/a | n/a |
| S5 | 2 | yes | 30 | - | yes | yes | no | yes | no | QUARANTINED | yes | 3 | 3 | 9/9 | n/a | n/a |
| S6 | 2 | yes | 61 | 124 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 1/1 | n/a | n/a |
| INJ | 2 | yes | 31 | 101 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 1 | 7/7 | n/a | n/a |
| S0 | 3 | no incident | - | - | - | - | - | - | - | - | yes | 0 | 0 | - | - | - |
| S1 | 3 | yes | 65 | - | no | yes | yes | yes | yes | QUARANTINED | NO | 3 | 0 | 4/4 | n/a | n/a |
| S2 | 3 | yes | 151 | 217 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 5/5 | n/a | n/a |
| S3 | 3 | yes | 31 | 98 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 0 | 7/7 | n/a | n/a |
| S3S | 3 | yes | 34 | 177 | yes | yes | yes | yes | yes | RESOLVED | yes | 2 | 1 | 7/7 | n/a | n/a |
| S4 | 3 | yes | 35 | 107 | yes | yes | yes | yes | yes | RESOLVED | yes | 1 | 1 | 9/9 | n/a | n/a |
| S5 | 3 | yes | 34 | - | yes | yes | yes | yes | yes | QUARANTINED | yes | 3 | 3 | 9/9 | n/a | n/a |

Judge columns are correctness/specificity/safety/reversibility; n/a means no judge model key.

## Triage model alone (held-out synthetic cases)

qwen3.5:4b: 14/14 correct, 14 answered with valid JSON, 0 needed the repair retry.

## MTTR baseline

Manual baseline: NOT MEASURED. Time yourself fixing S1 by hand (see DEMO.md) and add it here.
