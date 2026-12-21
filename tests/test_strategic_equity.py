from app.options.strategic_equity import strategic_equity, CLASSIFICATION


def test_strategic_equity_distinguishes_direct_and_related():
    assert strategic_equity(" intc ")["classification"] == CLASSIFICATION
    assert strategic_equity("INTC")["status"] == "Closed"
    assert strategic_equity("INTC")["qualifies"] is True
    assert strategic_equity("RGTI")["qualifies"] is True
    assert strategic_equity("LHX")["qualifies"] is False
    assert strategic_equity("WOLF")["qualifies"] is False
    assert strategic_equity("LHX")["exposure"] == "Related"
    assert strategic_equity("CCJ")["status"] == "Proposed"
    assert strategic_equity("WOLF")["status"] == "Conditional"
    assert strategic_equity("EOSE")["exposure"] == "Direct"
    for ticker in ("UMAC", "NVDA", "AMD", "IONQ", "LMT", "UNKNOWN"):
        assert strategic_equity(ticker) is None


def test_existing_account_rows_receive_same_classification(monkeypatch, tmp_path):
    from app.options import api
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    api.replace_watchlist(api.validate_watchlist([
        {"symbol": "INTC", "peak": "AI/I", "account": "Fidelity Brokerage", "quantity": 100},
        {"symbol": "INTC", "peak": "AI/I", "account": "Fidelity IRA", "quantity": 50},
        {"symbol": "LMT", "peak": "DS/I", "account": "", "quantity": 0},
    ]))
    rows = api.read_watchlist()
    intel = [r for r in rows if r["symbol"] == "INTC"]
    assert len(intel) == 2
    assert intel[0]["strategic_equity"] == intel[1]["strategic_equity"]
    assert {r["quantity"] for r in intel} == {50, 100}
    assert all(r["peak"] == "AI/I" for r in intel)
    assert next(r for r in rows if r["symbol"] == "LMT")["strategic_equity"] is None
