"""Ticker-level U.S. government strategic equity classification (not a Peak)."""

CLASSIFICATION = "U.S. Government Strategic Equity Investment"
AS_OF = "2026-12-21"
TRACKER = "https://www.theoagseo.com/us-government-equity-stakes-tracker/"
CATO = "https://www.cato.org/restoring-free-enterprise/government-ownership-dashboard"
QUANTUM = "https://www.nist.gov/news-events/news/2026/05/department-commerce-announces-letters-intent-9-companies-2-billion"
COMPUTE = "https://www.nist.gov/news-events/news/2026/07/department-commerce-announces-letters-intent-7-companies-874-million"

# status, exposure, description, source. Never equate a subsidiary's shares
# with ownership of its listed parent, nor a loan with an issued share.
_CATALOG = {
    "INTC": ("Closed", "Direct", "Common shares and contingent warrant", TRACKER),
    "GFS": ("Partially closed", "Direct", "Issued shares; additional equity commitments", TRACKER),
    "RGTI": ("Definitive", "Direct", "Final quantum R&D equity agreement", QUANTUM),
    "QBTS": ("Closed", "Direct", "Common shares issued", TRACKER),
    "QNT": ("Closed", "Direct", "Class A common shares issued", TRACKER),
    "INFQ": ("Proposed", "Direct", "Quantum R&D letter of intent", QUANTUM),
    "ALMU": ("Proposed", "Direct", "Photonics R&D letter of intent", COMPUTE),
    "WOLF": ("Conditional", "Direct", "Warrants associated with conditional loan", TRACKER),
    "MP": ("Closed", "Direct", "Convertible preferred shares and warrant", CATO),
    "USAR": ("Closed", "Direct", "Shares and warrant issued; funding not necessarily drawn", TRACKER),
    "LAC": ("Closed", "Direct", "Warrants in company and Thacker Pass venture", CATO),
    "TMQ": ("Closed", "Direct", "Common shares and warrants/options", TRACKER),
    "EOSE": ("Closed", "Direct", "DOE warrant issued; not common shares until exercised", TRACKER),
    "ELMT": ("Closed", "Direct", "Preferred shares and warrants", TRACKER),
    "IBM": ("Definitive", "Related", "Anderon quantum foundry award; exact equity issuer not disclosed", TRACKER),
    "LHX": ("Closed", "Related", "Equity in Missile Solutions unit, not L3Harris parent", TRACKER),
    "AREC": ("Conditional", "Related", "ReElement Technologies subsidiary warrants", TRACKER),
    "CCJ": ("Proposed", "Related", "Westinghouse contingent participation interest or IPO warrant", TRACKER),
    "AA": ("Definitive", "Related", "Wagerup gallium project venture, not Alcoa shares", CATO),
    "SYR.AX": ("Conditional", "Direct", "DFC proposed loan-to-equity conversion and warrants", TRACKER),
}


def strategic_equity(symbol: str) -> dict[str, str | bool] | None:
    """Return reviewed equity metadata for a ticker, independent of account."""
    entry = _CATALOG.get(symbol.strip().upper())
    if entry is None:
        return None
    status, exposure, details, source = entry
    return {
        "classification": CLASSIFICATION,
        "qualifies": exposure == "Direct" and status in {"Closed", "Partially closed", "Definitive"},
        "status": status,
        "exposure": exposure,
        "details": details,
        "source": source,
        "as_of": AS_OF,
    }
