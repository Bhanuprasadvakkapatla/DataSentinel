# Customer history by business date

Use this offline adapter for a type-2 dimension before uploading a single day's authoritative customer reference. Select the relevant customer population from a trusted master and retain its complete history. Save UTF-8 CSV as `history.csv`.

```csv
customer_id,region,valid_from,valid_to
A,North,2025-01-01,2026-04-01
A,South,2026-04-01,
B,East,2025-01-01,
```

From the project directory run

```sh
python3 asof.py history.csv 2026-04-01 customers.csv
```

The new file maps A to South and B to East. On March 31, A would map to North. Pair the result with an independent orders reference for that date. The observed customer input must cover the same customer population. Split multi-day orders by the agreed business calendar before validation. The adapter has no timestamp or timezone inference.

Dates use YYYY-MM-DD. The start is inclusive. The end is exclusive, and an empty end means open-ended. The adapter rejects overlaps, internal gaps anywhere in a supplied history, invalid identifiers and regions, and missing coverage for any supplied customer on the requested day. A customer absent from the history entirely can only be detected by checking against the independent orders reference. Existing output files are never replaced. The limits are 1 million historical rows and 100 MiB.
