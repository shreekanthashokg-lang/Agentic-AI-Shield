"""Synthetic demo data. No real customers, no real payment rails."""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from database.database import transaction
from utils.helpers import iso, utcnow

# (id, name, email, phone, fraud_flag, fraud_reason)
CUSTOMERS = [
    ("C-001", "Aarav Mehta", "aarav.mehta@example.test", "+91-90000-00001", 0, None),
    ("C-002", "Rohan Verma", "rohan.verma@example.test", "+91-90000-00002", 1, "Chargeback pattern: 4 disputes in 30 days"),
    ("C-003", "Ananya Iyer", "ananya.iyer@example.test", "+91-90000-00003", 0, None),
    ("C-004", "Karan Singh", "karan.singh@example.test", "+91-90000-00004", 0, None),
    ("C-005", "Meera Nair", "meera.nair@example.test", "+91-90000-00005", 1, "Shared device fingerprint with banned accounts"),
    ("C-006", "Vikram Rao", "vikram.rao@example.test", "+91-90000-00006", 1, "Refund abuse: 6 refunds on 7 orders"),
    ("C-007", "Sneha Kulkarni", "sneha.kulkarni@example.test", "+91-90000-00007", 0, None),
    ("C-008", "Arjun Patel", "arjun.patel@example.test", "+91-90000-00008", 0, None),
    # Data-quality scenarios: duplicate record of C-004 (same email, missing phone), customer w/o email
    ("C-009", "Karan Singh", "karan.singh@example.test", None, 0, None),
    ("C-010", "Divya Menon", "divya.menon@example.test", "+91-90000-00010", 0, None),
    ("C-011", "Isha Kapoor", None, "+91-90000-00011", 0, None),
]

# (id, customer, item, category, amount, status, delivered_days_ago, condition, refunded, refund_status, notes)
ORDERS = [
    ("ORD-101", "C-001", "Ceramic Dinner Set", "home", 1499, "DELIVERED", 3, "UNKNOWN", 0, "NONE", None),
    ("ORD-102", "C-002", "Running Shoes", "apparel", 899, "DELIVERED", 2, "UNKNOWN", 0, "NONE", None),
    ("ORD-103", "C-003", "Glass Coffee Table", "home", 2999, "DELIVERED", 4, "UNKNOWN", 0, "NONE", "High-value order"),
    ("ORD-104", "C-004", "Ceramic Planter Set", "home", 1250, "DELIVERED", 5, "UNKNOWN", 0, "NONE", None),
    ("ORD-105", "C-005", "Gaming Mouse", "electronics", 3499, "DELIVERED", 1, "UNKNOWN", 0, "NONE", None),
    ("ORD-106", "C-006", "Travel Backpack", "luggage", 1799, "DELIVERED", 3, "UNKNOWN", 0, "NONE", None),
    ("ORD-107", "C-007", "Wireless Headphones", "electronics", 2499, "DELIVERED", 3, "OPENED", 0, "NONE", "Box opened at delivery check"),
    ("ORD-108", "C-008", "Smartwatch", "electronics", 6999, "DELIVERED", 2, "OPENED", 0, "NONE", None),
    ("ORD-109", "C-010", "Laptop 14in", "electronics", 54999, "DELIVERED", 4, "OPENED", 0, "NONE", "High-value"),
    # Extra data-quality / edge scenarios
    ("ORD-110", "C-001", "Steel Water Bottle", "home", 599, "DELIVERED", 2, "UNKNOWN", 599, "FULL", "Previously refunded"),
    ("ORD-111", "C-003", "Desk Lamp", "home", 1800, "DELIVERED", 3, "UNKNOWN", 600, "PARTIAL", "Partially refunded"),
    ("ORD-112", "C-004", "Yoga Mat", "fitness", 999, "DELIVERED", None, "UNKNOWN", 0, "NONE", "Missing delivery timestamp"),
    ("ORD-113", "C-007", "Bookshelf", "home", 4500, "PROCESSING", 2, "UNKNOWN", 0, "NONE", "Status inconsistent with delivery date"),
    ("ORD-114", "C-003", "Office Chair", "furniture", 18500, "DELIVERED", 6, "UNKNOWN", 0, "NONE", "High-value"),
    ("ORD-115", "C-001", "Blender", "home", 3200, "DELIVERED", 12, "UNKNOWN", 0, "NONE", "Outside damage window"),
    ("ORD-116", "C-009", "Wall Clock", "home", 700, "DELIVERED", 2, "UNKNOWN", 0, "NONE", "Placed under duplicate customer record"),
]

SEED_TRANSACTIONS = [
    ("TXN-SEED-110", "APR-SEED-110", "ORD-110", "C-001", 599, "REFUND_SIMULATED", "COMPLETED", "seed.supervisor"),
    ("TXN-SEED-111", "APR-SEED-111", "ORD-111", "C-003", 600, "REFUND_SIMULATED", "COMPLETED", "seed.supervisor"),
]


def seed(conn: sqlite3.Connection) -> None:
    now = utcnow()
    with transaction(conn):
        for c in CUSTOMERS:
            conn.execute(
                "INSERT OR IGNORE INTO customers VALUES (?,?,?,?,?,?,?)", (*c, iso(now - timedelta(days=200)))
            )
        for o in ORDERS:
            oid, cid, item, cat, amt, status, days, cond, refunded, rstatus, notes = o
            delivered = iso(now - timedelta(days=days)) if days is not None else None
            ordered = iso(now - timedelta(days=(days or 3) + 3))
            conn.execute(
                "INSERT OR IGNORE INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (oid, cid, item, cat, amt, status, ordered, delivered, cond, refunded, rstatus, notes),
            )
        for t in SEED_TRANSACTIONS:
            conn.execute("INSERT OR IGNORE INTO transactions VALUES (?,?,?,?,?,?,?,?,?)", (*t, iso(now)))
