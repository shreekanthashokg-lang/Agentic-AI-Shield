from __future__ import annotations

import json
import sqlite3
from typing import Any

from utils.helpers import iso


def log_event(conn: sqlite3.Connection, ticket_id: str | None, actor: str, event_type: str,
              detail: dict[str, Any] | str | None = None) -> None:
    payload = detail if isinstance(detail, str) else json.dumps(detail or {}, default=str, ensure_ascii=False)
    conn.execute(
        "INSERT INTO audit_log(ts, ticket_id, actor, event_type, detail) VALUES (?,?,?,?,?)",
        (iso(), ticket_id, actor, event_type, payload[:4000]),
    )
