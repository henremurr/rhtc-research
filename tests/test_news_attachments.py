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
