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


def test_fidelity_number_aliases_override_import_broker():
    from app.options.account_policy import account_name, account_display
    assert account_name("26744876") == "Fidelity IRA"
    assert account_name("X44202401") == "Fidelity Brokerage"
    assert account_display("26744876") == "Fidelity IRA"
    assert account_display("X44202401") == "Fidelity Brokerage"
    assert account_display("Schwab PRCA") == "Schwab PRCA"
    assert account_status("26744876") == account_status("Fidelity IRA")
    assert account_status("X44202401") == account_status("Fidelity Brokerage")
    assert import_status("Fidelity", "26744876") == account_status("Fidelity IRA")
    assert import_status("Fidelity IRA", "X44202401") == account_status("Fidelity Brokerage")
