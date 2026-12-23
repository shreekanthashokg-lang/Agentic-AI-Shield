"""Create the schema and (re)seed synthetic data.  Usage: python scripts/initialize_db.py [--reset]"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import get_settings
from database.database import connect, init_db, reset_db


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="wipe all tables and reseed")
    args = ap.parse_args()
    (reset_db if args.reset else init_db)()
    with connect() as c:
        counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("customers", "orders", "pending_approvals", "transactions")}
    print(f"Database ready at {get_settings().db_path}: {counts}")


if __name__ == "__main__":
    main()
