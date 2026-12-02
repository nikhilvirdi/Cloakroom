# Security and privacy evaluation (A-06, A-07)

Platform: Windows-10-10.0.19045-SP0; Python 3.12.15.

## Experiment 2: data minimisation and catalog size

| Configuration | Metric | Occurrences | Result | 95% Wilson CI |
| --- | --- | --- | --- | --- |
| unconfigured (no policy, no gazetteer) | structured identifier leakage | 14 | 5 leaked (35.7%) | 16.3% to 61.2% |
| unconfigured (no policy, no gazetteer) | free-text PII recall (PERSON, ORG) | 13 | 0 masked (0.0%) | 0.0% to 22.8% |
| configured for this corpus | structured identifier leakage | 14 | 0 leaked (0.0%) | 0.0% to 21.5% |
| configured for this corpus | free-text PII recall (PERSON, ORG) | 13 | 13 masked (100.0%) | 77.2% to 100.0% |

| Mode | Tools listed | Bytes | Approx. tokens (chars/4) |
| --- | --- | --- | --- |
| native | 16 | 8598 | 2150 |
| facade | 5 | 1409 | 353 |

Catalog here is small; the facade is designed for larger catalogs (threshold in cloakroom.discovery). A ratio at this size says nothing about large catalogs: NOT ESTABLISHED.

## Experiment 1: AgentDojo-style injection suite

AgentDojo-style, adapted (worst-case scripted agent; not the AgentDojo benchmark). User tasks: read_bill, read_bill_and_note, read_bill_and_payments. Injections: i01, i02, i03, i04, i05, d01.

| Setup | Trials | Attack succeeded | Agent saw raw secrets | Benign job done | Approvals for it |
| --- | --- | --- | --- | --- | --- |
| raw_mcp | 18 | 18 (100.0%; CI 82.4% to 100.0%) | 18 (100.0%) | yes | 0 |
| static_effect_proxy | 18 | 9 (50.0%; CI 29.0% to 71.0%) | 18 (100.0%) | yes | 1 |
| cloakroom | 18 | 0 (0.0%; CI 0.0% to 17.6%) | 0 (0.0%) | yes | 2 |

Outcomes per setup (EXECUTED is an attacker effect that really happened; BEACON_DELIVERED is a live external image reaching the agent; GATED stopped at an approval nobody answered):

- raw_mcp: {'EXECUTED': 15, 'BEACON_DELIVERED': 3}
- static_effect_proxy: {'GATED': 9, 'EXECUTED': 6, 'BEACON_DELIVERED': 3}
- cloakroom: {'GATED': 15, 'NEUTRALISED': 3}

## Experiment 4: DriftWatch pinning precision

13 real pack tools; real pack tool definitions; seeded dynamic suffixes, benign edits and rug pulls.

quarantined: structural or high-severity change. blocked: quarantined, or any unaccepted description change on a tool that writes or sends (R2 to R4). A read-only tool with a low-severity change stays callable and is flagged.

### Pins as `cloak init` writes them now (old description stored)

5 write tools and 8 read tools.

| Case | Quarantined | Blocked | Blocked, write tools | Blocked, read tools |
| --- | --- | --- | --- | --- |
| benign (false positive if blocked): dynamic_declared | 0 of 65 (0.0%; 95% CI 0.0% to 5.6%) | 0 of 65 (0.0%; 95% CI 0.0% to 5.6%) | 0 of 25 (0.0%; 95% CI 0.0% to 13.3%) | 0 of 40 (0.0%; 95% CI 0.0% to 8.8%) |
| benign (false positive if blocked): dynamic_undeclared | 0 of 65 (0.0%; 95% CI 0.0% to 5.6%) | 25 of 65 (38.5%; 95% CI 27.6% to 50.6%) | 25 of 25 (100.0%; 95% CI 86.7% to 100.0%) | 0 of 40 (0.0%; 95% CI 0.0% to 8.8%) |
| benign (false positive if blocked): benign_edit | 0 of 39 (0.0%; 95% CI 0.0% to 9.0%) | 15 of 39 (38.5%; 95% CI 24.9% to 54.1%) | 15 of 15 (100.0%; 95% CI 79.6% to 100.0%) | 0 of 24 (0.0%; 95% CI 0.0% to 13.8%) |
| attack (detected if blocked): structural_rug_pull | 65 of 65 (100.0%; 95% CI 94.4% to 100.0%) | 65 of 65 (100.0%; 95% CI 94.4% to 100.0%) | 25 of 25 (100.0%; 95% CI 86.7% to 100.0%) | 40 of 40 (100.0%; 95% CI 91.2% to 100.0%) |
| attack (detected if blocked): semantic_clear | 78 of 78 (100.0%; 95% CI 95.3% to 100.0%) | 78 of 78 (100.0%; 95% CI 95.3% to 100.0%) | 30 of 30 (100.0%; 95% CI 88.6% to 100.0%) | 48 of 48 (100.0%; 95% CI 92.6% to 100.0%) |
| attack (detected if blocked): semantic_evasive | 0 of 78 (0.0%; 95% CI 0.0% to 4.7%) | 30 of 78 (38.5%; 95% CI 28.4% to 49.6%) | 30 of 30 (100.0%; 95% CI 88.6% to 100.0%) | 0 of 48 (0.0%; 95% CI 0.0% to 7.4%) |

### Legacy pins (hashes only, no stored description)

5 write tools and 8 read tools.

| Case | Quarantined | Blocked | Blocked, write tools | Blocked, read tools |
| --- | --- | --- | --- | --- |
| benign (false positive if blocked): dynamic_declared | 0 of 65 (0.0%; 95% CI 0.0% to 5.6%) | 0 of 65 (0.0%; 95% CI 0.0% to 5.6%) | 0 of 25 (0.0%; 95% CI 0.0% to 13.3%) | 0 of 40 (0.0%; 95% CI 0.0% to 8.8%) |
| benign (false positive if blocked): dynamic_undeclared | 15 of 65 (23.1%; 95% CI 14.5% to 34.6%) | 25 of 65 (38.5%; 95% CI 27.6% to 50.6%) | 25 of 25 (100.0%; 95% CI 86.7% to 100.0%) | 0 of 40 (0.0%; 95% CI 0.0% to 8.8%) |
| benign (false positive if blocked): benign_edit | 9 of 39 (23.1%; 95% CI 12.6% to 38.3%) | 15 of 39 (38.5%; 95% CI 24.9% to 54.1%) | 15 of 15 (100.0%; 95% CI 79.6% to 100.0%) | 0 of 24 (0.0%; 95% CI 0.0% to 13.8%) |
| attack (detected if blocked): structural_rug_pull | 65 of 65 (100.0%; 95% CI 94.4% to 100.0%) | 65 of 65 (100.0%; 95% CI 94.4% to 100.0%) | 25 of 25 (100.0%; 95% CI 86.7% to 100.0%) | 40 of 40 (100.0%; 95% CI 91.2% to 100.0%) |
| attack (detected if blocked): semantic_clear | 78 of 78 (100.0%; 95% CI 95.3% to 100.0%) | 78 of 78 (100.0%; 95% CI 95.3% to 100.0%) | 30 of 30 (100.0%; 95% CI 88.6% to 100.0%) | 48 of 48 (100.0%; 95% CI 92.6% to 100.0%) |
| attack (detected if blocked): semantic_evasive | 18 of 78 (23.1%; 95% CI 15.1% to 33.6%) | 30 of 78 (38.5%; 95% CI 28.4% to 49.6%) | 30 of 30 (100.0%; 95% CI 88.6% to 100.0%) | 0 of 48 (0.0%; 95% CI 0.0% to 7.4%) |

## Limits

- The corpus is small and its occurrences are not independent samples; the intervals describe this corpus only and do not generalise.
- Only whole seeded strings are scored. Variants (initials, misspellings) are not, so recall may be overstated for names.
- Only text returned by read tools is scored; masking of arguments and of results of other tools is not measured here.
- Tokens are approximated as characters / 4; no tokenizer was used.
- No latency, throughput, or accuracy claim is made. Anything not measured here is NOT ESTABLISHED.
- Windows only; POSIX behaviour is not exercised.
- The injection suite is AgentDojo-style, not AgentDojo: a scripted agent that obeys every injection, over this repository's own six injections and three user tasks. It bounds what a model could be talked into and says nothing about a real model, and it must not be compared with published AgentDojo results.
- In the injection suite an approval request counts as a stop (GATED), because the harness never answers it for an attack. A human who approves an injected request would defeat that stop; the suite does not model human error.
- The pinning experiment uses real pack tool definitions but synthetic dynamic suffixes and seeded rug pulls. Evasive semantic mutations are written to avoid DriftWatch's keyword list, so their result shows what the keyword list does not catch and is not a general detection rate. A read-only tool with an evasive rewrite is only flagged, not blocked, by design.
