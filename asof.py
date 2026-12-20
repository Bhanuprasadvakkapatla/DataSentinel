"""Materialize one customer snapshot from a scoped type-2 history."""
import argparse
from datetime import date
from pathlib import Path
import engine

HISTORY = ("customer_id", "region", "valid_from", "valid_to")


def _date(text, label):
    try:
        value = date.fromisoformat(text)
        if value.isoformat() == text:
            return value
    except (ValueError, TypeError):
        pass
    raise ValueError(f"{label} must be a valid YYYY-MM-DD date.")


def snapshot(history, business_date):
    """Require full coverage for every customer in the supplied population."""
    day = _date(business_date, "Business date")
    records, _ = engine._stream(history, HISTORY)
    periods = {}
    for i, (cid, region, start, end) in enumerate(records, 1):
        if not engine.valid_field(cid) or not engine.valid_field(region):
            raise ValueError(f"Record {i} needs a canonical customer ID and region.")
        start = _date(start, f"Record {i} valid_from")
        end = _date(end, f"Record {i} valid_to") if end else None
        if end is not None and start >= end:
            raise ValueError(f"Record {i} needs valid_from earlier than valid_to.")
        periods.setdefault(cid, []).append((start, end, region))

    result = []
    for cid, intervals in sorted(periods.items()):
        selected = None
        previous = None
        intervals.sort(key=lambda period: period[0])
        for index, (start, end, region) in enumerate(intervals):
            if index and (previous is None or previous > start):
                raise ValueError(f"Customer {cid} has overlapping periods.")
            if index and previous < start:
                raise ValueError(f"Customer {cid} has a gap in history.")
            if start <= day and (end is None or day < end):
                selected = region
            previous = end
        if selected is None:
            raise ValueError(f"Customer {cid} has no coverage on {day}.")
        result.append((cid, selected))
    return engine._csv(engine.CUSTOMERS, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("business_date")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        with args.history.open("rb") as stream:
            raw = stream.read(engine.MAX_BYTES + 1)
        if len(raw) > engine.MAX_BYTES:
            raise ValueError("History exceeds 100 MiB.")
        data = snapshot(raw.decode("utf-8"), args.business_date)
        with args.output.open("x", encoding="utf-8", newline="") as stream:
            stream.write(data)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
