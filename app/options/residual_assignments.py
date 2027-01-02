"""Inspect and remove stale ticker/account assignments without touching holdings."""
import json
import math
import uuid


def audit(connection):
    rows = connection.execute(
        """SELECT * FROM symbols WHERE account IS NOT NULL AND trim(account) <> ''
        AND symbol <> 'CASH'
        ORDER BY account COLLATE NOCASE, symbol"""
    ).fetchall()
    pins = {r["key"].split(":", 1)[1]: r["value"] for r in connection.execute(
        "SELECT key,value FROM app_state WHERE key GLOB 'pinned_call:*'"
    )}
    result = []
    for row in rows:
        quantity = row["quantity"]
        numeric = isinstance(quantity, (int, float)) and math.isfinite(quantity)
        if numeric and quantity > 0:
            continue
        reason = "Blank quantity" if quantity is None else "Zero shares" if numeric and quantity == 0 else "Invalid quantity"
        blocked = None
        if reason == "Invalid quantity":
            blocked = "Invalid quantity — review manually"
        try:
            calls = json.loads(row["additional_calls_json"])
            if not isinstance(calls, list) or calls or any(row[k] not in (None, "") for k in ("lt_call", "lt_expy", "lt_qty", "lt_premium")):
                blocked = "Saved call details — review manually"
            for key in (row["symbol"], row["symbol"] + ":" + row["account"]):
                if key not in pins:
                    continue
                pin = json.loads(pins[key])
                if not isinstance(pin, dict) or not pin.get("account") or pin["account"] == row["account"]:
                    blocked = "Saved option pin — review manually"
        except (ValueError, TypeError):
            blocked = "Invalid saved option data — review manually"
        result.append({"symbol": row["symbol"], "account": row["account"], "quantity": quantity if quantity is None or numeric else str(quantity),
                       "reason": reason, "blocked": blocked})
    return result


def remove(connection, symbol, account):
    """Caller holds a write transaction. Preserve ticker and archive original assignment."""
    candidate = next((r for r in audit(connection) if r["symbol"] == symbol and r["account"] == account), None)
    if not candidate or candidate["blocked"]:
        return None
    original = connection.execute("SELECT * FROM symbols WHERE symbol = ? AND account = ?", (symbol, account)).fetchone()
    connection.execute("INSERT INTO app_state(key,value) VALUES (?,?)",
                       ("removed_residual_assignment:" + uuid.uuid4().hex, json.dumps(dict(original))))
    unassigned = connection.execute("SELECT 1 FROM symbols WHERE symbol = ? AND COALESCE(account,'') = ''", (symbol,)).fetchone()
    if unassigned:
        connection.execute("DELETE FROM symbols WHERE symbol = ? AND account = ?", (symbol, account))
    else:
        connection.execute("UPDATE symbols SET account = NULL WHERE symbol = ? AND account = ?", (symbol, account))
    return {"symbol": symbol, "account": account, "removed": True, "ticker_preserved": True}
