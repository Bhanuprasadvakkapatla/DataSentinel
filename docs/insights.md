# Historical monitoring and incident investigation

## Compare like batches

Assign a consistent dataset and currency to consecutive imports. Use comparable windows and volumes. A changed partition size, promotion or holiday can cause a valid alert. The profile covers order count, total input amount and average order value. It excludes blocked, open and rejected runs. For resolved runs the verified report supplies the baseline. It compares each new batch with up to 30 recent accepted runs, beginning after five comparable runs. With insufficient history there are no statistical alerts.

For each metric the threshold is the largest of 3.5 × 1.4826 × median absolute deviation, 20% of the absolute median, and 1 unit (one record or one minor currency unit). A deviation exceeding the threshold produces a warning. More than twice the threshold produces a high severity finding. The relative and absolute floors reduce noise on nearly flat series. This simple robust baseline does not adjust for seasonality. Flags are advisory. An authoritative reference extract is needed to detect small omissions reliably.

## Investigate

Open an investigation or request `GET /api/runs/{id}/analysis`. Local rules distinguish original join gaps from discrepancies against reference totals and identify mismatched keys, duplicate matches and unusual metrics. A resolved incident retains its original evidence. No model is required.

To add an AI draft, install a local Ollama model and set `DS_OLLAMA_MODEL` to the exact installed model tag before launching the server. The analyst uses the loopback Ollama generate endpoint on port 11434. Use a local model with cloud features disabled if the aggregates are private. Only counts, monetary aggregates, currency, internal check and metric names, and state flags enter the model prompt. Sample rows, SQL, identifiers and freeform issue text are excluded. The analyst cannot invoke tools, approve a repair or change stored data. Review its draft against the deterministic findings. Unavailable models fall back to those findings. The model call has a 25-second socket timeout.

## Optional outbound alerts

Delivery is disabled by default. Set `DS_SLACK_WEBHOOK` or `DS_TEAMS_WEBHOOK` only when authorized to send operational notifications to the target workspace. Supply a Slack incoming webhook URL or a Teams workflow webhook accepting an Adaptive Card message. Provide URLs as environment secrets, never in repository configuration or client requests. Local configuration permits HTTPS only on the expected service domains. The sender does not follow redirects.

For open, blocked or historically anomalous runs, the payload includes the local numeric run ID, status, row count and number of historical alerts. A delivery error logs only channel and run ID. Delivery is best effort with a four-second socket timeout per endpoint, without retries or a durable notification queue. This is unsuitable for mandatory paging. An offline test suite covers both payload types and the Ollama integration using mock HTTP responses. Run `python3 -m unittest tests.test_insights -v` from the project root.
