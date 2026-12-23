"""SQLite data layer (parameterised SQL only). The schema is PostgreSQL-portable."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from config.settings import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers(
    customer_id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, phone TEXT,
    fraud_flag INTEGER NOT NULL DEFAULT 0, fraud_reason TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders(
    order_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, item_name TEXT NOT NULL,
    category TEXT NOT NULL, amount REAL NOT NULL CHECK(amount >= 0), status TEXT NOT NULL,
    order_date TEXT, delivered_at TEXT, item_condition TEXT NOT NULL DEFAULT 'UNKNOWN',
    refunded_amount REAL NOT NULL DEFAULT 0 CHECK(refunded_amount >= 0),
    refund_status TEXT NOT NULL DEFAULT 'NONE', notes TEXT);
CREATE TABLE IF NOT EXISTS pending_approvals(
    approval_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL, order_id TEXT NOT NULL,
    customer_id TEXT NOT NULL, amount REAL NOT NULL CHECK(amount > 0), claim_type TEXT NOT NULL,
    rationale TEXT, required_level TEXT NOT NULL, status TEXT NOT NULL, payload_hash TEXT NOT NULL,
    created_at TEXT NOT NULL, decided_by TEXT, decided_role TEXT, decided_at TEXT, decision_reason TEXT);
CREATE TABLE IF NOT EXISTS transactions(
    txn_id TEXT PRIMARY KEY, approval_id TEXT NOT NULL UNIQUE, order_id TEXT NOT NULL,
    customer_id TEXT NOT NULL, amount REAL NOT NULL, txn_type TEXT NOT NULL, status TEXT NOT NULL,
    approved_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
    ticket_id TEXT PRIMARY KEY, customer_text TEXT NOT NULL, order_id TEXT, claim_type TEXT,
    decision TEXT, status TEXT NOT NULL, injection_detected INTEGER NOT NULL DEFAULT 0,
    latency_ms REAL, final_response TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, ticket_id TEXT, actor TEXT NOT NULL,
    event_type TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS idx_audit_ticket ON audit_log(ticket_id);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_open_approval_per_order
    ON pending_approvals(order_id) WHERE status IN ('PENDING','APPROVED');
"""

TABLES = ["customers", "orders", "pending_approvals", "transactions", "tickets", "audit_log"]


@contextmanager
def connect(path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    db_path = Path(path or get_settings().db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)  # explicit transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE takes the write lock up front so check-then-write sequences are atomic."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def init_db(path: str | Path | None = None, seed_if_empty: bool = True) -> None:
    from database.seed_data import seed

    with connect(path) as conn:
        init_schema(conn)
        if seed_if_empty and conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
            seed(conn)


def reset_db(path: str | Path | None = None) -> None:
    from database.seed_data import seed

    with connect(path) as conn:
        init_schema(conn)
        with transaction(conn):
            for table in ("audit_log", "tickets", "transactions", "pending_approvals", "orders", "customers"):
                conn.execute(f"DELETE FROM {table}")  # table names are constants, never user input
            conn.execute("DELETE FROM sqlite_sequence WHERE name='audit_log'")
        seed(conn)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def get_order(conn: sqlite3.Connection, order_id: str) -> dict[str, Any] | None:
    return row_to_dict(conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone())


def get_customer(conn: sqlite3.Connection, customer_id: str) -> dict[str, Any] | None:
    row = row_to_dict(conn.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone())
    if row:
        row["fraud_flag"] = bool(row["fraud_flag"])
    return row


def find_duplicate_customers(conn: sqlite3.Connection, customer: dict[str, Any]) -> list[str]:
    if not customer.get("email"):
        return []
    rows = conn.execute(
        "SELECT customer_id FROM customers WHERE lower(email)=lower(?) AND customer_id<>?",
        (customer["email"], customer["customer_id"]),
    ).fetchall()
    return [r["customer_id"] for r in rows]


def fetch_table(table: str, limit: int = 500, path: str | Path | None = None) -> list[dict[str, Any]]:
    if table not in TABLES:
        raise ValueError(f"unknown table {table!r}")
    order = "id DESC" if table == "audit_log" else "rowid"
    with connect(path) as conn:
        init_schema(conn)
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY {order} LIMIT ?", (limit,))]


def fetch_events(ticket_id: str, path: str | Path | None = None) -> list[dict[str, Any]]:
    with connect(path) as conn:
        init_schema(conn)
        return [dict(r) for r in conn.execute("SELECT * FROM audit_log WHERE ticket_id=? ORDER BY id", (ticket_id,))]


def fetch_pending_approvals(path: str | Path | None = None) -> list[dict[str, Any]]:
    with connect(path) as conn:
        init_schema(conn)
        return [dict(r) for r in conn.execute("SELECT * FROM pending_approvals WHERE status='PENDING' ORDER BY created_at")]
