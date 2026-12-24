import json
import sqlite3

from app.options.edgar import saved_executive_takeaways


def test_latest_saved_executive_takeaway_matches_view_saved_summary():
    with sqlite3.connect(":memory:") as c:
        c.execute("CREATE TABLE edgar_executive (fingerprint TEXT PRIMARY KEY, ticker TEXT NOT NULL, result TEXT NOT NULL)")
        rows = [
            ("old", "DELL", json.dumps({"briefing": "## Takeaway\n- [negative] Old"})),
            ("new", "DELL", json.dumps({"briefing": "## Risk\n- [negative] Risk\n## Takeaway\n- [positive] Latest"})),
            ("local-v1:rklb", "RKLB", json.dumps({"briefing": "## Takeaway\n- [neutral] Local"})),
            ("a", "AAPL", json.dumps({"briefing": "## Takeaway\n- [negative] Latest"})),
            ("missing", "BW", json.dumps({"briefing": "## Risk\n- [positive] Not a takeaway"})),
            ("broken", "BAD", "not-json"),
            ("external", "OTHER", json.dumps({"briefing": "## Takeaway\n- [positive] Outside portfolio"})),
        ]
        c.executemany("INSERT INTO edgar_executive VALUES (?,?,?)", rows)
        assert saved_executive_takeaways(c, {"DELL","RKLB","AAPL","BW","BAD","EMPTY"}) == {
            "DELL":"positive", "RKLB":"neutral", "AAPL":"negative", "BW":None, "BAD":None
        }
        # Replacing a report updates rowid; use the same latest record as View saved summary.
        c.execute("INSERT OR REPLACE INTO edgar_executive VALUES (?,?,?)",
                  ("old","DELL",json.dumps({"briefing":"## Takeaway\n- [neutral] Updated"})))
        assert saved_executive_takeaways(c, {"DELL"}) == {"DELL":"neutral"}
