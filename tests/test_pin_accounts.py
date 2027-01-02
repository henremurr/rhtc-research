import asyncio
from datetime import date

import pytest
from app.options import api


def test_bulk_pin_respects_account_and_preserves_legacy(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "watchlist_db_path", lambda: tmp_path / "pins.sqlite")
    monkeypatch.setattr(api, "require_watchlist_storage", lambda: None)
    monkeypatch.setattr(api, "read_watchlist", lambda: [
        dict(symbol="ADI", account=a, quantity=100, share_price=100)
        for a in ("IRA", "Bullish")
    ])
    old = api.PinnedCall(account="IRA", expiry=date(2099, 1, 1), strike=110)
    new = old.model_copy(update={"account": "Bullish", "strike": 120})
    with api.connect_watchlist_db() as db:
        db.execute("INSERT INTO app_state(key,value) VALUES ('pinned_call:ADI',?)", (old.model_dump_json(),))
    db.close()
    asyncio.run(api.put_pinned_call("ADI", new, True))
    with pytest.raises(api.HTTPException) as conflict:
        asyncio.run(api.put_pinned_call("ADI", new, True))
    assert conflict.value.status_code == 409
    pins = asyncio.run(api.get_pinned_calls())["pins"]
    assert pins["ADI:IRA"]["strike"] == 110
    assert pins["ADI:Bullish"]["strike"] == 120
    asyncio.run(api.delete_pinned_call("ADI", new))
    assert list(asyncio.run(api.get_pinned_calls())["pins"]) == ["ADI:IRA"]
    assert asyncio.run(api.delete_unrecorded_pinned_calls())["removed"] == ["ADI:IRA"]
