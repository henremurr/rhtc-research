import asyncio
from contextlib import closing
from unittest.mock import AsyncMock

import pytest

from app.options import api


def test_industry_holdings(monkeypatch, tmp_path):
    for key in ("RHTC_DATA_DIR", "RAILWAY_VOLUME_MOUNT_PATH"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("TRADIER_API_TOKEN", "test")
    monkeypatch.setattr(api.Tradier, "get", AsyncMock(return_value={"quotes": {"quote": [
        {"symbol": "AEM", "last": 48.75}, {"symbol": "CDE", "close": 10},
        {"symbol": "MP", "last": 20},
    ]}}))
    with closing(api.connect_watchlist_db()) as db, db:
        db.execute("DELETE FROM symbols")
        db.execute("INSERT INTO symbols(position,symbol,peak,quantity,account) VALUES(0,'AEM','AI/I',35,'Fidelity IRA')")

    def submit(name, create, symbols):
        return asyncio.run(api.add_industry_holdings(api.IndustryHoldings(name=name, create=create, symbols=symbols)))

    result = submit("Metals", True, ["AEM", "AEM", "CDE"])
    assert result["added"] == {"AEM": 48.75}
    assert result["unavailable"] == ["CDE"]
    assert submit("Metals", False, ["AEM", "MP"])["existing"] == ["AEM"]
    assert submit("Fidelity IRA", False, ["AEM"])["added"] == {}
    with closing(api.connect_watchlist_db()) as db, db:
        assert [tuple(row) for row in db.execute("SELECT symbol,peak,quantity,share_price FROM symbols ORDER BY position")] == [
            ("AEM", "AI/I", 35, None), ("AEM", "AI/I", 100, 48.75), ("MP", "Other", 100, 20)]
        db.executemany("INSERT INTO symbols(symbol,peak) VALUES (?, 'Other')", [(f'T{i}',) for i in range(297)])
    with pytest.raises(api.HTTPException, match="spaces remain"):
        submit("Overflow", True, ["MP"])
    assert not api.is_watchlist_account("Overflow")
