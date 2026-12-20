"""Read a frozen source partition and its independent control through DB-API."""
import argparse
from contextlib import closing
import csv
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import re
import sqlite3

COLUMNS = {"orders": ("order_id", "customer_id", "amount_cents"),
           "customers": ("customer_id", "region")}
LIMIT = 1_000_000


def connect(kind, prefix):
    def setting(key):
        return os.environ[f"DS_{prefix}_{key}"]

    if kind == "sqlite":
        uri = Path(setting("PATH")).expanduser().resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True)
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return db
    if kind == "postgres":
        import psycopg
        return psycopg.connect(setting("DSN"), connect_timeout=15,
                               options="-c default_transaction_read_only=on -c default_transaction_isolation=repeatable\\ read -c statement_timeout=120000")
    if kind == "snowflake":
        import snowflake.connector
        return snowflake.connector.connect(
            account=setting("ACCOUNT"), user=setting("USER"), password=setting("PASSWORD"),
            warehouse=setting("WAREHOUSE"), database=setting("DATABASE"),
            schema=setting("SCHEMA"), role=setting("ROLE"), login_timeout=30)
    if kind == "databricks":
        from databricks import sql
        return sql.connect(server_hostname=setting("HOST"), http_path=setting("HTTP_PATH"),
                           access_token=setting("TOKEN"))
    raise ValueError("Unknown database kind")


def select_sql(view, fields):
    # Config selects a projection on a view. No free-form SQL reaches a driver.
    if not isinstance(view, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,2}", view):
        raise ValueError("Expected an unquoted table or view identifier")
    projection = ", ".join(fields)
    return f"SELECT {projection} FROM {view} ORDER BY {projection} LIMIT {LIMIT+1}"


def extract(cursor, view, fields):
    cursor.execute(select_sql(view, fields))
    dest = io.StringIO(newline="")
    writer = csv.writer(dest, lineterminator="\n")
    writer.writerow(fields)
    count = 0
    while rows := cursor.fetchmany(2048):
        count += len(rows)
        if count > LIMIT:
            raise ValueError("Too many records, split the source into smaller partitions")
        writer.writerows(rows)
        if dest.tell() > 100 * 1024**2:
            raise ValueError("CSV exceeds 100 MiB")
    result = dest.getvalue()
    if not count or len(result.encode()) > 100 * 1024**2:
        raise ValueError("Provide 1–1,000,000 rows per view, up to 100 MiB")
    return result


def snapshot(config):
    payload = {"scenario": "custom", "batch_id": config["batch_id"],
               "dataset": config.get("dataset", "orders")}
    if not isinstance(payload["batch_id"], str) or not payload["batch_id"].strip():
        raise ValueError("Supply a stable, nonempty batch_id")
    for side, suffix in (("source", ""), ("reference", "reference_")):
        cfg = config[side]
        if cfg["currency"] not in ("USD", "GBP", "EUR"):
            raise ValueError("Unsupported currency")
        payload[suffix+"currency"] = cfg["currency"]
        with closing(connect(cfg["kind"], side.upper())) as db, closing(db.cursor()) as cursor:
            for table, fields in COLUMNS.items():
                payload[suffix+table] = extract(cursor, cfg[table], fields)
    return payload


def submit(payload, port=8000):
    # No configurable outbound HTTP host. The receiver is the local review service.
    with closing(HTTPConnection("127.0.0.1", port, timeout=600)) as client:
        client.request("POST", "/api/runs", json.dumps(payload, ensure_ascii=False).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"DataSentinel returned HTTP {response.status}. Review input and batch identity.")
        result = json.loads(response.read())
    for run in result["runs"]:
        if (run.get("batch_id"), run.get("dataset")) == (payload["batch_id"], payload["dataset"]):
            return run
    raise ValueError("The local service did not confirm this batch ID")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        payload = snapshot(json.loads(args.config.read_text(encoding="utf8")))
        run = submit(payload, args.port)
    except KeyError as exc:
        raise SystemExit(f"Missing setting {exc}")
    except ModuleNotFoundError as exc:
        raise SystemExit(f"Install the optional connector for {exc.name}")
    except ValueError as exc:
        raise SystemExit(str(exc))
    except Exception as exc:
        raise SystemExit(f"Import failed ({type(exc).__name__}). Check local service, roles, views and database settings.")
    print(json.dumps({k: run[k] for k in ("id", "batch_id", "status", "currency")}))
    if run["status"] not in ("passed", "resolved"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
