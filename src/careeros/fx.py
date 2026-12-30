from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .db import Database
from .util import now_iso

FX_URL = "https://api.frankfurter.dev/v1/latest?base=USD"
MAX_AGE = timedelta(hours=24)


def _fetch() -> dict:
    from .discovery.adapters import fetch_json

    data, _, _ = fetch_json(FX_URL)
    rates = {k.upper(): float(v) for k, v in (data.get("rates") or {}).items() if isinstance(v, (int, float)) and v > 0}
    if not rates:
        raise ValueError("no rates")
    rates["USD"] = 1.0
    return {"base": "USD", "date": data.get("date"), "rates": rates, "fetched_at": now_iso()}


def get_rates(db: Database, fetch=_fetch) -> dict | None:
    """Daily USD-based reference rates from Frankfurter (central-bank data), cached; stale cache beats no data."""
    row = db.one("SELECT value FROM settings WHERE key='fx.rates'")
    cached = json.loads(row["value"]) if row else None
    if cached:
        fetched = datetime.fromisoformat(cached["fetched_at"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) - fetched < MAX_AGE:
            return cached
    try:
        fresh = fetch()
    except Exception:
        return cached
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('fx.rates', ?, ?, 'fx') "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
               (json.dumps(fresh), now_iso()))
    return fresh


def convert(amount: float, from_ccy: str, to_ccy: str, fx: dict | None) -> float | None:
    from_ccy, to_ccy = (from_ccy or "").upper(), (to_ccy or "").upper()
    if from_ccy == to_ccy:
        return amount
    rates = (fx or {}).get("rates") or {}
    if from_ccy not in rates or to_ccy not in rates:
        return None
    return amount / rates[from_ccy] * rates[to_ccy]
