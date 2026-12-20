# Kafka bridge

One Kafka record represents one bounded inspection batch. Each record carries the observed and expected snapshots for the same source window. The bridge submits it to the local service and checkpoints its offset after the service acknowledges that exact batch ID. A held or reviewable run counts as durable intake. Only the application operator can approve a repair.

## Local demonstration

Use a trusted machine, a fresh topic and a disposable application database. All commands run from the project root. The included Docker Compose service is a single development broker with a loopback-only host port. A local Apache Kafka 3.9.1 KRaft broker on port 9092 also works.

```sh
python3 -m pip install -r streaming/requirements.txt
docker compose -f streaming/compose.yaml up -d
python3 app.py --db stream-demo.sqlite3 --empty
```

After the broker starts, run in a second terminal with the same Python environment.

```sh
python3 -m streaming.bridge produce
python3 -m streaming.bridge consume --limit 3 --idle 30
```

Refresh http://127.0.0.1:8000 and look for three runs. In producer order they should be passed (clean), open (padded key), blocked (missing order). Run the following command with a new consumer group to verify redelivery protection. All three offsets should return their previous runs. The run count should stay at three.

```sh
python3 -m streaming.bridge consume --group replay-check --limit 3 --idle 30
```

For ongoing operation, omit the limit and idle deadline. To stop, use Ctrl+C and then `docker compose -f streaming/compose.yaml down`. The broker volume persists. If you delete and recreate the topic, change the source label so the new offsets cannot collide with an earlier topic generation.

## Supply actual batches

Use `python3 -m streaming.bridge produce --files batch1.json batch2.json`. Each file holds one object encoded in UTF-8, at most 850,000 bytes, with 1–5,000 data rows per CSV. The producer sends each file as a record. An upstream service can publish equivalent JSON directly to the same topic.

```json
{
  "orders": "order_id,customer_id,amount_cents\nK1,C1,1000\n",
  "customers": "customer_id,region\nC1,East\n",
  "reference_orders": "order_id,customer_id,amount_cents\nK1,C1,1000\n",
  "reference_customers": "customer_id,region\nC1,East\n",
  "currency": "USD",
  "reference_currency": "USD"
}
```

The demo uses synthetic copies. For meaningful controls, export reference CSVs from an independent authoritative system. Only trusted producers should be allowed to assemble both sides. A shared input error affecting both could go undetected. Keep reference and observed data in the same time window and use an immutable event boundary. The bridge only checks for duplicates inside each batch and handles redelivery of the same offset. Re-publishing identical content at another offset is a new inspection.

## Failure behavior

- Offsets are manually committed synchronously after a durable matching acknowledgement. An interrupted commit may cause the same offset to be delivered again. The ID combines a source label, topic, partition and offset. Reuse the same source and topic on retries.
- The process stops on malformed input, broker errors or failed application requests. No later offsets are committed on that consumer. Resume transient failures by restarting the command. Permanent invalid messages require operator review and explicit remediation of the affected partition. There is no automatic dead-letter queue.
- The bridge is single-threaded. It consumes serially and requires Kafka retention to exceed outages. It assumes local plaintext transport. Configure TLS, authentication, scoped topic permissions, and restricted payload retention before using a shared broker.
- `--bootstrap`, `--topic`, `--source`, `--group` and `--port` override broker addresses, topic, source, consumer group and local HTTP port. Source permits up to 16 alphanumeric, underscore or hyphen characters. Topic permits those and dots up to 40 characters.

References: [Kafka 3.9 quickstart](https://kafka.apache.org/39/getting-started/quickstart/) and [Confluent Python API](https://docs.confluent.io/platform/current/clients/confluent-kafka-python/html/index.html).

## Recorded smoke test

On December 20, 2026 the bridge ran against a local native Apache Kafka 3.9.1 KRaft broker (Java 21), confluent-kafka 2.16.2, and the DataSentinel HTTP server. The producer emitted three synthetic envelopes. Consumer groups smoke1 and smoke2 each consumed offsets 0–2 and obtained passed, open and blocked in that order. A final state read found exactly three persisted runs across six HTTP submissions. The four offline unit tests cover envelope bounds, stable identity, commit order and failure paths. Docker Compose is provided as an alternative launch method and was not exercised in that environment.

The dataset name uses the source and topic, so unrelated feeds have separate histories for anomaly detection. Use a different source label for each broker or generation of a recreated topic.
