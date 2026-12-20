"""Create two synthetic, immutable SQLite inputs in a new directory."""
import sqlite3
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    root = Path("source-demo")
    root.mkdir(exist_ok=False)
    for name in ("candidate", "master"):
        with closing(sqlite3.connect(root / (name + ".db"))) as db:
            db.executescript("""
            CREATE TABLE orders(order_id TEXT, customer_id TEXT, amount_cents INTEGER);
            CREATE TABLE customers(customer_id TEXT, region TEXT);
            INSERT INTO orders VALUES ('o1','c1',28150),('o2','c2',7700);
            INSERT INTO customers VALUES ('c1','East'),('c2','North');
            """)
            if name == 'master':
                db.execute("INSERT INTO orders VALUES ('o3','c2',14500)")
            db.commit()
