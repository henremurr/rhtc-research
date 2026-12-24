import os
import sqlite3
import tempfile
import unittest
import asyncio
import json
from threading import Event
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.options import news


class NewsPublicationRegressionTest(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"RHTC_DATA_DIR": self.data_dir.name}, clear=False)
        self.env.start()
        with news.connect_db() as connection:
            connection.execute("DELETE FROM news_items")
            connection.execute("DELETE FROM news_meta")

    def tearDown(self):
        self.env.stop()
        self.data_dir.cleanup()

    def insert_story(self, url, *, snippet="", last_seen="2026-10-11T10:00:00-07:00", **metadata):
        values = {
            "url": url,
            "title": "Company announces major infrastructure contract",
            "source": "Test source",
            "published_at": "2026-10-11T09:00:00-07:00",
            "snippet": snippet,
            "peak": "DS/I",
            "first_seen_at": "2026-10-11T09:00:00-07:00",
            "last_seen_at": last_seen,
            "youtube_published": 0,
            "youtube_video_id": "",
            "youtube_url": "",
            "youtube_published_at": "",
            "youtube_privacy_status": "",
            "x_published": 0,
            "x_post_id": "",
            "x_post_url": "",
            "x_published_at": "",
        }
        values.update(metadata)
        with news.connect_db() as connection:
            connection.execute(
                "INSERT INTO news_items(url,title,source,published_at,snippet,peak,first_seen_at,last_seen_at,"
                "youtube_published,youtube_video_id,youtube_url,youtube_published_at,youtube_privacy_status,"
                "x_published,x_post_id,x_post_url,x_published_at) VALUES("
                ":url,:title,:source,:published_at,:snippet,:peak,:first_seen_at,:last_seen_at,"
                ":youtube_published,:youtube_video_id,:youtube_url,:youtube_published_at,:youtube_privacy_status,"
                ":x_published,:x_post_id,:x_post_url,:x_published_at)", values,
            )

    def test_custom_topic_survives_story_refresh(self):
        url = "https://example.com/contract-topic"
        self.insert_story(url)
        result = asyncio.run(news.update_news_topic(news.NewsTopicInput(url=url, topic="  Contract   Watch ")))
        self.assertEqual(result["topic"], "Contract Watch")
        asyncio.run(news.add_news_content(news.NewsContentInput(
            url=url, title="Updated contract story",
            content="The agency released a revised award schedule for the infrastructure contract.",
        )))
        with news.connect_db() as connection:
            row = connection.execute("SELECT topic, topic_override FROM news_items WHERE url=?", (url,)).fetchone()
            self.assertEqual(tuple(row), ("Contract Watch", "Contract Watch"))
            self.assertEqual(connection.execute("SELECT topic FROM news_custom_topics WHERE topic_key=?",
                                                ("contract watch",)).fetchone()[0], "Contract Watch")

    def test_fact_check_persists_evidence_and_reuses_saved_result(self):
        for source_url, expected in (
            ("https://agency.gov/contract", "High"),
            ("https://news.example.com/story", "Low"),
        ):
            with self.subTest(rating=expected):
                url = "https://example.com/" + expected.lower()
                self.insert_story(url)
                source = SimpleNamespace(type="url_citation", title="Contract record", url=source_url)
                output = SimpleNamespace(content=[SimpleNamespace(annotations=[source])])
                response = SimpleNamespace(
                    output_text="HIGH\nThe award date matches the contract record.",
                    status="completed",
                    output=[output],
                )
                with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), patch("openai.AsyncOpenAI") as client:
                    create = AsyncMock(return_value=response)
                    client.return_value.__aenter__.return_value.responses.create = create
                    data = news.SavedNewsStoryInput(url=url)
                    result = asyncio.run(news.fact_check_news_story(data))
                    self.assertEqual(
                        {**result, "already_checked": True}, asyncio.run(news.fact_check_news_story(data))
                    )
                    create.assert_awaited_once()
                self.assertEqual(result["rating"], expected)
                self.assertEqual(result["citations"][0]["url"], source_url)
                with news.connect_db() as connection:
                    stored = connection.execute("SELECT fact_check FROM news_items WHERE url=?", (url,)).fetchone()
                self.assertEqual(json.loads(stored["fact_check"]), result)

    def test_scan_consolidates_duplicates_before_fact_checking_and_retries_pending(self):
        original = "https://example.com/original"
        duplicate = "https://example.org/duplicate"
        unrelated = "https://example.com/unrelated"
        retry = "https://example.com/retry"
        self.insert_story(original, snippet="Original reporting.")
        self.insert_story(duplicate, snippet="Syndicated copy.")
        self.insert_story(unrelated, title="Weather warning for the coast")
        self.insert_story(retry, title="Research agency publishes telescope calibration data")
        with news.connect_db() as connection:
            connection.executemany("UPDATE news_items SET scan_fact_check_pending=1 WHERE url=?", [(duplicate,), (retry,)])

        response = SimpleNamespace(output_text="LOW\nIndependent confirmation was unavailable.", status="completed", output=[])
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), patch("openai.AsyncOpenAI") as client, patch.object(news, "NEWS_SCAN_ACTIVITY", {}):
            attempted_retry = False

            async def research(**kwargs):
                nonlocal attempted_retry
                article = json.loads(kwargs["input"])
                if article["url"] == retry and not attempted_retry:
                    attempted_retry = True
                    raise RuntimeError("Provider temporarily unavailable")
                return response

            create = AsyncMock(side_effect=research)
            client.return_value.__aenter__.return_value.responses.create = create
            first = asyncio.run(news.finish_news_scan("test"))
            self.assertEqual(first["duplicates_removed"], 1)
            self.assertEqual(first["fact_checks_saved"], 1)
            self.assertEqual(first["fact_checks_pending"], 1)
            urls = {json.loads(call.kwargs["input"])["url"] for call in create.await_args_list}
            self.assertEqual(urls, {original, retry})

            second = asyncio.run(news.finish_news_scan("test"))
            self.assertEqual(second["fact_checks_saved"], 1)
            self.assertEqual(second["fact_checks_pending"], 0)
            self.assertEqual(create.await_count, 3)
            self.assertEqual(json.loads(create.await_args.kwargs["input"])["url"], retry)

    def test_bulk_cleanup_uses_current_criteria_and_protects_published_stories(self):
        from fastapi import HTTPException

        rows = [
            ("low-credibility", "Low", 5, False),
            ("low-relevance", "High", 1, False),
            ("medium-relevance", None, 3, False),
            ("published", "Low", 0, True),
            ("unranked", None, None, False),
        ]
        for slug, rating, score, published in rows:
            url = f"https://example.com/{slug}"
            self.insert_story(url, x_published=int(published))
            with news.connect_db() as connection:
                connection.execute(
                    "UPDATE news_items SET fact_check=?, relevance_score=? WHERE url=?",
                    (json.dumps({"rating": rating}) if rating else "", score, url),
                )

        def preview(selection):
            return news.cleanup_news_stories(news.NewsCleanupInput(selection=selection))

        def apply(selection, data):
            return news.cleanup_news_stories(
                news.NewsCleanupInput(selection=selection, preview_token=data["preview_token"])
            )

        credibility = preview("low_credibility")
        self.assertEqual((credibility["eligible"], credibility["published"]), (1, 1))
        relevance = preview("low_medium_relevance")
        self.assertEqual((relevance["eligible"], relevance["published"]), (2, 1))
        with news.connect_db() as connection:
            connection.execute("UPDATE news_items SET relevance_score=5 WHERE url LIKE '%medium-relevance'")
        with self.assertRaises(HTTPException) as stale:
            apply("low_medium_relevance", relevance)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(apply("low_credibility", credibility), {"deleted": 1})
        self.assertEqual(apply("low_medium_relevance", preview("low_medium_relevance")), {"deleted": 1})
        with news.connect_db() as connection:
            survivors = {row["url"].rsplit("/", 1)[-1] for row in connection.execute("SELECT url FROM news_items")}
        self.assertEqual(survivors, {"medium-relevance", "published", "unranked"})

    def test_combined_irrelevant_cleanup_counts_union_and_protects_published(self):
        from fastapi import HTTPException

        rows = [
            ("low-credibility", "Low", 5, False),
            ("low-relevance", "High", 1, False),
            ("medium-relevance", None, 3, False),
            ("both", "Low", 0, False),
            ("published", "Low", 0, True),
            ("unranked", None, None, False),
            ("high", "High", 5, False),
        ]
        for slug, rating, score, published in rows:
            url = f"https://example.com/{slug}"
            self.insert_story(url, x_published=int(published))
            with news.connect_db() as connection:
                connection.execute(
                    "UPDATE news_items SET fact_check=?, relevance_score=? WHERE url=?",
                    (json.dumps({"rating": rating}) if rating else "", score, url),
                )

        def preview():
            return news.cleanup_news_stories(news.NewsCleanupInput(selection="irrelevant"))

        def apply(data):
            return news.cleanup_news_stories(news.NewsCleanupInput(
                selection="irrelevant", preview_token=data["preview_token"]))

        before = preview()
        self.assertEqual((before["eligible"], before["published"]), (4, 1))
        with news.connect_db() as connection:
            connection.execute("UPDATE news_items SET relevance_score=5 WHERE url LIKE '%medium-relevance'")
        with self.assertRaises(HTTPException) as stale:
            apply(before)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(apply(preview()), {"deleted": 3})
        with news.connect_db() as connection:
            survivors = {row["url"].rsplit("/", 1)[-1] for row in connection.execute("SELECT url FROM news_items")}
        self.assertEqual(survivors, {"medium-relevance", "published", "unranked", "high"})

    def test_recent_manual_topic_survives_topic_scan_and_duplicate_merge(self):
        older_retrieval = "https://example.com/edited"
        newer_retrieval = "https://example.com/newer"
        self.insert_story(older_retrieval, snippet="Short original.", last_seen="2026-10-11T10:00:00-07:00")
        self.insert_story(newer_retrieval, snippet="More complete coverage of the same story.",
                          last_seen="2026-10-11T14:00:00-07:00")
        asyncio.run(news.update_news_topic(news.NewsTopicInput(url=newer_retrieval, topic="Original topic")))
        asyncio.run(news.update_news_topic(news.NewsTopicInput(url=older_retrieval, topic="Corrected topic")))
        asyncio.run(news.scan_news_topics())
        merged = news.run_news_deduplication(lambda *_: None)
        self.assertEqual(merged["removed"], 1)

        def feed(topic):
            return asyncio.run(news.get_news(
                peak=None, q=None, publication=None, topic=topic, relevance=None,
                story_range="all", sources=None, topics=None,
            ))

        result = feed("Corrected topic")
        self.assertEqual([(item["url"], item["topic"]) for item in result["items"]],
                         [(newer_retrieval, "Corrected topic")])
        self.assertIn({"topic": "Corrected topic", "count": 1}, result["available_topics"])
        self.assertEqual(feed("Original topic")["total"], 0)

    def test_custom_topic_stays_available_after_reassignment_and_reuses_saved_spelling(self):
        url = "https://example.com/custom-topic"
        self.insert_story(url)

        def assign(topic):
            return asyncio.run(news.update_news_topic(news.NewsTopicInput(url=url, topic=topic)))["topic"]

        def feed():
            return asyncio.run(news.get_news(
                peak=None, q=None, publication=None, topic=None, relevance=None,
                story_range="all", sources=None, topics=None,
            ))

        self.assertEqual(assign("  Quantum   Networking  "), "Quantum Networking")
        self.assertIn({"topic": "Quantum Networking", "count": 1}, feed()["available_topics"])
        assign("Other topics")
        result = feed()
        self.assertNotIn("Quantum Networking", {item["topic"] for item in result["available_topics"]})
        self.assertIn({"topic": "Quantum Networking", "count": 0}, result["topics"])
        self.assertEqual(assign("quantum networking"), "Quantum Networking")
        self.assertEqual(feed()["items"][0]["topic"], "Quantum Networking")

    def test_reclassify_only_other_and_keep_assignment_after_scan(self):
        from fastapi import HTTPException
        url = "https://example.com/other"
        self.insert_story(url)
        data = news.SavedNewsStoryInput(url=url)
        with news.connect_db() as connection:
            connection.execute("UPDATE news_items SET topic='Other topics' WHERE url=?", (url,))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), patch("openai.AsyncOpenAI") as client:
            create = client.return_value.__aenter__.return_value.responses.create = AsyncMock()
            create.return_value = SimpleNamespace(output_text='{"topics":["Other topics","Unknown"]}')
            self.assertEqual(asyncio.run(news.reclassify_other(data)), {"status": "unchanged"})
            create.return_value = SimpleNamespace(output_text='{"topics":["Semiconductors & Memory","Geopolitics & Trade"]}')
            self.assertEqual(asyncio.run(news.reclassify_other(data))["topic"], "Semiconductors & Memory")
            asyncio.run(news.scan_news_topics())
            with self.assertRaises(HTTPException) as error:
                asyncio.run(news.reclassify_other(data))
            self.assertEqual(error.exception.status_code, 409)
            self.assertEqual(create.await_count, 2)
        with news.connect_db() as connection:
            self.assertEqual(connection.execute("SELECT topic FROM news_items WHERE url=?", (url,)).fetchone()[0],
                             "Semiconductors & Memory")

    def test_reclassification_preserves_concurrent_edit(self):
        from fastapi import HTTPException
        url = "https://example.com/edited"
        self.insert_story(url)

        async def edit_during_analysis(**kwargs):
            await news.update_news_topic(news.NewsTopicInput(url=url, topic="Manual edit"))
            return SimpleNamespace(output_text='{"topics":["Geopolitics & Trade"]}')

        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), patch("openai.AsyncOpenAI") as client:
            client.return_value.__aenter__.return_value.responses.create = edit_during_analysis
            with self.assertRaises(HTTPException) as error:
                asyncio.run(news.reclassify_other(news.SavedNewsStoryInput(url=url)))
            self.assertEqual(error.exception.status_code, 409)
        with news.connect_db() as connection:
            self.assertEqual(connection.execute("SELECT topic FROM news_items WHERE url=?", (url,)).fetchone()[0],
                             "Manual edit")

    def test_topic_suggestions_rank_valid_alternatives_without_changing_story(self):
        url = "https://example.com/chips"
        self.insert_story(url, title="Chip exports face tighter controls", snippet="New restrictions on semiconductor trade.")
        with news.connect_db() as connection:
            connection.execute("UPDATE news_items SET topic='Other topics' WHERE url=?", (url,))
        answer = SimpleNamespace(output_text=json.dumps({
            "topics": ["Geopolitics & Trade", "Semiconductors & Memory", "Other topics", "Unknown label", "Geopolitics & Trade"],
        }))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}), patch("openai.AsyncOpenAI") as client:
            create = AsyncMock(return_value=answer)
            client.return_value.__aenter__.return_value.responses.create = create
            result = asyncio.run(news.suggest_news_topics(news.SavedNewsStoryInput(url=url)))
        self.assertEqual(result, {
            "current_topic": "Other topics", "suggestions": ["Geopolitics & Trade", "Semiconductors & Memory"],
        })
        self.assertIn("semiconductor trade", create.await_args.kwargs["input"])
        with news.connect_db() as connection:
            self.assertEqual(connection.execute("SELECT topic FROM news_items WHERE url=?", (url,)).fetchone()[0],
                             "Other topics")

    def test_permanent_delete_only_removes_selected_unpublished_stories(self):
        from fastapi import HTTPException

        selected = "https://example.com/selected"
        published = "https://example.com/published"
        unrelated = "https://example.com/unrelated"
        self.insert_story(selected)
        self.insert_story(published, youtube_published=1)
        self.insert_story(unrelated)
        request = news.NewsCleanupInput(selection="selected", urls=[selected, selected, published])
        preview = news.cleanup_news_stories(request)
        self.assertEqual((preview["eligible"], preview["published"]), (1, 1))
        request.preview_token = preview["preview_token"]
        self.assertEqual(news.cleanup_news_stories(request), {"deleted": 1})
        with news.connect_db() as connection:
            self.assertEqual({row["url"] for row in connection.execute("SELECT url FROM news_items")},
                             {published, unrelated})
            self.assertEqual([row["url"] for row in connection.execute("SELECT url FROM permanently_deleted_news")],
                             [selected])
        metadata = {"url": selected, "title": "Selected story", "snippet": "", "published_at": ""}
        with patch.object(news, "fetch_news_url_metadata", return_value=metadata):
            with self.assertRaises(HTTPException) as blocked:
                asyncio.run(news.add_news_url(news.NewsUrlInput(url=selected)))
        self.assertEqual(blocked.exception.status_code, 409)

    def test_story_range_counts_use_other_filters_and_ignore_selected_range(self):
        rows = [
            ("breaking", "2026-12-05T10:00:00-08:00", "example.com", 4),
            ("fallback", "", "example.com", 5),
            ("older", "2026-11-27T10:00:00-08:00", "example.com", 4),
            ("wrong-source", "2026-12-05T11:00:00-08:00", "example.org", 4),
            ("wrong-rank", "2026-12-05T11:00:00-08:00", "example.com", 2),
        ]
        for slug, published, source, score in rows:
            url = f"https://{source}/{slug}"
            self.insert_story(url, published_at=published, first_seen_at="2026-12-04T14:00:00-08:00", source=source)
            with news.connect_db() as connection:
                connection.execute("UPDATE news_items SET relevance_score=? WHERE url=?", (score, url))
        with patch.object(news, "now_pacific", return_value=datetime.fromisoformat("2026-12-05T12:00:00-08:00")):
            result = asyncio.run(news.get_news(
                peak="DS/I", q=None, publication=None, topic=None,
                relevance="High", story_range="breaking", sources=["example.com"], topics=None,
            ))
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["story_range_counts"], {
            "breaking": 1, "24h": 2, "48h": 2, "3d": 2, "7d": 2, "14d": 3, "30d": 3,
            "3m": 3, "older-3m": 0, "6m": 3, "year": 3, "all": 3,
        })

    def test_older_than_three_months_uses_calendar_cutoff_and_matches_count(self):
        recent = "https://example.com/recent"
        boundary = "https://example.com/cutoff"
        older = "https://example.com/older"
        self.insert_story(recent, published_at="2026-05-31T10:00:00-07:00")
        self.insert_story(boundary, published_at="2026-02-28")
        self.insert_story(older, published_at="", first_seen_at="2026-02-27T10:00:00-08:00")
        with patch.object(news, "now_pacific", return_value=datetime.fromisoformat("2026-05-31T12:00:00-07:00")):
            result = asyncio.run(news.get_news(
                peak=None, q=None, publication=None, topic=None, relevance=None,
                story_range="older-3m", sources=None, topics=None,
            ))
        self.assertEqual([item["url"] for item in result["items"]], [older])
        self.assertEqual(result["story_range_counts"]["older-3m"], 1)
        self.assertEqual(result["story_range_counts"]["3m"], 2)
        self.assertEqual(result["story_range_counts"]["24h"], 1)

    def test_news_search_resolves_publication_times_and_enforces_six_hours(self):
        now = datetime.fromisoformat("2026-12-05T12:00:00-08:00")
        items = [
            {"url": "https://example.com/boundary", "published_at": "2026-12-05T14:00:00Z"},
            {"url": "https://example.com/old", "published_at": "2026-12-05T13:59:59Z"},
            {"url": "https://example.com/future", "published_at": "2026-12-05T20:00:01Z"},
            {"url": "https://example.com/date-only", "published_at": "2026-12-05"},
            {"url": "https://example.com/unknown", "published_at": ""},
        ]

        async def metadata(url):
            return {"published_at": "2026-12-05T19:00:00Z" if url.endswith("date-only") else ""}

        with patch.object(news, "fetch_news_url_metadata", side_effect=metadata):
            accepted = asyncio.run(news.recent_news_search_items(items, now))
        self.assertEqual(accepted, [items[0], {**items[3], "published_at": "2026-12-05T19:00:00Z"}])
        for item in items:
            self.insert_story(item["url"], published_at=item["published_at"], first_seen_at=now.isoformat())
        with patch.object(news, "now_pacific", return_value=now):
            search = asyncio.run(news.get_news(
                peak=None, q="infrastructure", publication=None, topic=None,
                relevance=None, story_range="all", sources=None, topics=None,
            ))
        self.assertEqual([row["url"] for row in search["items"]], [items[0]["url"]])

    def test_summary_preview_uses_rolling_48_hours_and_preserves_peak_filter(self):
        recent = "https://example.com/recent"
        boundary = "https://example.com/boundary"
        self.insert_story(recent, published_at="2026-11-26T12:00:00-08:00")
        self.insert_story(
            boundary, published_at="", first_seen_at="2026-11-25T18:00:00-08:00",
        )
        self.insert_story(
            "https://example.com/old",
            published_at="2026-11-25T17:59:59-08:00",
            last_seen="2026-11-27T17:00:00-08:00",
        )
        self.insert_story(
            "https://example.com/other-peak",
            published_at="2026-11-27T12:00:00-08:00", peak="AI/I",
        )
        now = datetime.fromisoformat("2026-11-27T18:00:00-08:00")
        with patch.object(news, "now_pacific", return_value=now):
            preview = asyncio.run(news.get_news(
                peak="DS/I", q=None, relevance=None, topic=None,
                story_range="48h", summary_preview=True,
            ))

        self.assertEqual(set(preview["urls"]), {recent, boundary})

    def test_peak_assignment_can_be_changed(self):
        url = "https://example.com/peak-story"
        self.insert_story(
            url,
            peak="Other",
            youtube_published=1,
            youtube_video_id="video123",
            youtube_url="https://www.youtube.com/watch?v=video123",
            youtube_privacy_status="public",
            x_published=1,
            x_post_id="1900123456789",
            x_post_url="https://x.com/i/web/status/1900123456789",
        )
        result = asyncio.run(news.update_news_peak(news.NewsPeakInput(url=url, peak="AI/I")))
        self.assertEqual(result["peak"], "AI/I")
        with news.connect_db() as connection:
            row = connection.execute(
                "SELECT peak,youtube_published,youtube_video_id,x_published,x_post_id FROM news_items WHERE url=?",
                (url,),
            ).fetchone()
        self.assertEqual(row["peak"], "AI/I")
        self.assertEqual(row["youtube_published"], 1)
        self.assertEqual(row["youtube_video_id"], "video123")
        self.assertEqual(row["x_published"], 1)
        self.assertEqual(row["x_post_id"], "1900123456789")

    def test_peak_assignment_rejects_unknown_peak(self):
        self.insert_story("https://example.com/invalid-peak")
        with self.assertRaises(news.HTTPException) as error:
            asyncio.run(news.update_news_peak(news.NewsPeakInput(url="https://example.com/invalid-peak", peak="Unknown")))
        self.assertEqual(error.exception.status_code, 400)

    def test_unpublished_story_can_be_deleted(self):
        url = "https://example.com/unpublished-story"
        self.insert_story(url)
        result = asyncio.run(news.delete_news_story(news.NewsDeleteInput(url=url)))
        self.assertEqual(result["status"], "deleted")
        with news.connect_db() as connection:
            row = connection.execute("SELECT url FROM news_items WHERE url=?", (url,)).fetchone()
        self.assertIsNone(row)

    def test_published_story_cannot_be_deleted(self):
        for suffix, metadata in (
            ("youtube", {"youtube_published": 1}),
            ("x", {"x_published": 1}),
        ):
            with self.subTest(service=suffix):
                url = f"https://example.com/published-{suffix}"
                self.insert_story(url, **metadata)
                with self.assertRaises(news.HTTPException) as error:
                    asyncio.run(news.delete_news_story(news.NewsDeleteInput(url=url)))
                self.assertEqual(error.exception.status_code, 409)
                with news.connect_db() as connection:
                    row = connection.execute("SELECT url FROM news_items WHERE url=?", (url,)).fetchone()
                self.assertIsNotNone(row)

    def test_deduplicate_preserves_x_publication_metadata_from_removed_copy(self):
        keep_url = "https://example.com/story?source=short"
        remove_url = "https://example.net/story?source=long"
        self.insert_story(keep_url, snippet="short")
        self.insert_story(
            remove_url,
            snippet="a much longer snippet, so this duplicate becomes the survivor",
            x_published=1,
            x_post_id="1900123456789",
            x_post_url="https://x.com/i/web/status/1900123456789",
            x_published_at="2026-10-11T11:00:00-07:00",
            youtube_published=1,
            youtube_video_id="youtube123",
            youtube_url="https://youtu.be/youtube123",
            youtube_published_at="2026-10-11T11:05:00-07:00",
            youtube_privacy_status="public",
        )

        result = asyncio.run(news.deduplicate_news())

        self.assertEqual(result["removed"], 1)
        with news.connect_db() as connection:
            row = dict(connection.execute("SELECT * FROM news_items").fetchone())
        self.assertEqual(row["url"], remove_url)
        self.assertEqual(row["x_published"], 1)
        self.assertEqual(row["x_post_id"], "1900123456789")
        self.assertEqual(row["x_post_url"], "https://x.com/i/web/status/1900123456789")
        self.assertEqual(row["x_published_at"], "2026-10-11T11:00:00-07:00")
        self.assertEqual(row["youtube_video_id"], "youtube123")

    def test_url_normalization_migration_preserves_x_and_youtube_metadata(self):
        self.insert_story(
            "https://www.example.com/story?utm_source=old",
            x_published=1,
            x_post_id="1900123456789",
            x_post_url="https://x.com/i/web/status/1900123456789",
            x_published_at="2026-10-11T11:00:00-07:00",
            youtube_published=1,
            youtube_video_id="youtube123",
            youtube_url="https://youtu.be/youtube123",
            youtube_published_at="2026-10-11T11:05:00-07:00",
            youtube_privacy_status="public",
        )
        self.insert_story(
            "https://example.com/story?utm_campaign=new",
            snippet="a later but unpublished copy",
            last_seen="2026-10-11T12:00:00-07:00",
        )
        with news.connect_db() as connection:
            connection.execute("DELETE FROM news_meta WHERE key='url_normalization_version'")

        with news.connect_db() as connection:
            rows = [dict(row) for row in connection.execute("SELECT * FROM news_items")]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://example.com/story")
        self.assertEqual(rows[0]["x_post_id"], "1900123456789")
        self.assertEqual(rows[0]["youtube_video_id"], "youtube123")


    def test_publication_filter_only_counts_complete_youtube_and_x_workflow(self):
        self.insert_story(
            "https://example.com/published",
            youtube_published=1,
            youtube_video_id="video123",
            youtube_url="https://www.youtube.com/watch?v=video123",
            youtube_published_at="2026-10-12T10:00:00-07:00",
            youtube_privacy_status="public",
            x_published=1,
            x_post_id="1900123456789",
            x_post_url="https://x.com/i/web/status/1900123456789",
            x_published_at="2026-10-12T10:01:00-07:00",
        )
        self.insert_story(
            "https://example.com/youtube-only",
            youtube_published=1,
            youtube_video_id="video456",
            youtube_url="https://www.youtube.com/watch?v=video456",
            youtube_privacy_status="public",
        )
        self.insert_story("https://example.com/not-published")

        published = asyncio.run(news.get_news(peak=None, q=None, topic=None, relevance=None, story_range="all", publication="Published"))
        not_published = asyncio.run(news.get_news(peak=None, q=None, topic=None, relevance=None, story_range="all", publication="Not published"))

        self.assertEqual([item["url"] for item in published["items"]], ["https://example.com/published"])
        self.assertEqual(
            {item["url"] for item in not_published["items"]},
            {"https://example.com/youtube-only", "https://example.com/not-published"},
        )

    def test_saved_x_record_is_the_status_returned_for_page_reload(self):
        self.insert_story("https://example.com/story")
        request = news.NewsXPublishedInput(
            url="https://www.example.com/story?utm_source=feed",
            post_id="1900123456789",
            post_url="https://x.com/i/web/status/1900123456789",
        )

        saved = asyncio.run(news.mark_news_x_published(request))
        feed = asyncio.run(news.get_news(peak=None, q=None, topic=None, relevance=None, story_range="all"))

        self.assertEqual(saved["status"], "saved")
        self.assertEqual(feed["items"][0]["x_published"], 1)
        self.assertEqual(feed["items"][0]["x_post_id"], "1900123456789")
        self.assertEqual(feed["items"][0]["x_post_url"], request.post_url)

    def test_x_status_save_can_be_retried_without_calling_x_publish_again(self):
        self.insert_story("https://example.com/story")
        request = news.NewsXPublishedInput(
            url="https://example.com/story",
            post_id="1900123456789",
            post_url="https://x.com/i/web/status/1900123456789",
        )
        real_connect_db = news.connect_db
        with patch.object(news, "connect_db", side_effect=sqlite3.OperationalError("temporary database error")):
            with self.assertRaises(sqlite3.OperationalError):
                asyncio.run(news.mark_news_x_published(request))

        retried = asyncio.run(news.mark_news_x_published(request))
        self.assertEqual(retried["status"], "saved")
        with patch.object(news, "connect_db", side_effect=real_connect_db):
            feed = asyncio.run(news.get_news(peak=None, q=None, topic=None, relevance=None, story_range="all"))
        self.assertEqual(feed["items"][0]["x_post_id"], "1900123456789")

    def test_browser_retry_saves_the_confirmed_post_and_blocks_reposting(self):
        with open("app/options/static/app.js", encoding="utf-8") as source:
            script = source.read()

        self.assertIn("const X_PENDING_STORAGE_KEY='rhtc_x_publish_pending_v1'", script)
        self.assertIn("if(pending?.stage==='saved'){return await savePendingXPost(card,pending)}", script)
        save_function = script.split("async function savePendingXPost", 1)[1].split("function restorePendingXPost", 1)[0]
        self.assertIn("/options/api/news/x-published", save_function)
        self.assertNotIn("/options/api/x/publish", save_function)
        self.assertIn("container.querySelectorAll('.news-item').forEach(restorePendingXPost)", script)
        self.assertIn("xPublished=Boolean(Number(item.x_published))", script)
        self.assertIn("if(pending){restorePendingXPost(card);return false}", script)
        self.assertIn("form.append('story_url',story.url)", script)
        self.assertIn("await publishNewsStoryToX(refreshed,refreshedButton)", script)
        self.assertIn("toast('X post confirmed and saved.')", script)


if __name__ == "__main__":
    unittest.main()



def test_deduplication_stream_reports_work_before_final_count():
    observed = Event()

    def cleanup(report, *, scan_only):
        assert scan_only is False
        report("removing", 2, 0)
        assert observed.wait(timeout=5)
        return {"status": "complete", "removed": 2}

    async def read_progress():
        response = await news.deduplicate_news(progress=True)
        events = []
        async for line in response.body_iterator:
            event = json.loads(line)
            events.append(event)
            if event["status"] == "removing":
                assert event["count"] == 2
                observed.set()
        return events

    with patch.object(news, "remove_duplicate_news", side_effect=cleanup):
        events = asyncio.run(read_progress())
    assert events[-1] == {"status": "complete", "removed": 2}
