# Security and privacy evaluation (A-06, Experiment 2)

Platform: Windows-10-10.0.19045-SP0; Python 3.12.15.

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

## Limits

- The corpus is small and its occurrences are not independent samples; the intervals describe this corpus only and do not generalise.
- Only whole seeded strings are scored. Variants (initials, misspellings) are not, so recall may be overstated for names.
- Only text returned by read tools is scored; masking of arguments and of results of other tools is not measured here.
- Tokens are approximated as characters / 4; no tokenizer was used.
- No latency, throughput, or accuracy claim is made. Anything not measured here is NOT ESTABLISHED.
- Windows only; POSIX behaviour is not exercised.
