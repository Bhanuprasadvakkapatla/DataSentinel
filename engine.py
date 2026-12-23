"""Deterministic investigation and replay for a single orders → customers contract.

All candidate changes are projections inside a disposable database. The caller
owns the approval transaction and the persisted, immutable CSV snapshots.
"""
import csv
import io
import re
import sqlite3
import unicodedata
from contextlib import closing

LIMIT = 1_000_000
MAX_BYTES = 100 * 1024 * 1024
SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€"}
MAX_CENTS = 200_000_000
ORDERS = ("order_id", "customer_id", "amount_cents")
CUSTOMERS = ("customer_id", "region")
ALIAS = ("order_id", "customer_id", "total_cents")
LINEAGE = [
    dict(source="Orders", target="Enriched orders", columns="order_id, customer_id, amount_cents"),
    dict(source="Customers", target="Enriched orders", columns="customer_id, region"),
    dict(source="Enriched orders", target="Regional revenue", columns="region, SUM(amount_cents)"),
    dict(source="Regional revenue", target="Revenue dashboard", columns="region, revenue_cents"),
]


def _csv(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue()


def demo(scenario):
    if scenario not in ("clean", "whitespace", "duplicate", "missing", "schema", "spike", "balanced"):
        raise ValueError("Unknown scenario.")
    customers = [(f"C{i:03}", region) for i, region in enumerate(
        ("North", "East", "South", "West", "Central", "Pacific"), 1)]
    orders = []
    for i in range(12):
        customer = customers[i % len(customers)][0]
        if scenario == "whitespace" and i >= 8:
            customer += " "
        amount = 300_000_000 if scenario == "spike" and i == 0 else 100_000_000
        orders.append((f"ORD-{i+1:03}", customer, amount))
    if scenario == "balanced":
        # Two North orders join twice and two East orders vanish. Totals still match.
        customers[1] = customers[0]
    if scenario == "duplicate":
        customers.append(customers[0])
    if scenario == "missing":
        customers.pop()
    return _csv(ALIAS if scenario == "schema" else ORDERS, orders), _csv(CUSTOMERS, customers)


def valid_field(value):
    """Reject ambiguous spellings without silently combining distinct records."""
    return bool(value and value == value.strip() and value.casefold() != "null"
                and unicodedata.is_normalized("NFC", value))


def _stream(text, fields):
    """Validate headers immediately and rows lazily during the SQL import."""
    label = "Orders" if fields == ORDERS else "Customers"
    if not isinstance(text, str) or len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError(f"{label} must be UTF-8 CSV text up to 100 MiB.")
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        header = next(reader, [])
    except csv.Error as exc:
        raise ValueError(f"Malformed {label} CSV header.") from exc
    alias = fields == ORDERS and sorted(header) == sorted(ALIAS)
    expected = ALIAS if alias else fields
    if sorted(header) != sorted(expected):
        raise ValueError(f"{label} headers must be {','.join(fields)}.")
    positions = [header.index(field) for field in expected]
    already_ordered = tuple(header) == expected

    def rows():
        count = 0
        try:
            for record in reader:
                if not record:
                    continue
                count += 1
                if count > LIMIT:
                    raise ValueError(f"{label} exceeds {LIMIT:,} rows.")
                if len(record) != len(fields):
                    raise ValueError(f"{label} line {reader.line_num} has the wrong field count.")
                row = record if already_ordered else [record[i] for i in positions]
                # Only the first two cells are textual for either dataset.
                for i in (0, 1):
                    cell = row[i]
                    if (len(cell) > 100 or not cell.isprintable() or
                            cell.lstrip().startswith(("=", "+", "-", "@"))):
                        raise ValueError(f"{label} line {reader.line_num} contains an unsafe or long field.")
                if fields == ORDERS:
                    amount = row[2]
                    if not (1 <= len(amount) <= 10 and amount.isascii() and amount.isdigit()):
                        if re.fullmatch(r"-[0-9]+", amount):
                            raise ValueError(f"Orders line {reader.line_num} contains a negative amount. "
                                             "Separate returns and refunds from this sales-only contract.")
                        raise ValueError(f"Orders line {reader.line_num} needs 1–10 digits in minor units.")
                    row[2] = int(amount)
                yield row
        except csv.Error as exc:
            raise ValueError(f"Malformed {label} CSV near line {reader.line_num}.") from exc
        if not count:
            raise ValueError(f"{label} needs at least one data row.")

    return rows(), alias


def _parse(text, fields):
    rows, alias = _stream(text, fields)
    return list(rows), alias


def _load(db, orders, customers):
    facts, alias = _stream(orders, ORDERS)
    amount = "total_cents" if alias else "amount_cents"
    db.execute(f"CREATE TABLE raw_orders(order_id TEXT, customer_id TEXT, {amount} INTEGER)")
    db.execute("CREATE TABLE raw_customers(customer_id TEXT, region TEXT)")
    db.executemany("INSERT INTO raw_orders VALUES (?,?,?)", facts)
    dims, _ = _stream(customers, CUSTOMERS)
    db.executemany("INSERT INTO raw_customers VALUES (?,?)", dims)
    return alias


def _projection(alias, trim=False, dedup=False):
    key = "TRIM(customer_id) AS customer_id" if trim else "customer_id"
    amount = "total_cents AS amount_cents" if alias else "amount_cents"
    distinct = "DISTINCT " if dedup else ""
    return f"""CREATE VIEW orders AS
SELECT order_id, {key}, {amount}
FROM raw_orders;

CREATE VIEW customers AS
SELECT {distinct}customer_id, region
FROM raw_customers;

CREATE VIEW enriched AS
SELECT o.order_id, o.customer_id, o.amount_cents, c.region
FROM orders o JOIN customers c ON o.customer_id = c.customer_id;"""


def _measure(db, sql, alias, currency):
    db.executescript("DROP VIEW IF EXISTS enriched; DROP VIEW IF EXISTS orders;"
                     "DROP VIEW IF EXISTS customers;" + sql)
    limit = SYMBOLS[currency] + "2M"
    # Sorted scans avoid retaining all rows or all distinct IDs in Python.
    duplicate_keys = invalid_dims = 0
    dim_samples = []
    previous = None
    for key, region in db.execute("SELECT customer_id, region FROM customers ORDER BY customer_id, region"):
        invalid = not valid_field(key) or not valid_field(region)
        invalid_dims += invalid
        duplicate = key == previous
        duplicate_keys += duplicate
        if (duplicate or invalid) and len(dim_samples) < 8:
            reason = "Repeated customer ID" if duplicate else "Invalid customer ID or region"
            dim_samples.append(dict(order_id="—", customer_id=key, issue=reason))
        previous = key

    # Pre-aggregated multiplicity catches balanced omissions and duplicates
    # without materializing the potentially quadratic join on untrusted keys.
    rows = db.execute("""
        WITH cardinalities AS (
            SELECT customer_id, COUNT(*) n FROM customers GROUP BY customer_id
        )
        SELECT order_id, customer_id, amount_cents, COALESCE(n,0)
        FROM orders LEFT JOIN cardinalities USING(customer_id)
        ORDER BY order_id, customer_id, amount_cents
    """)
    n = duplicate_orders = missing = fanout = invalid_orders = padded = spikes = 0
    source = joined = count = omitted = extra = 0
    samples = []
    previous = None
    for oid, key, amount, matches in rows:
        n += 1
        repeat = oid == previous
        previous = oid
        stripped = key.strip(" ")
        invalid = not valid_field(oid) or not valid_field(stripped)
        duplicate_orders += repeat
        invalid_orders += invalid
        missing += matches == 0
        fanout += matches > 1
        padded += key != stripped
        spikes += amount > MAX_CENTS
        source += amount
        joined += amount * matches
        count += matches
        if matches == 0:
            omitted += amount
        elif matches > 1:
            extra += amount * (matches - 1)
        if len(samples) < 8:
            issues = []
            if invalid:
                issues.append("Blank, NULL, padded or non-NFC identifier")
            if repeat:
                issues.append("Repeated order ID")
            if key != stripped:
                issues.append("Padded key")
            if matches != 1:
                issues.append(f"{matches} customer matches")
            if amount > MAX_CENTS:
                issues.append(f"Above {limit} limit")
            if issues:
                samples.append(dict(order_id=oid, customer_id=key, issue=", ".join(issues)))
    if max(source, joined) > 2**53 - 1:
        raise ValueError("Source or join total exceeds the dashboard's exact integer range.")
    if dim_samples:
        samples = samples[:max(6, 8-len(dim_samples))]
        samples.extend(dim_samples[:8-len(samples)])
    reasons = []
    checks = []

    def check(name, actual, expected, message):
        passed = actual == expected
        checks.append(dict(name=name, passed=passed, actual=str(actual), expected=str(expected)))
        if not passed and message:
            reasons.append(message)

    check("Schema", "total_cents" if alias else "amount_cents", "amount_cents",
          "Orders provides total_cents instead of amount_cents. Totals use the recognized alias.")
    check("Incomplete orders", invalid_orders, 0, f"Orders with blank, NULL, padded or non-NFC identifiers: {invalid_orders}.")
    check("Invalid customers", invalid_dims, 0,
          f"Customer records with blank, NULL, padded or non-NFC fields: {invalid_dims}.")
    check("Duplicate order IDs", duplicate_orders, 0, f"Extra rows with repeated order IDs: {duplicate_orders}.")
    check("Duplicate customer IDs", duplicate_keys, 0, f"Extra rows with repeated customer IDs: {duplicate_keys}.")
    check("Padded order keys", padded, 0, f"Customer IDs have outer spaces on {padded} order{'s' if padded != 1 else ''}.")
    check("Unmatched orders", missing, 0, f"Orders without a matching customer: {missing}.")
    check("Multiple matches", fanout, 0, f"Orders matching multiple customer rows: {fanout}.")
    check(f"Orders above {limit}", spikes, 0, f"Orders above the {limit} contract limit: {spikes}.")
    check("Joined rows", count, n, "")
    check("Revenue (pence)" if currency == "GBP" else "Revenue (cents)", joined, source, "")

    report = dict(source_cents=source, joined_cents=joined, source_rows=n,
                  joined_rows=count, checks=checks, samples=samples)
    return report, reasons, bool(padded), bool(duplicate_keys), dict(
        omitted_cents=omitted, extra_cents=extra, unmatched=missing, repeated=fanout
    )


def _run(orders, customers, repair, currency, export):
    if not isinstance(currency, str) or currency not in SYMBOLS:
        raise ValueError("Choose USD, GBP or EUR.")
    with closing(sqlite3.connect(":memory:")) as db:
        alias = _load(db, orders, customers)
        base_sql = _projection(alias)
        before, reasons, padded, duplicates, impact = _measure(db, base_sql, alias, currency)
        result = dict(join_impact=impact, before=before, preview=None, cause=" ".join(reasons) or "All checks passed.",
                      plan="No repair required.", sql=base_sql, lineage=[dict(edge) for edge in LINEAGE])
        if alias:
            result["lineage"][0]["columns"] = "order_id, customer_id, total_cents → amount_cents"
        if reasons and repair:
            changes = []
            if alias:
                changes.append("Map total_cents to amount_cents.")
            if padded:
                changes.append("Trim outer ASCII spaces from order customer IDs.")
            if duplicates:
                changes.append("Collapse identical customer rows.")
            if changes:
                sql = _projection(alias, padded, duplicates)
                preview, remaining, _, _, _ = _measure(db, sql, False, currency)
                if not remaining:
                    result.update(preview=preview, sql=sql, plan=" ".join(changes))
                    reasons = []
        if reasons:
            result.update(plan="Publication held. Correct the source records and submit a new batch.",
                          sql="-- Diagnostic query only\n" + base_sql)
            return result, None
        if export == "none" or (export == "clean" and result["preview"]):
            return result, None
        joined = db.execute("SELECT * FROM enriched ORDER BY order_id")
        return result, _csv((*ORDERS, "region"), joined)


def inspect_batch(orders, customers, currency="USD"):
    """Return clean output on first pass. Held repairs have no export."""
    return _run(orders, customers, True, currency, "clean")


def investigate(orders, customers, currency="USD"):
    return _run(orders, customers, True, currency, "none")[0]


def replay(orders, customers, currency="USD"):
    result, output = _run(orders, customers, True, currency, "replay")
    if not result["preview"] or output is None:
        raise ValueError("No verified repair for this batch.")
    return result["preview"], output


def publish(orders, customers, currency="USD"):
    _, output = _run(orders, customers, False, currency, "clean")
    if output is None:
        raise ValueError("Unverified data cannot be published.")
    return output
