from app.options.account_policy import ACCOUNT_TYPES, account_status, import_status


def test_account_classifications():
    for account in ACCOUNT_TYPES:
        expected = {"tax_status": "Taxable", "funding_status": "Margin"} if account == "Fidelity Brokerage" else {"tax_status": "Non-taxable", "funding_status": "Cash"}
        assert account_status(account) == expected
    assert account_status(None) == {"tax_status": "Unknown", "funding_status": "Unknown"}


def test_import_classifications():
    assert import_status("Fidelity") == account_status("Fidelity Brokerage")
    for broker in ("Fidelity IRA", "Schwab", "Vanguard"):
        assert import_status(broker) == account_status("Fidelity IRA")


def test_fidelity_number_aliases_override_import_broker(monkeypatch):
    monkeypatch.setenv("RHTC_ACCOUNT_ALIASES", '{"example-ira":"Fidelity IRA","example-brokerage":"Fidelity Brokerage"}')
    from app.options.account_policy import account_name, account_display
    assert account_name("example-ira") == "Fidelity IRA"
    assert account_name("example-brokerage") == "Fidelity Brokerage"
    assert account_display("example-ira") == "Fidelity IRA"
    assert account_display("example-brokerage") == "Fidelity Brokerage"
    assert account_display("Schwab PRCA") == "Schwab PRCA"
    assert account_status("example-ira") == account_status("Fidelity IRA")
    assert account_status("example-brokerage") == account_status("Fidelity Brokerage")
    assert import_status("Fidelity", "example-ira") == account_status("Fidelity IRA")
    assert import_status("Fidelity IRA", "example-brokerage") == account_status("Fidelity Brokerage")
