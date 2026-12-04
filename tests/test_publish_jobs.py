import concurrent.futures

import pytest
from fastapi import HTTPException

from app.options.publish_jobs import (
    claim_publish_job,
    finish_publish_job,
    publish_digest,
    release_publish_job,
)


def test_publish_claim_is_atomic_and_persists_result(monkeypatch, tmp_path):
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    digest = publish_digest("youtube", "Episode")

    def claim():
        try:
            return claim_publish_job(digest)
        except HTTPException as error:
            return error.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: claim(), range(2)))
    assert results.count(None) == 1
    assert results.count(409) == 1
    finish_publish_job(digest, {"video_id": "confirmed"})
    assert claim_publish_job(digest) == {"video_id": "confirmed"}
    release_publish_job(digest)
    assert claim_publish_job(digest) == {"video_id": "confirmed"}


def test_x_pre_post_failure_can_retry_without_reclaiming_youtube(monkeypatch, tmp_path):
    monkeypatch.setenv("RHTC_DATA_DIR", str(tmp_path))
    youtube = publish_digest("youtube", "Episode")
    x = publish_digest("x", "Episode")
    assert claim_publish_job(youtube) is None
    finish_publish_job(youtube, {"video_id": "confirmed"})
    assert claim_publish_job(x) is None
    release_publish_job(x)
    assert claim_publish_job(x) is None
    with pytest.raises(HTTPException, match="result is unknown"):
        claim_publish_job(x)
    assert claim_publish_job(youtube) == {"video_id": "confirmed"}


def test_publish_digest_normalizes_multipart_line_endings():
    assert publish_digest("title", "line 1\r\nline 2") == publish_digest("title", "line 1\nline 2")
    assert publish_digest("title", "first audio hash") != publish_digest("title", "second audio hash")
