from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.options import news


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(news, "news_watchlist_symbols", lambda: set())
    app = FastAPI()
    app.include_router(news.router)
    return TestClient(app)


def test_upload_feed_download_and_cleanup(client):
    image = b"\x89PNG\r\n\x1a\nexample"
    files = [("files", ("photo.png", image)), ("files", ("report.pdf", b"%PDF-data"))]
    for added in (True, False):
        result = client.post("/api/news/add-attachments", files=files)
        assert result.status_code == 200, result.text
        assert result.json()["added"] is added
        assert result.json()["extraction_warnings"]
    item = client.get("/api/news").json()["items"][0]
    picture, document = item["attachments"]
    assert picture["image"] and not document["image"]
    path = f"/api/news/attachments/{picture['id']}"
    assert client.get(path).content == image
    assert client.get(path+"?download=true").headers["content-disposition"].startswith("attachment")
    assert client.get(f"/api/news/attachments/{document['id']}").content == b"%PDF-data"
    with closing(news.connect_db()) as db:
        db.execute("DELETE FROM news_items WHERE url=?", (item["url"],))
        db.commit()
    assert client.get(path).status_code == 404


def test_text_import_and_rejection(client):
    story = "Quarterly results from the new division"
    for filename, body in [("story.exe", b"bad"), ("story.pdf", b"")]:
        assert client.post("/api/news/add-attachments", files={"files": (filename, body)}).is_error
    result = client.post("/api/news/add-attachments", files={"files": ("story.txt", story)})
    assert result.json()["item"]["snippet"] == story
    assert client.post("/api/news/add-content", json={"content":story}).is_success


def test_ocr_to_analysis(client, monkeypatch):
    import io
    import shutil
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    from app.options import api

    if not all(shutil.which(tool) for tool in ("tesseract", "pdftoppm", "pdftotext", "prlimit")):
        pytest.skip("Requires production OCR utilities")
    image = io.BytesIO()
    canvas = Canvas(image, pagesize=(720, 120))
    canvas.setFont("Helvetica", 26)
    canvas.drawString(30, 60, "Semiconductor sales increased by 25 percent")
    canvas.save()
    import subprocess
    png = subprocess.check_output(["/usr/bin/pdftoppm", "-singlefile", "-png", "-"], input=image.getvalue())
    pdf = io.BytesIO()
    canvas = Canvas(pdf, pagesize=(720, 120))
    canvas.drawString(20, 70, "Quarterly demand grew across all regions in the latest company report.")
    canvas.showPage()
    canvas.drawImage(ImageReader(io.BytesIO(png)), 0, 0, width=720, height=120)
    canvas.save()
    for name, body in [("clipboard.png", png), ("report.pdf", pdf.getvalue())]:
        result = client.post("/api/news/add-attachments", data={"content":"Market update"},
                             files={"files":(name,body)}).json()
        assert not result["extraction_warnings"], result
        item = result["item"]
        assert "Market update" in item["snippet"]
        assert "Semiconductor sales" in item["snippet"]
        if name.endswith(".pdf"):
            assert "Quarterly demand" in item["snippet"]
        monkeypatch.setenv("OPENAI_API_KEY", "test")
        request = AsyncMock(return_value=SimpleNamespace(output_text="Analysis", output=[]))
        monkeypatch.setattr(api, "request_analysis_with_web_search", request)
        response = client.post("/api/news/analyze", json={"title":item["title"],"url":item["url"]})
        assert response.is_success, response.text
        assert "Semiconductor sales" in request.await_args.args[2]

    with closing(news.connect_db()) as db:
        db.execute("UPDATE news_items SET story_content='Story attachments: report.pdf',snippet='' WHERE url=?", (item["url"],))
        db.commit()
    request.reset_mock()
    response = client.post("/api/news/analyze", json={"title":item["title"],"url":item["url"]})
    assert response.is_success, response.text
    assert "Semiconductor sales" in request.await_args.args[2]


def test_fact_check_pause(client, monkeypatch):
    import httpx
    from openai import PermissionDeniedError
    from unittest.mock import AsyncMock
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    item = client.post("/api/news/add-content", json={"content":"Sample story for a budget check"}).json()["item"]
    error = PermissionDeniedError("Deferred", response=httpx.Response(403, request=httpx.Request("POST","https://example.org")),
                                  body={"code":"budget_deferred","reason":"Daily search limit reached."})
    monkeypatch.setattr(news, "response_with_fallback", AsyncMock(side_effect=error))
    result = client.post("/api/news/fact-check", json={"url":item["url"]})
    assert result.status_code == 429
    assert result.headers["X-Fact-Check-Deferred"] == "budget"
    assert result.json()["detail"] == "Daily search limit reached."


@pytest.mark.parametrize("upload", [False, True])
def test_story_selection_overrides(client, upload):
    with closing(news.connect_db()) as db:
        db.execute("INSERT INTO news_custom_topics(topic_key,topic) VALUES('grid upgrades','Grid upgrades')")
        db.commit()
    fields = {"peak": "DS/I", "topic": "Grid upgrades", "relevance": "Low"}
    story = "Artificial intelligence data center investment announcement"
    if upload:
        result = client.post("/api/news/add-attachments", data=fields, files={"files": ("story.txt", story)})
    else:
        result = client.post("/api/news/add-content", json={**fields, "content": story})
    assert result.is_success, result.text
    with closing(news.connect_db()) as db:
        row = db.execute(
            "SELECT peak,topic,topic_override,relevance_score,relevance_override FROM news_items WHERE url=?",
            (result.json()["item"]["url"],),
        ).fetchone()
        assert tuple(row) == ("DS/I", "Grid upgrades", "Grid upgrades", 0, 0)


def test_invalid_paste_topic_rolls_back(client):
    result = client.post("/api/news/add-content", json={"content": "A story about the power grid", "topic": "Unknown"})
    assert result.status_code == 400
    with closing(news.connect_db()) as db:
        assert not db.execute("SELECT 1 FROM news_items").fetchone()


def test_unmatched_peak_preview_and_save(client):
    urls = []
    for title, peak in [("Semiconductor production rises", "Other"), ("Nuclear project update", "DS/I"),
                        ("Local theater opens downtown", "Other")]:
        result = client.post("/api/news/add-content", json={"content": title, "peak": peak})
        urls.append(result.json()["item"]["url"])
    path = "/api/news/unmatched-peaks"
    assert client.post(path, json={"urls": urls}).json()["assignments"] == {urls[0]: "AI/I"}
    with closing(news.connect_db()) as db:
        assert db.execute("SELECT peak FROM news_items WHERE url=?", (urls[0],)).fetchone()[0] == "Other"
    assert client.post(path, json={"urls": urls, "save": True}).json()["assignments"] == {urls[0]: "AI/I"}
    assert client.post(path, json={"urls": urls[:1], "peak": "Other", "save": True}).is_success
    with closing(news.connect_db()) as db:
        assert dict(db.execute("SELECT url,peak FROM news_items")) == dict(zip(urls, ["Other", "DS/I", "Other"]))

    result = client.post(path, json={"urls": urls[:2], "peak": "Cross-Peak", "save": True})
    assert result.json()["assignments"] == dict.fromkeys(urls[:2], "Cross-Peak")
    with closing(news.connect_db()) as db:
        assert dict(db.execute("SELECT url,peak FROM news_items")) == dict(zip(urls, ["Cross-Peak", "Cross-Peak", "Other"]))


def test_bulk_relevance_selection(client):
    urls = [client.post("/api/news/add-content", json={
        "content": f"Energy grid investment announcement {i}", "relevance": "High"
    }).json()["item"]["url"] for i in range(3)]
    def scores():
        with closing(news.connect_db()) as db:
            return [tuple(db.execute("SELECT relevance_score,relevance_override FROM news_items WHERE url=?",
                                     (url,)).fetchone()) for url in urls]
    path = "/api/news/relevance/bulk"
    for rank, value in [("Medium", 2), ("Low", 0)]:
        response = client.patch(path, json={"urls": urls[:2]+urls[:1], "relevance": rank})
        assert response.json() == {"updated": 2}
        assert scores() == [(value, value), (value, value), (4, 4)]
    assert client.patch(path, json={"urls": urls+["missing"], "relevance": "High"}).status_code == 409
    assert scores() == [(0, 0), (0, 0), (4, 4)]
    assert client.patch(path, json={"urls": urls[:1], "relevance": "Automatic"}).is_success
    score = news.rank_news_relevance("Energy grid investment announcement 0", "Energy grid investment announcement 0", set())
    assert scores() == [(score, None), (0, 0), (4, 4)]
