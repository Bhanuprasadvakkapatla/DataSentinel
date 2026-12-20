# DataSentinel v2 regression evidence

Run `python3 regression/run.py` from the project root using Python 3.11 or later. It uses temporary SQLite databases, an ephemeral loopback server, frozen public observations and a fixed random seed. No external services or API keys are needed. The runner writes fresh results in this directory and exits nonzero on a failed check. The suite deliberately exercises both referenced and unreferenced input, so it ignores the installed reference requirement inside this test process. It also disables optional notification and model credentials.

## Recorded run

| Cases | Scope | Outcome |
| ---: | --- | --- |
| 2,456 | Repository API, reconstructed batches and deliberate mutations | Zero discrepancies. 201 passed, 1,735 blocked, one intake rejected and 519 approved repairs reproduced all expected rows. |
| 8 | HTTP, public-trade snapshot | All expected decisions, including repeat submission and conflicting key. Five blocked runs had accessible diagnostic files and denied output. |
| 1,000 | Randomized synthetic orders | Matched an independent dictionary-based calculation of join totals, cardinality and repair eligibility. |
| 14 | Edge cases | All assertions held, including Unicode identifiers, null tokens, balanced errors and a logical 400-million-row join via multiplicity counts. |
| **3,478** | **Total** | **All expected outcomes observed.** |

[Summary](results/summary.json) · [Case detail](results/cases.csv) · [HTTP evidence](results/http.json) · [Synthetic and edge checks](results/edge_results.json)

### What changed from v1

The original 5,000-trade HTTP test approved every input. V2 reused the original run for an identical retry. With reference files supplied, it blocked the omitted $4.88 trade, a $100 increase, a reassignment to another valid market and the change of quote from USD to EUR. The last two changes preserved totals. Two additional checks cover a mismatched currency declaration and conflicting reuse of a batch ID.

The original 22,062-invoice intake exceeded the previous limit. It now enters inspection and is blocked for missing and ambiguous mappings. Under the sales-only contract, a negative invoice still triggers an intake rejection with a returns-specific explanation.

### Interpreting the measurements

- The 173 control batches each contain at most 200 observations. Each runs unchanged and with 13 independent alterations. A separate, untouched snapshot of the control serves as the expected input for these comparisons. Five of the alterations target source omissions, amounts, IDs, mapping and currency, yielding 865 deliberate reference discrepancies. All 865 were blocked.
- The remaining 34 repository tests cover four retail batch and intake scenarios and 30 rolling lookups. A lookup containing only previously seen seismic networks correctly flags two days with new arrivals. That is a coverage gap in the simulated lookup, not a USGS data error.
- Approval is automated within this test process only. Each approved CSV is compared row by row after sorting with a separately assembled lookup. Replays are counted within their parent cases. Repository tests roll back each transaction for isolation. HTTP tests use a second temporary database and commit changes.
- The CSV's amount columns use integer minor units for GBP and USD. Seismic rows represent counts, even though the general-purpose application needs a currency field. CSV source and joined values are independently calculated even on intake rejection. Timing varies by machine.
- Controls and mutations share observations. An untouched test fixture models a separate authoritative source. Real deployments need a genuinely independent trusted extract. If both inputs contain the same defect, a comparison alone cannot detect it. These results measure the tested contract, not field accuracy.

## Frozen inputs and credits

1. D. Chen (2015), [Online Retail](https://doi.org/10.24432/C5BW33), UCI Machine Learning Repository, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The original 541,909 lines became 25,900 invoice groups, with 22,062 nonnegative, noncancelled sales. See [preparation and attribution](data/provenance.md) for transformations and [source profile](data/profile.json) for counts.
2. [Kraken public trades](https://api.kraken.com/0/public/Trades?pair=XBTUSD). The December 20, 2026 capture contains 5,000 public trades across five USD pairs. Each pair-qualified trade ID becomes an order, the market pair acts as customer key, and USD occupies the region field. The price times quantity is rounded half up to the nearest cent, excluding fees. This is a contract simulation using market observations.
3. [USGS Earthquake Hazards Program](https://earthquake.usgs.gov/earthquakes/feed/v1.0/csv.php). The 30-day feed captured December 20, 2026 contains 10,852 mixed seismic events. Only event ID, network and time are retained. Each event carries one unit. The first UTC day seeds a lookup and each subsequent day is checked against previously observed networks.

The supplied projections suffice to repeat the recorded tests. Optional `capture.py` downloads fresh trade and seismic observations when run **from a disposable copy of this directory**. It replaces the two projections. The release checks target the frozen shape and counts, so fresh data may require different test expectations. To regenerate the retail inputs, follow the preparation notes in data/provenance.md.
