import os
import json
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from pathlib import Path
from app.options import news


class NewsSourceManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"RHTC_DATA_DIR": self.temp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_expanded_registry_and_persistent_controls(self):
        sources = {x["domain"]: x for x in news.news_sources()["sources"]}
        self.assertEqual(len(news.CURATED_NEWS_DOMAINS), 29)
        self.assertEqual(len(sources), 35)
        self.assertIn("usaspending.gov", sources)
        self.assertIn("lda.gov", sources)
        self.assertIn("sec.gov", sources)
        self.assertEqual(sources["sec.gov"]["periods"]["1"]["api_cost"], 0.0)
        self.assertIn('govinfo.gov', sources)
        self.assertIn("Preprint", sources["arxiv.org"]["credibility"])
        news.update_news_source("asml.com", news.NewsSourceSettings(enabled=False, peak="AI/I", credibility="Corporate disclosure"))
        sources = {x["domain"]: x for x in news.news_sources()["sources"]}
        self.assertEqual(sources["asml.com"]["enabled"], 0)
        self.assertEqual(sources["asml.com"]["credibility"], "Corporate disclosure")
        self.assertEqual(news.source_domain("www.asml.com", sources), "asml.com")
        self.assertEqual(news.source_domain("fakeasml.com", sources), "fakeasml.com")

    def test_source_telemetry_windows_and_unknown_costs(self):
        with closing(news.connect_db()) as conn:
            news.source_event(conn, "asml.com", retrieved=4, high=2, irrelevant=1, duplicates=1, successes=1)
            news.source_event(conn, "asml.com", attempts=2, failures=1, elapsed_ms=400)
            with patch.object(news.time, "time", return_value=news.time.time()-2*86400):
                news.source_event(conn, "asml.com", retrieved=6, high=3)
            conn.commit()
        source = next(x for x in news.news_sources()["sources"] if x["domain"]=="asml.com")
        self.assertEqual(source["periods"]["1"]["retrieved"], 4)
        self.assertEqual(source["periods"]["7"]["retrieved"], 10)
        self.assertEqual(source["periods"]["1"]["high_pct"], 50)
        self.assertEqual(source["periods"]["1"]["duplicates_pct"], 25)
        self.assertEqual(source["periods"]["1"]["avg_ms"], 200)
        self.assertIsNone(source["periods"]["1"]["api_cost"])

    def test_add_source_persists_and_rejects_duplicates(self):
        from fastapi import HTTPException
        data = news.NewNewsSource(url="https://www.example.org/news", enabled=True, peak="AI/I", credibility="Editorial source")
        self.assertEqual(news.add_news_source(data)["domain"], "example.org")
        sources = {x["domain"]: x for x in news.news_sources()["sources"]}
        self.assertEqual(sources["example.org"]["enabled"], 1)
        self.assertEqual(sources["example.org"]["peak"], "AI/I")
        with self.assertRaises(HTTPException) as duplicate:
            news.add_news_source(data)
        self.assertEqual(duplicate.exception.status_code, 409)
        for url in ("file:///etc/passwd", "http://127.0.0.1", "https://user:pass@example.com", "http://localhost"):
            with self.assertRaises(HTTPException) as invalid:
                news.add_news_source(news.NewNewsSource(url=url, enabled=True, peak="All", credibility="Editorial source"))
            self.assertEqual(invalid.exception.status_code, 422)

    def test_newsroom_discovery_rejects_unrelated_hosts_and_article_paths(self):
        items = [{"url": "https://fakeexample.com/news"},
                 {"url": "https://example.com/news/article-about-a-product"},
                 {"url": "https://investors.example.com/news-releases"}]
        self.assertEqual(news.choose_newsroom(items, "https://www.example.com"), "https://investors.example.com/news-releases")
        self.assertEqual(news.choose_newsroom(items[:2], "https://example.com"), "")
        self.assertEqual(news.choose_newsroom(items, "http://127.0.0.1"), "")

    def test_watchlist_targets_deduplicate_accounts(self):
        with patch("app.options.api.read_watchlist", return_value=[
            {"symbol": "MU", "peak": "AI/I"}, {"symbol": "MU", "peak": "AI/I"},
            {"symbol": "OKLO", "peak": "EFM/I"}]):
            self.assertEqual(news.watchlist_newsroom_targets(), {"MU": "AI/I", "OKLO": "EFM/I"})


    def test_corporate_target_resolution_and_disabled_sources(self):
        with closing(news.connect_db()) as conn:
            for symbol, company, domain in (("NOC","Northrop Grumman","northropgrumman.com"),("AVAV","AeroVironment","avinc.com")):
                conn.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",
                    (symbol,company,"https://"+domain,"https://"+domain+"/news",domain,0))
            matched, all_targets = news.corporate_targets(conn, {"northropgrumman.com":True,"avinc.com":False}, "noc")
            self.assertEqual([r["symbol"] for r in matched], ["NOC"])
            self.assertEqual(matched, all_targets)
            self.assertEqual(news.corporate_targets(conn, {"northropgrumman.com":True}, "Northrop Grumman")[0], matched)

    def test_corporate_structured_news_and_rss_backfill(self):
        from datetime import datetime, timedelta, timezone
        import json
        stamp = (datetime.now(timezone.utc)-timedelta(days=20)).isoformat()
        page = news.CorporatePage()
        page.feed('<link type="application/rss+xml" href="/rss"><script type="application/ld+json">' +
                  json.dumps({"@graph":[{"@type":"NewsArticle","headline":"Company announcement","url":"/news/announcement","datePublished":stamp}]}) +
                  '</script>')
        self.assertEqual(page.feeds, ["/rss"])
        self.assertEqual(page.articles[0]["title"], "Company announcement")
        rss = ('<rss><channel><item><title>Company announcement</title><link>https://example.org/news/announcement</link>'
               '<pubDate>'+stamp+'</pubDate></item></channel></rss>').encode()
        result = news.parse_curated_feed(rss, "https://example.org/rss", stamp, corporate=True)
        self.assertEqual(len(result), 1)
        self.assertEqual(news.parse_curated_feed(rss, "https://example.org/rss", stamp), [])

    def test_corporate_ticker_search_matches_registered_domain_and_company(self):
        import asyncio
        published = news.now_pacific().isoformat()
        with closing(news.connect_db()) as conn:
            conn.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",
                ("NOC","Northrop Grumman","https://northropgrumman.com","https://northropgrumman.com/news","northropgrumman.com",0))
            for domain,title in (("news.northropgrumman.com","Company announcement"),("example.org","Northrop Grumman wins contract"),("other.org","Unrelated item")):
                conn.execute("INSERT INTO news_items(url,title,source,published_at,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?)",
                    ("https://"+domain+"/news",title,domain,published,published,published))
            conn.commit()
        result = asyncio.run(news.get_news(peak=None,q="NOC",publication=None,topic=None,relevance=None,story_range="all",summary_preview=True))
        self.assertEqual(set(result["urls"]), {"https://news.northropgrumman.com/news","https://example.org/news"})

    def test_scan_activity_events_and_status(self):
        from unittest.mock import patch
        with patch.object(news, "NEWS_SCAN_ACTIVITY", {"status":"scanning","run_id":"test","events":[]}):
            news.news_scan_event("NOC: retrieving newsroom")
            news.news_scan_event("NOC: 2 articles retrieved", "success")
            activity = news.news_scan_status()["activity"]
            self.assertEqual(activity["run_id"], "test")
            self.assertEqual(len(activity["events"]), 2)
            self.assertEqual(activity["events"][1]["level"], "success")
            news.NEWS_SCAN_ACTIVITY["status"] = "completed"
            news.news_scan_event("unexpected")
            self.assertEqual(len(activity["events"]), 2)

    def test_scan_activity_log_bounded(self):
        with patch.object(news, "NEWS_SCAN_ACTIVITY", {"status":"scanning","events":[]}):
            for i in range(650):
                news.news_scan_event(str(i))
            self.assertEqual(len(news.NEWS_SCAN_ACTIVITY["events"]), 600)
            self.assertEqual(news.NEWS_SCAN_ACTIVITY["events"][0]["message"], "50")

    def test_scan_activity_dialog_markup(self):
        root = Path(__file__).resolve().parents[1]/"app/options"
        template = (root/"templates/index.html").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        script = (root/"static/app.js").read_text()
        for name in ("news-scan-activity","news-scan-log","news-scan-results","news-scan-activity-reopen"):
            self.assertEqual(template.count('id="'+name+'"'), 1)
        self.assertIn('<button class="source-pill news-status" id="news-scan-activity-reopen"', template)
        self.assertIn('id="news-scan-state"', template)
        self.assertNotIn('type="button">Scan activity</button>', template)
        self.assertIn("updateNewsActivityIndicator", script)
        self.assertIn("pollNewsScanActivity", script)
        self.assertIn("log.scrollTop=log.scrollHeight", script)
        self.assertIn("window.rhtcScanNews", manager_script)

    def test_compact_news_dashboard_header(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        self.assertEqual(template.count('id="dashboard-logout"'), 1)
        self.assertEqual(template.count('id="scan-news"'), 1)
        self.assertIn('dashboard-navigation"><button class="source-pill masthead-button" id="scan-news"', template)
        self.assertIn('APIs">SCAN</button><button class="source-pill news-status" id="news-scan-activity-reopen"', template)
        self.assertIn('class="dashboard-utility-controls"><div class="guide-menu-wrap">', template)
        self.assertIn('>☀</button></div><button class="source-pill masthead-button" id="manage-symbols"', template)
        self.assertIn('>Re-build topics</button><button class="news-search-submit news-relevance-btn"', template)
        self.assertIn('>Re-rank relevance</button><button class="news-search-submit news-dedupe-btn"', template)
        self.assertNotIn('class="news-feed-heading"', template)
        self.assertIn('</span></button><button class="source-pill masthead-button" id="dashboard-logout"', template)
        self.assertIn('>Remove Irrelevant Stories</button><button class="news-search-submit" id="reclassify-other"', template)
        self.assertNotIn('id="cleanup-low-credibility"', template)
        self.assertNotIn('id="cleanup-low-medium-relevance"', template)
        self.assertIn('id="open-news-sources" title="Open News Source Manager">Three Peaks Research</button>', template)
        self.assertNotIn('<h1>News Feed</h1>', template)
        self.assertNotIn('class="eyebrow news-research-title"', template)
        self.assertIn('aria-label="News Feed"', template)

    def test_reprocess_topics_and_relevance_all_or_selected(self):
        import asyncio
        from pydantic import ValidationError

        selected = "https://example.org/selected"
        other = "https://example.org/other"
        manual = "https://example.org/manual"
        stamp = news.now_pacific().isoformat()
        with closing(news.connect_db()) as conn, conn:
            for url, title, override, score, rank_override in (
                (selected, "DRAM manufacturing expands for $NVDA", "", 0, None),
                (other, "OPEC raises oil production forecast", "", 0, None),
                (manual, "OPEC expands production for $NVDA", "Manual topic", 1, 1),
            ):
                conn.execute(
                    """INSERT INTO news_items(url,title,source,first_seen_at,last_seen_at,
                       topic,topic_override,relevance_score,relevance_override,topic_classified_hash,topic_ai_hash)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (url,title,"example.org",stamp,stamp,override or "Stale topic",
                     override,score,rank_override,"old","old"),
                )

        def rows():
            with closing(news.connect_db()) as conn:
                return {r["url"]: dict(r) for r in conn.execute("SELECT * FROM news_items")}

        with self.assertRaises(ValidationError):
            news.NewsReprocessInput(urls=[])
        scope = news.NewsReprocessInput(urls=[selected, selected, manual, "https://example.org/missing"])
        with patch.object(news, "news_watchlist_symbols", return_value={"NVDA"}):
            ranked = asyncio.run(news.scan_news_relevance(scope))
            rebuilt = asyncio.run(news.scan_news_topics(scope))
            self.assertEqual((ranked["ranked"], ranked["manual_preserved"], ranked["missing"]), (1, 1, 1))
            self.assertEqual((rebuilt["rebuilt"], rebuilt["changed"], rebuilt["manual_preserved"], rebuilt["missing"]), (1, 1, 1, 1))
            current = rows()
            self.assertEqual(current[selected]["relevance_score"], 5)
            self.assertEqual(current[selected]["topic"], "Semiconductors & Memory")
            self.assertEqual(current[selected]["topic_ai_hash"], "")
            self.assertEqual(current[other]["relevance_score"], 0)
            self.assertEqual(current[other]["topic"], "Stale topic")
            self.assertEqual(current[manual]["topic"], "Manual topic")
            self.assertEqual(current[manual]["relevance_score"], 1)
            ranked = asyncio.run(news.scan_news_relevance())
            rebuilt = asyncio.run(news.scan_news_topics())
            self.assertEqual((ranked["ranked"], rebuilt["rebuilt"]), (2, 2))
            self.assertEqual(rebuilt["changed"], 1)
            current = rows()
            self.assertEqual(current[other]["topic"], "Oil & Gas")
            self.assertEqual(current[other]["relevance_score"],
                             news.rank_news_relevance(current[other]["title"], "", {"NVDA"}))
            self.assertEqual(current[manual]["topic"], "Manual topic")
            self.assertEqual(current[manual]["relevance_score"], 1)

    def test_corporate_health_persistence_and_priority(self):
        with closing(news.connect_db()) as conn:
            for symbol in ("AAA","ZZZ"):
                domain = symbol.lower()+".example.org"
                conn.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",
                    (symbol,symbol,"https://"+domain,"https://"+domain+"/news",domain,0))
            news.save_corporate_health(conn,{"symbol":"AAA"},"successful","","RSS/Atom","https://aaa.example.org/rss",3)
            news.save_corporate_health(conn,{"symbol":"ZZZ"},"failed","HTTP 503","","",0)
            news.save_corporate_health(conn,{"symbol":"ZZZ"},"extraction_failed","Missing metadata","","",0)
            health = conn.execute("SELECT * FROM corporate_retrieval_health WHERE symbol='ZZZ'").fetchone()
            self.assertEqual(health["consecutive_failures"],2)
            self.assertEqual(health["reason"],"Missing metadata")
            _, rows = news.corporate_targets(conn,{"aaa.example.org":True,"zzz.example.org":True})
            self.assertEqual([r["symbol"] for r in rows],["ZZZ","AAA"])
            news.save_corporate_health(conn,{"symbol":"ZZZ"},"no_recent","","RSS/Atom","https://zzz.example.org/rss",0)
            self.assertEqual(conn.execute("SELECT consecutive_failures FROM corporate_retrieval_health WHERE symbol='ZZZ'").fetchone()[0],0)

    def test_corporate_open_graph_metadata(self):
        page = news.CorporatePage()
        page.feed('<meta property="og:title" content="A release"><meta property="article:published_time" content="2026-11-29T12:00:00Z"><meta property="og:url" content="/news/release">')
        result = news.corporate_page_articles(page,"https://example.org/news/release")
        self.assertEqual(result[0]["title"],"A release")
        self.assertEqual(result[0]["url"],"https://example.org/news/release")
        self.assertEqual(result[0]["date"],"2026-11-29T12:00:00+00:00")

    def test_corporate_embedded_json_and_article_dates(self):
        page = news.CorporatePage()
        page.feed('<script id="__NEXT_DATA__" type="application/json">{"props":{"items":[{"title":"Company opens plant","publishDate":"November 29, 2026","path":"/news/company-opens-plant"}]}}</script>')
        items = news.corporate_page_articles(page, "https://example.org/news")
        self.assertEqual(items[0]["url"], "https://example.org/news/company-opens-plant")
        self.assertEqual(items[0]["date"], "2026-11-29T00:00:00+00:00")
        page = news.CorporatePage()
        page.feed('<h1>Plant opening</h1><time datetime="2026-11-29">November 29</time>')
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news/plant-opening")[0]["title"], "Plant opening")
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news"), [])
        self.assertFalse(news.corporate_article_path("https://example.org/news/media-contacts.html"))
        self.assertFalse(news.corporate_article_path("https://example.org/media/annual-report.ashx"))
        self.assertTrue(news.corporate_article_path("https://example.org/news/news-details/2026/new-plant/default.aspx"))

    def test_visible_date_and_feed_discovery(self):
        page = news.CorporatePage()
        page.feed('<h1>New facility</h1><div class="module_date">November 29, 2026</div><a href="/rss/news.xml">RSS</a>')
        items = news.corporate_page_articles(page, "https://example.org/news/new-facility")
        self.assertEqual(items[0]["date"], "2026-11-29T00:00:00+00:00")
        self.assertEqual(page.feeds, ["/rss/news.xml"])
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news"), [])
        page.feed('<span class="release-date">November 28, 2026</span>')
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news/new-facility"), [])

    def test_corporate_recovery_history(self):
        with closing(news.connect_db()) as conn:
            conn.executemany("INSERT INTO corporate_recovery_events VALUES(?,?,?,?,?,?,?)", [
                ("AAA", 100, "extraction_failed", "", "", 0, 100),
                ("AAA", 200, "successful", "extraction_failed", "RSS", 3, 200),
                ("BBB", 200, "no_recent", "", "RSS", 0, 300)])
            summary = news.corporate_recovery_summary(conn, 0)
            self.assertEqual(summary["attempts"], 3)
            self.assertEqual(summary["failures"], 1)
            self.assertEqual(summary["recoveries"], 1)
            self.assertEqual(summary["article_candidates"], 3)
            self.assertEqual(news.corporate_recovery_summary(conn, 150)["failures"], 0)

    def test_endpoint_budget_reserves_alternative_time(self):
        self.assertEqual(news.corporate_endpoint_budget(35, True), 12)
        self.assertEqual(news.corporate_endpoint_budget(35), 7)
        self.assertEqual(news.corporate_endpoint_budget(3, True), 3)
        self.assertEqual(news.corporate_endpoint_budget(-1), 0)

    def test_recovery_candidates_are_bounded_and_official(self):
        target = {"symbol": "AAA", "domain": "example.org"}
        results = [{"url": u} for u in (
            "https://evil.example.net/news/release",
            "https://example.org.evil.net/news/release",
            "http://example.org/news/release",
            "https://example.org/news/annual-report.pdf",
            "https://example.org/news/one",
            "https://example.org/news/one",
            "https://example.org/news/two",
            "https://example.org/news/three",
            "https://example.org/news/four")]
        self.assertEqual(news.corporate_recovery_candidates(target, results), [
            "https://example.org/news/one", "https://example.org/news/two", "https://example.org/news/three"])

    def test_platform_card_adapter_requires_local_date_and_single_headline(self):
        fixtures = [
            ("Q4", "module-news module-item"),
            ("Notified", "nir-news-item"),
            ("Adobe Experience Manager", "cmp-teaser"),
            ("Drupal", "views-row"),
            ("WordPress", "wp-block-post"),
        ]
        for platform, classes in fixtures:
            with self.subTest(platform=platform):
                page = news.CorporatePage()
                page.feed(f'<div class="{classes}"><a href="/news/release-one">Company announces new production facility</a><time datetime="2026-11-29">November 29, 2026</time></div>')
                rows = news.corporate_page_articles(page, "https://example.org/news")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["url"], "https://example.org/news/release-one")
                self.assertIn(platform, page.platforms)
        page = news.CorporatePage()
        page.feed('<article><a href="/news/one">Company opens production facility</a><a href="/news/two">Company announces second project</a><time datetime="2026-11-29">November 29, 2026</time></article>')
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news"), [])

    def test_recovery_listing_priority_and_explicit_boeing_alias(self):
        target = {"symbol": "BA", "domain": "boeing.com"}
        results = [{"url": u} for u in (
            "https://boeing.mediaroom.com/news-releases-statements/2026-release",
            "https://boeing.mediaroom.com/rss-feeds",
            "https://other.mediaroom.com/news/releases",
        )]
        self.assertEqual(news.corporate_recovery_candidates(target, results)[0], "https://boeing.mediaroom.com/rss-feeds")
        self.assertFalse(news.corporate_domain_allowed("other.mediaroom.com", "boeing.com", "BA"))
        self.assertFalse(news.corporate_domain_allowed("boeing.mediaroom.com", "example.org", "AAA"))

    def test_official_alias_attribution_and_disabled_owner(self):
        corporate = [{"symbol": "BA", "domain": "boeing.com"}, {"symbol": "AMZN", "domain": "amazon.com"}]
        registered = {"boeing.com": False, "amazon.com": True}
        owner = news.corporate_source_domain("boeing.mediaroom.com", corporate, registered)
        self.assertEqual(owner, "boeing.com")
        self.assertFalse(registered[owner])
        self.assertEqual(news.corporate_source_domain("aboutamazon.com", corporate, registered), "amazon.com")
        self.assertEqual(news.corporate_source_domain("other.mediaroom.com", corporate, registered), "other.mediaroom.com")

    def test_q4_literal_state_and_feed_discovery(self):
        page = news.CorporatePage()
        page.feed('<script src="https://example.org/q4inc.js"></script><script>window.pressReleases = [{"Title":"Company announces production facility","PressReleaseDate":"11/29/2026 10:00 AM","Link":"/news/news-details/2026/production-facility/default.aspx"}];</script>')
        articles = news.corporate_page_articles(page, "https://example.org/news/")
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["date"], "2026-11-29T10:00:00+00:00")
        page.feeds.append("https://unrelated.example.net/rss")
        feeds = news.corporate_platform_feed_candidates(page, "https://example.org/English/news/")
        self.assertIn("https://example.org/rss/PressRelease.aspx", feeds)
        self.assertIn("https://example.org/English/rss/PressRelease.aspx", feeds)
        self.assertFalse(any("unrelated" in url for url in feeds))

    def test_corporate_non_news_navigation_rejected(self):
        for path in ("/newsroom/podcasts", "/-/media/company/report.pdff", "/news/social_media.html", "/news/media-contacts", "/news-events/presentations/"):
            self.assertFalse(news.corporate_article_path("https://example.org"+path))
        self.assertTrue(news.corporate_article_path("https://example.org/news/press-release-details/2026/new-facility/default.aspx"))

    def test_aem_publication_date_metadata(self):
        page = news.CorporatePage()
        page.feed('<div class="cmp-teaser"><h1>Company expands clean energy production</h1><meta name="publish_date" content="2026-11-29"></div>')
        self.assertEqual(len(news.corporate_page_articles(page, "https://example.org/news/2026/11/expansion.html")), 1)
        page = news.CorporatePage()
        page.feed('<div class="cmp-news"><h1>Company expands clean energy production</h1></div>')
        self.assertEqual(len(news.corporate_page_articles(page, "https://example.org/news/2026/11/29/expansion.html")), 1)
        self.assertEqual(news.corporate_page_articles(page, "https://example.org/news/2026/11/expansion.html"), [])

    def test_wordpress_public_api_parser(self):
        page = news.CorporatePage()
        page.feed('<script src="/wp-content/theme.js"></script>')
        urls = news.corporate_wordpress_candidates(page, "https://example.org/news")
        self.assertEqual(len(urls), 1)
        self.assertTrue(urls[0].startswith("https://example.org/wp-json/wp/v2/posts?"))
        rows = news.corporate_wordpress_articles([{"link":"https://example.org/news/one","title":{"rendered":"Company announces facility"},"date":"2026-11-29T10:00:00","excerpt":{"rendered":"Details"}}, {"title":"invalid"}])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Company announces facility")

    def test_editorial_dateline_and_no_guessed_date(self):
        url = "https://example.org/news/2026/11/expansion.html"
        page = news.CorporatePage()
        page.feed('<main><h1>Company expands production</h1><p>BALTIMORE, MD — November 29, 2026</p></main>')
        rows = news.corporate_page_articles(page, url)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["date"].startswith("2026-11-29"))
        page = news.CorporatePage()
        page.feed('<main><h1>Company expands production</h1><p>Work begins November 29, 2026.</p></main>')
        self.assertEqual(news.corporate_page_articles(page, url), [])
        page = news.CorporatePage()
        page.feed('<main><h1>Company expands production</h1><p>Published on November 29, 2026</p><p>Published on November 28, 2026</p></main>')
        self.assertEqual(news.corporate_page_articles(page, url), [])

    def test_recovery_respects_host_backoff_and_wordpress_utc(self):
        target = {"symbol": "AAA", "domain": "example.org", "blocked_hosts": {"example.org"}}
        self.assertEqual(news.corporate_recovery_candidates(target, [{"url":"https://example.org/news/one"}]), [])
        rows = news.corporate_wordpress_articles([{"link":"https://example.org/news/one","title":{"rendered":"Company announces facility"},"date":"2026-11-29T10:00:00","date_gmt":"2026-11-29T18:00:00","excerpt":None}])
        self.assertEqual(rows[0]["date"], "2026-11-29T18:00:00")
        self.assertEqual(rows[0]["snippet"], "")

    def test_full_scan_coverage_reconciliation(self):
        with news.closing(news.connect_db()) as connection:
            now = int(news.time.time())
            news.record_corporate_coverage(connection, now, {"successful": 122, "no_recent":31, "extraction_failed":51, "failed":30}, 34)
            rows = news.corporate_coverage_history(connection, now, now)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["total"], 234)
            self.assertEqual(rows[0]["successful"] + rows[0]["no_recent"] + rows[0]["extraction_failed"] + rows[0]["failed"], 234)
            self.assertEqual(rows[0]["restricted"], 34)
            self.assertEqual(news.corporate_coverage_history(connection, now+1), [])

    def test_issuer_specific_newsroom_registry(self):
        self.assertTrue(news.corporate_domain_allowed("unusual-machines-inc.suite.accessnewswire.com", "unusualmachines.com", "UMAC"))
        self.assertFalse(news.corporate_domain_allowed("another.suite.accessnewswire.com", "unusualmachines.com", "UMAC"))
        self.assertFalse(news.corporate_domain_allowed("unusual-machines-inc.suite.accessnewswire.com", "example.com", "AAA"))
        self.assertTrue(news.corporate_listing_path("https://pr.tsmc.com/english/latest-news"))
        self.assertTrue(news.corporate_date("2026/11/17").startswith("2026-11-17"))
        self.assertIn("https://investors.exeloncorp.com/rss/news-releases.xml", news.CORPORATE_OFFICIAL_ENDPOINTS["EXC"])

    def test_corporate_feed_recovers_bare_ampersand_and_requires_article_url(self):
        published = news.datetime.now(news.timezone.utc).isoformat()
        root = news.corporate_feed_root(f"""<rss><channel>
          <item><title>Operations &amp; Research & Development</title>
            <link>https://example.org/news/release?id=4&amp;lang=en</link>
            <pubDate>{published}</pubDate><description><![CDATA[A & B]]></description></item>
          <item><title>Missing article link</title><pubDate>{published}</pubDate></item>
        </channel></rss>""".encode())
        items = news.curated_feed_items(root, "https://example.org/rss.xml", published, corporate=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Operations & Research & Development")
        self.assertEqual(items[0]["snippet"], "A & B")
        self.assertEqual(items[0]["url"], "https://example.org/news/release?id=4&lang=en")

    def test_corporate_listing_table_and_issuer_article_routes(self):
        page = news.CorporatePage()
        page.feed('<table><tr><td>10/27/26</td><td><a href="/news-releases/news-release-details/results">Hubbell reports results</a></td></tr></table>')
        items = news.corporate_page_articles(page, "https://hubbell.gcs-web.com/news-releases")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["date"].startswith("2026-10-27"))
        uec = "https://www.uraniumenergy.com/news/releases/index.php"
        self.assertTrue(news.corporate_listing_path(uec))
        self.assertTrue(news.corporate_article_path(uec + "?content_id=1143"))
        page = news.CorporatePage()
        page.feed('<div class="news-line-item"><a href="index.php?content_id=1143">'
                  '<div class="news-date">Nov 5, 2026</div><div class="news-title">Uranium Energy reports results</div></a></div>')
        items = news.corporate_page_articles(page, "https://www.uraniumenergy.com/news/releases/2026/")
        self.assertEqual(items[0]["title"], "Uranium Energy reports results")
        self.assertTrue(items[0]["date"].startswith("2026-11-05"))
        enb = "https://www.enbridge.com/media-center/news/details"
        self.assertFalse(news.corporate_article_path(enb))
        self.assertTrue(news.corporate_article_path(enb + "?id=123894"))

    def test_manual_newsroom_retest_saves_only_issuer_url_and_honors_cooldown(self):
        import asyncio
        from fastapi import HTTPException

        with closing(news.connect_db()) as connection:
            connection.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",
                               ("AEE", "Ameren", "https://ameren.com", "", "ameren.com", 0))
            connection.execute("INSERT INTO news_source_settings VALUES(?,?,?,?)",
                               ("ameren.com", 1, "EFM/I", "Corporate primary source"))
            connection.execute("INSERT INTO corporate_host_backoff VALUES(?,?,?)",
                               ("AEE", "ameren.mediaroom.com", int(news.time.time())+3600))
            connection.commit()

        async def run():
            with self.assertRaises(HTTPException) as invalid:
                await news.retest_watchlist_newsroom("AEE", news.NewsroomRetestInput(url="https://another.mediaroom.com/news"))
            self.assertEqual(invalid.exception.status_code, 422)
            url = "https://ameren.mediaroom.com/news-releases?pagetemplate=rss"
            result = await news.retest_watchlist_newsroom("AEE", news.NewsroomRetestInput(url=url))
            self.assertEqual(result["status"], "deferred")
            self.assertEqual(len(result["attempts"]), 1)
            self.assertEqual(result["url"], url)
            with closing(news.connect_db()) as connection:
                matched, _ = news.corporate_targets(connection, {"ameren.com": True}, "AEE")
                self.assertEqual(matched[0]["newsroom"], url)
                self.assertTrue(matched[0]["manual_newsroom"])

        with patch.object(news, "SCAN_LOCK", asyncio.Lock()), patch.object(news, "corporate_public_url", return_value=False) as resolve:
            asyncio.run(run())
        resolve.assert_awaited_once_with("https://another.mediaroom.com/news", "another.mediaroom.com")

    def test_manual_newsroom_accepts_public_alternate_only_for_edited_issuer(self):
        import asyncio

        with closing(news.connect_db()) as connection:
            connection.execute("INSERT INTO watchlist_newsrooms VALUES(?,?,?,?,?,?)",
                               ("TEST", "Test", "https://example.org", "", "example.org", 0))
            connection.execute("INSERT INTO news_source_settings VALUES(?,?,?,?)",
                               ("example.org", 1, "All", "Corporate primary source"))
            connection.commit()
        with patch.object(news, "SCAN_LOCK", asyncio.Lock()), patch.object(
            news, "corporate_public_url", return_value="93.184.216.34"
        ) as resolve:
            with closing(news.connect_db()) as connection:
                connection.execute("INSERT INTO corporate_host_backoff VALUES(?,?,?)",
                                   ("TEST", "alternate.example.com", int(news.time.time())+3600))
                connection.commit()
            result = asyncio.run(news.retest_watchlist_newsroom(
                "TEST", news.NewsroomRetestInput(url="https://alternate.example.com/news")
            ))
        resolve.assert_awaited_once_with("https://alternate.example.com/news", "alternate.example.com")
        self.assertEqual(result["status"], "deferred")
        with closing(news.connect_db()) as connection:
            matched, _ = news.corporate_targets(connection, {"example.org": True}, "TEST")
        self.assertTrue(news.corporate_target_host_allowed("alternate.example.com", matched[0]))
        self.assertFalse(news.corporate_target_host_allowed("child.alternate.example.com", matched[0]))
        self.assertFalse(news.corporate_target_host_allowed("alternate.example.com", {"domain": "example.org", "symbol": "OTHER"}))

    def test_corporate_rescan_defers_active_cooldown_without_recording_failure(self):
        import asyncio
        target = {"symbol": "TEST", "domain": "example.org", "blocked_hosts": {"example.org"},
                  "failed_source_rescan": True}
        with closing(news.connect_db()) as connection:
            news.save_corporate_health(connection, target, "failed", "Previous HTTP 429", "", "", 0)
            connection.commit()
        activity = {"status": "scanning", "phase": "corporate", "run_id": "test", "events": []}
        with patch.object(news, "NEWS_SCAN_ACTIVITY", activity), patch.object(news, "corporate_public_url") as resolve:
            results = asyncio.run(news.fetch_corporate_news(None, target, news.now_pacific().isoformat(), asyncio.Semaphore(1)))
        self.assertEqual(results, [])
        resolve.assert_not_called()
        self.assertEqual(activity["corporate_outcomes"], {"deferred": 1})
        with closing(news.connect_db()) as connection:
            health = connection.execute("SELECT * FROM corporate_retrieval_health WHERE symbol='TEST'").fetchone()
            self.assertEqual(health["consecutive_failures"], 1)
            self.assertEqual(health["reason"], "Previous HTTP 429")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM corporate_recovery_events").fetchone()[0], 0)

    def test_corporate_article_prefers_primary_publication_date(self):
        page = news.CorporatePage()
        page.feed('<h1>Company announces manufacturing expansion</h1>'
                  '<div class="article-sidebar-v-spacing">November 10th, 2026</div>'
                  '<time>November 12, 2026</time><time>November 14, 2026</time>')
        rows = news.corporate_page_articles(page, "https://example.org/news/press-release/facility")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["date"].startswith("2026-11-10"))

    def test_corporate_listing_cards_keep_headline_date_and_link_together(self):
        page = news.CorporatePage()
        page.feed('<div class="headline-card"><h4><a href="/news/press-release/expansion/">Company announces expansion</a></h4>'
                  '<p class="publishDate">November 10th, 2026</p></div>'
                  '<article class="news-result"><p class="p mt-0">November 11, 2026</p>'
                  '<a href="/news/releases/other">Company announces another development</a></article>'
                  '<div class="news-card"><h3><a href="/releases/new-results">Company reports new results</a></h3>'
                  '<span class="news-card__date">November 12, 2026</span></div>')
        rows = news.corporate_page_articles(page, "https://example.org/news")
        self.assertEqual([(row["title"], row["date"][:10]) for row in rows], [
            ("Company announces expansion", "2026-11-10"),
            ("Company announces another development", "2026-11-11"),
            ("Company reports new results", "2026-11-12"),
        ])

    def test_corporate_first_party_feed_aliases_are_issuer_specific(self):
        self.assertTrue(news.corporate_domain_allowed("investor.pseg.com", "corporate.pseg.com", "PEG"))
        self.assertTrue(news.corporate_domain_allowed("ameren.mediaroom.com", "ameren.com", "AEE"))
        self.assertTrue(news.corporate_domain_allowed("amereninvestors.com", "ameren.com", "AEE"))
        self.assertFalse(news.corporate_domain_allowed("amereninvestors.com", "example.com", "OTHER"))
        listing = "https://www.amereninvestors.com/investors/financial-releases/default.aspx"
        self.assertTrue(news.corporate_listing_path(listing))
        self.assertTrue(news.corporate_article_path(listing.replace("default.aspx", "financial-releases-details/2026/results/default.aspx")))
        self.assertFalse(news.corporate_domain_allowed("other.mediaroom.com", "ameren.com", "AEE"))
        self.assertFalse(news.corporate_domain_allowed("investor.pseg.com", "corporate.pseg.com", "OTHER"))

    def test_corporate_recovery_search_includes_saved_hosts(self):
        target = {"domain": "chevron.com", "symbol": "CVX", "manual_newsroom": True,
                  "newsroom": "https://alternate.example.org/news"}
        self.assertEqual(news.corporate_search_hosts([target, target]), [
            "chevron.com", "chevroncorp.gcs-web.com", "alternate.example.org",
        ])
        self.assertNotIn("alternate.example.org", news.corporate_search_hosts([{**target, "manual_newsroom": False}]))

    def test_nuscale_feed_allowed_for_legacy_investor_domain(self):
        url = news.CORPORATE_OFFICIAL_FEEDS["SMR"][0]
        host = news.publisher_host(url)
        self.assertTrue(news.corporate_domain_allowed(host, "ir.nuscalepower.com", "SMR"))
        self.assertFalse(news.corporate_domain_allowed(host, "example.com", "OTHER"))

    def test_official_rss_priority_registry(self):
        self.assertEqual(news.CORPORATE_OFFICIAL_FEEDS["INTC"][0], "https://www.intc.com/news-events/press-releases/rss")
        self.assertTrue(news.corporate_domain_allowed("www.intc.com", "intel.com", "INTC"))
        self.assertTrue(news.corporate_domain_allowed("investors.delltechnologies.com", "dell.com", "DELL"))
        self.assertFalse(news.corporate_domain_allowed("other.delltechnologies.com", "dell.com", "DELL"))
        page = news.CorporatePage()
        page.feed('<link type="application/rss+xml" href="/rss/sec-filings.xml"><link type="application/rss+xml" href="/rss/news.xml"><link type="application/rss+xml" href="https://other.example/rss/news.xml">')
        self.assertEqual(news.corporate_platform_feed_candidates(page, "https://example.org/news"), ["https://example.org/rss/news.xml"])

    def test_corporate_failure_reason(self):
        import httpx
        response = httpx.Response(503,request=httpx.Request("GET","https://example.org"))
        with self.assertRaises(httpx.HTTPStatusError) as raised:
            response.raise_for_status()
        self.assertEqual(news.corporate_failure_reason(raised.exception),"HTTP 503")
        self.assertEqual(news.corporate_failure_reason(httpx.ReadTimeout("test")),"Request timed out")

    def test_dashboard_markup(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        self.assertRegex(template, r'src="/options/static/news-source-manager\.js\?v=[^\"]+"')
        self.assertEqual(template.count("</html>"), 1)
        self.assertEqual(template.count('id="news-source-dialog"'), 1)
        self.assertIn("/options/api/news/sources", manager_script)
        self.assertIn('id="menu-news-sources"', template)

        self.assertIn('id="source-add-form"', template)
        self.assertIn("#news-source-dialog a:visited", template)

        self.assertIn('id="source-watchlist-sync"', template)

    def test_source_view_filter_markup(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        for field in ('search', 'type', 'peak', 'status', 'clear', 'count'):
            self.assertEqual(template.count('id="source-filter-' + field + '"'), 1)
        self.assertIn('card.hidden=!matches', manager_script)
        self.assertIn('sourceCards=[]', manager_script)
        self.assertIn('#source-list section[hidden]{display:none!important}', template)

    def test_source_fullscreen_and_sort_markup(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        for field in ('source-expand', 'source-sort'):
            self.assertEqual(template.count('id="' + field + '"'), 1)
        self.assertIn('source-expanded[open]', template)
        self.assertIn('sortSourceCards();applySourceFilters()', manager_script)
        self.assertIn('list.append(card)', manager_script)

    def test_schedule_persistence_and_validation(self):
        from fastapi import HTTPException
        config = news.NewsScanSchedule(enabled=False, times=["21:00", "06:00", "06:00"])
        result = news.save_news_schedule(config)
        self.assertEqual(result["config"]["times"], ["06:00", "21:00"])
        self.assertIsNone(result["next_scan"])
        self.assertFalse(news.news_schedule_status()["config"]["enabled"])
        with self.assertRaises(HTTPException):
            news.save_news_schedule(news.NewsScanSchedule(times=["25:00"]))

    def test_schedule_slots(self):
        from datetime import datetime
        now = datetime(2026, 11, 29, 9, 0, tzinfo=news.PACIFIC)
        slots = news.schedule_slots(news.NewsScanSchedule(), now)
        self.assertEqual(min(s for s in slots if s > now).strftime("%H:%M"), "09:30")
        slots = news.schedule_slots(news.NewsScanSchedule(mode="frequency", interval_minutes=120), now)
        self.assertEqual(min(s for s in slots if s > now).strftime("%H:%M"), "10:00")
        spring = datetime(2026, 3, 8, 0, 0, tzinfo=news.PACIFIC)
        slots = news.schedule_slots(news.NewsScanSchedule(times=["02:30"]), spring)
        self.assertFalse(any(s.date() == spring.date() for s in slots))

    def test_scheduler_markup(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        self.assertEqual(template.count('id="source-scheduler"'), 1)
        self.assertIn('/options/api/news/schedule', manager_script)
        self.assertIn('id="source-schedule-now"', template)

    def test_dashboard_defaults_to_fidelity_brokerage(self):
        root = Path(__file__).resolve().parents[1]/"app/options"
        template = (root/"templates/index.html").read_text()
        script = (root/"static/app.js").read_text()
        self.assertIn('<input type="checkbox" value="account:Fidelity Brokerage" checked> Fidelity Brokerage', template)
        self.assertIn("costOnly:false, accounts:[defaultTickerFilter.slice(8)]", script)
        self.assertIn("holdings_only:String(state.costOnly)", script)

    def test_latest_scan_status_shared_across_origins(self):
        import json
        with closing(news.connect_db()) as conn:
            for i, origin in enumerate(("scheduled", "scheduler", "feed")):
                stamp = f"2026-11-29T{10+i}:00:00-08:00"
                result = {"last_scan_at": stamp, "origin": origin, "added": i, "retrieved": 10+i}
                conn.execute("INSERT OR REPLACE INTO news_meta VALUES('last_scan_at',?)", (stamp,))
                conn.execute("INSERT OR REPLACE INTO news_meta VALUES('last_scan_count',?)", (str(10+i),))
                conn.execute("INSERT INTO news_scan_history(id,started,finished,trigger,status,result) VALUES(?,?,?,?,?,?)",
                    (str(i), stamp, stamp, "scheduled" if origin == "scheduled" else "manual", "completed", json.dumps(result)))
                conn.commit()
                status = news.latest_news_scan_status(conn)
                self.assertEqual(status["last_scan_origin"], origin)
                self.assertEqual(status["last_scan_count"], 10+i)
                self.assertEqual(status["last_scan_result"]["added"], i)
            conn.execute("INSERT INTO news_scan_history(id,started,finished,trigger,status,result) VALUES(?,?,?,?,?,?)",
                ("failed", "2026-11-29T13:00:00-08:00", "2026-11-29T13:00:00-08:00", "manual", "failed", "{}"))
            self.assertEqual(news.latest_news_scan_status(conn)["last_scan_origin"], "feed")

    def test_scan_status_ui_refresh_and_origin(self):
        root = Path(__file__).resolve().parents[1]/"app/options"
        script = (root/"static/app.js").read_text()
        manager_script = (Path(__file__).resolve().parents[1]/"app/options/static/news-source-manager.js").read_text()
        self.assertIn("/options/api/news/scan/status", script)
        self.assertIn("Manual (Scheduler)", script)
        self.assertIn("Manual (News Feed)", script)
        self.assertIn("setInterval(refreshNewsScanStatus,15000)", script)
        self.assertIn("/options/api/news/scan?origin=scheduler", manager_script)

    def test_summary_peak_groups_preserve_minority_evidence(self):
        sources = [{"ref": f"S{i:04d}", "peak": "AI/I"} for i in range(80)]
        sources += [{"ref": "E1", "peak": "EFM/I"}, {"ref": "D1", "peak": "DS/I"},
                    {"ref": "X1", "peak": "Cross-Peak"}, {"ref": "O1", "peak": "unknown"}]
        groups = news.summary_evidence_groups(sources)
        self.assertEqual([len(group) for group in groups.values()], [80, 1, 1, 1, 1])
        batches = news.summary_story_batches(groups)
        self.assertEqual(sum(map(len, batches)), len(sources))
        self.assertEqual([batch[0]["ref"] for batch in batches[-4:]], ["E1", "D1", "X1", "O1"])
        self.assertTrue(all(len(batch) <= 10 for batch in batches))

    def test_summary_balance_policy_and_scope(self):
        policy = news.summary_balance_instructions("All Peaks")
        for name in ("AI/I", "EFM/I", "DS/I", "Cross-Peak", "evidence"):
            self.assertIn(name, policy)
        self.assertIn("never enforce", policy)
        focused = news.summary_balance_instructions("DS/I")
        self.assertIn("Selected scope is DS/I", focused)
        self.assertNotIn("25 percent", focused)
        self.assertEqual(news.NewsSummaryInput(urls=["https://example.com"]).peak, "All Peaks")
        self.assertEqual(news.NewsSummaryInput(urls=["https://example.com"], peak="EFM/I").peak, "EFM/I")

    def test_executive_brief_scope_intersection_and_unmatched(self):
        scope = news.brief_scope(news.NewsSummaryInput(
            urls=["https://example.com"], peak="DS/I", topics=["Aerospace"], tickers=["RKLB", "PL"]))
        story = {"peak": "DS/I", "topic": "Aerospace", "tickers": ["RKLB", "NVDA"]}
        self.assertTrue(news.story_in_brief_scope(story, scope))
        self.assertFalse(news.story_in_brief_scope({**story, "peak": "AI/I"}, scope))
        self.assertFalse(news.story_in_brief_scope({**story, "topic": "Other"}, scope))
        self.assertFalse(news.story_in_brief_scope({**story, "tickers": ["NVDA"]}, scope))
        self.assertTrue(news.story_in_brief_scope({"tickers": []},
            {"peak": "All Peaks", "topics": [], "tickers": ["No ticker matched"]}))

    def test_executive_brief_bounded_evidence_and_length(self):
        sources = [{"peak": "AI/I", "ref": str(i), "relevance": i, "published_at": "2026-12-21"}
                   for i in range(60)]
        sources.append({"peak": "DS/I", "ref": "minority", "relevance": 1, "published_at": "2026-12-21"})
        selected = news.select_brief_evidence(sources)
        self.assertEqual(len(selected), 50)
        self.assertIn("minority", [source["ref"] for source in selected])
        self.assertEqual(selected[0]["ref"], "59")
        brief = news.compact_news_brief("## Key points\n" + "word " * 400 +
            "\n## Actions\nNo action indicated.\n## Takeaway\nKeep monitoring.")
        self.assertLessEqual(len(brief.split()), 250)
        self.assertIn("## Takeaway\n- [NEUTRAL] Keep monitoring.", brief)

    def test_brief_sentiment_bullets_and_takeaway(self):
        brief = news.compact_news_brief(
            "## Key points\n- [POSITIVE] New contract.\n- [NEGATIVE] Delayed schedule.\n"
            "## Actions\nMonitor schedule.\n## Takeaway\n[POSITIVE] Growth opportunity.")
        self.assertIn("- [POSITIVE] New contract.", brief)
        self.assertIn("- [NEGATIVE] Delayed schedule.", brief)
        self.assertIn("- [NEUTRAL] Monitor schedule.", brief)
        self.assertIn("## Takeaway\n- [POSITIVE] Growth opportunity.", brief)
        self.assertEqual(news.brief_bullet_sentiment("[NEGATIVE] Delayed."), ("negative", "Delayed."))
        self.assertEqual(news.brief_bullet_sentiment("Unlabeled"), ("neutral", "Unlabeled"))

    def test_rolling_news_story_ranges(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)
        with closing(news.connect_db()) as conn:
            for label, hours in (("recent", 2), ("boundary8", 8), ("older8", 9),
                                 ("boundary24", 24), ("older24", 25), ("older48", 49),
                                 ("future", -1), ("fallback", 3)):
                stamp = (now - timedelta(hours=hours)).isoformat()
                conn.execute("INSERT INTO news_items(url,title,source,published_at,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?)",
                    ("https://example.com/"+label, label, "example.com", "" if label=="fallback" else stamp,
                     stamp, now.isoformat()))
            conn.commit()
        def urls(story_range):
            with patch.object(news, "now_pacific", return_value=now.astimezone(news.PACIFIC)):
                result = asyncio.run(news.get_news(peak=None, q=None, publication=None, topic=None,
                    relevance=None, story_range=story_range, summary_preview=True))
            return {url.rsplit("/",1)[-1] for url in result["urls"]}
        self.assertEqual(urls("breaking"), {"recent", "boundary8", "fallback"})
        self.assertEqual(urls("today"), urls("breaking"))
        self.assertEqual(urls("24h"), {"recent", "boundary8", "older8", "boundary24", "fallback"})
        self.assertEqual(urls("48h"), urls("24h") | {"older24"})

    def test_news_range_selectors(self):
        template = (Path(__file__).resolve().parents[1]/"app/options/templates/index.html").read_text()
        self.assertIn('<option value="breaking">Breaking</option>', template)
        menu = template.split('id="news-story-range"', 1)[1].split('</select>', 1)[0]
        self.assertIn('<option value="24h" selected>24 hours</option>', menu)
        self.assertIn('<option value="older-3m">Older than 3 months</option>', menu)
        self.assertNotIn('value="all"', menu)
        self.assertNotIn('value="year"', menu)
        self.assertNotIn('value="6m"', menu)
        self.assertEqual(template.count('<option value="48h">48 hours</option>'), 1)
        self.assertNotIn('id="news-summary-dialog"', template)
        script = (Path(__file__).resolve().parents[1]/"app/options/static/app.js").read_text()
        summary = script.split("async function summarizeFilteredNews(){", 1)[1].split("function renderNews(", 1)[0]
        self.assertIn("['Story range','story_range',$('#news-story-range')]", summary)
        self.assertIn("params.set(key,control.value.trim())", summary)
        self.assertIn("appendNewsTopics(params)", summary)
        self.assertIn("appendNewsSources(params)", summary)
        self.assertIn("fetch('/options/api/news?'+params", summary)

    def test_news_summary_layout_normalization(self):
        original = ("## Peak 1 — AI/I intelligence Material developments (ranked)\n"
                    "- Evidence stays unchanged.\n"
                    "### Opportunities and setups\n"
                    "- Immediate (0-5 trading days): Monitor an announcement.\n"
                    "  - Child evidence.\n"
                    "## Risk assessment Independent risks (by Peak)\n"
                    "- Risk evidence.")
        result = news.normalize_summary_layout(original)
        self.assertIn("## Peak 1 — AI/I intelligence\n### Material developments (ranked)", result)
        self.assertIn("#### Immediate (0-5 trading days)\n  - Monitor an announcement.", result)
        self.assertIn("## Risk assessment\n### Independent risks (by Peak)", result)
        self.assertIn("  - Child evidence.", result)
        self.assertEqual(news.normalize_summary_layout(result), result)

    def test_news_summary_pdf_hierarchy_rendering(self):
        import asyncio
        data = news.NewsSummaryPdfInput(analysis="## Peak 1 — AI/I intelligence\n### Opportunities and setups\n#### Immediate\n- Evidence.\n  - Child evidence.\n## Risk assessment\n- Risk evidence.", story_count=1)
        result = asyncio.run(news.create_news_summary_pdf(data))
        self.assertEqual(result.media_type, "application/pdf")
        self.assertTrue(result.body.startswith(b"%PDF"))

    def test_brief_pdf_hides_inline_sources_without_changing_evidence(self):
        import asyncio
        from io import BytesIO
        from pypdf import PdfReader
        analysis = "## Key points\n- [POSITIVE] Contract awarded [S0001][S0002].\n## Takeaway\n- [NEUTRAL] Watch progress [S0001, S0002]."
        data = news.NewsSummaryPdfInput(analysis=analysis, story_count=2, estimated_cost_usd=0.0123, references=[
            {"ref": "S0001", "url": "https://example.com/news1"},
            {"ref": "S0002", "url": "https://example.com/news2"}])
        result = asyncio.run(news.create_news_summary_pdf(data))
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(result.body)).pages)
        self.assertIn("Estimated OpenAI cost: $0.0123", text)
        self.assertIn("Contract awarded.", text)
        self.assertIn("Watch progress.", text)
        self.assertNotIn("S0001", text)
        self.assertNotIn("source", text.lower())
        self.assertEqual(data.analysis, analysis)
        self.assertEqual(len(data.references), 2)

    def test_summary_cost_from_actual_usage_and_configured_rates(self):
        from types import SimpleNamespace
        rates = {"OpenAI": {"gpt-5.4-mini": {
            "input_per_million": 0.75, "cached_input_per_million": 0.075, "output_per_million": 4.5}}}
        response = SimpleNamespace(model="gpt-5.4-mini-2026-03-17", usage={
            "input_tokens": 10000, "output_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 2000},
            "output_tokens_details": {"reasoning_tokens": 400}})
        with patch.dict(os.environ, {"RHTC_METRICS_RATES_JSON": json.dumps(rates)}):
            self.assertAlmostEqual(news.news_summary_response_cost(response), 0.01065)
            self.assertIsNone(news.news_summary_response_cost(SimpleNamespace(model="unknown", usage=response.usage)))
            self.assertIsNone(news.news_summary_response_cost(SimpleNamespace(model="gpt-5.4-mini")))
        self.assertEqual(news.news_summary_cost_label(None), "Estimated OpenAI cost: unavailable")
        self.assertEqual(news.news_summary_cost_label(0.000001), "Estimated OpenAI cost: <$0.0001")

    def test_scan_lifecycle_cancel_and_resume(self):
        import asyncio
        from fastapi import HTTPException
        async def exercise():
            started = asyncio.Event()
            async def fake_scan(**kwargs):
                started.set()
                await asyncio.sleep(100)
            async def finish(**kwargs):
                return {"added": 0, "last_scan_at": None}
            with patch.object(news, "SCAN_LOCK", asyncio.Lock()), patch.object(news, "NEWS_SCAN_ACTIVITY", {}), patch.object(news, "_perform_news_scan", fake_scan):
                task = asyncio.create_task(news.scan_news(query="INTC"))
                await started.wait()
                run_id = news.NEWS_SCAN_ACTIVITY["run_id"]
                with closing(news.connect_db()) as conn:
                    conn.execute("INSERT INTO news_scan_checkpoints VALUES(?,?,?,?,?)", (run_id,"INTC","intel.com","successful","[]"))
                    conn.commit()
                with self.assertRaises(HTTPException) as duplicate:
                    await news.scan_news()
                self.assertEqual(duplicate.exception.status_code, 409)
                self.assertEqual((await news.cancel_news_scan())["status"], "cancelling")
                with self.assertRaises(HTTPException) as cancelled:
                    await task
                self.assertEqual(cancelled.exception.status_code, 409)
                self.assertTrue(news.news_scan_status()["activity"]["resumable"])
                self.assertIsNone(news.NEWS_SCAN_TASK)
                with patch.object(news, "_perform_news_scan", finish):
                    await news.resume_news_scan(run_id)
                self.assertEqual(news.NEWS_SCAN_ACTIVITY["status"], "completed")
                with closing(news.connect_db()) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM news_scan_checkpoints").fetchone()[0],0)
        asyncio.run(exercise())

    def test_scan_watchdog_interrupts_stalled_task(self):
        import asyncio
        async def exercise():
            with patch.object(news, "NEWS_SCAN_ACTIVITY", {"status":"scanning","phase":"corporate","progress_monotonic":news.time.monotonic()-5}), patch.object(news, "NEWS_SCAN_HEARTBEAT_SECONDS",0.001), patch.object(news, "NEWS_SCAN_STALL_SECONDS",1):
                task = asyncio.create_task(asyncio.sleep(100))
                await news.monitor_news_scan(task)
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(news.NEWS_SCAN_ACTIVITY["stall_detected"])
        asyncio.run(exercise())

    def test_public_json_discovery_security(self):
        page = news.CorporatePage()
        page.feed('<div data-news-endpoint="https://evil.example/news.json"></div><div data-news-endpoint="https://example.org:444/news.json"></div><div data-news-endpoint="/news.model.json?token=secret"></div><div data-news-endpoint="/news.model.json"></div>')
        self.assertEqual(news.corporate_dynamic_candidates(page,"https://example.org/news"),["https://example.org/news.model.json"])
        page.read_json({"items":[{"title":"Company announces new technology","datePublished":"2026-11-29","url":"/news/new-technology"}]})
        self.assertEqual(len(news.corporate_page_articles(page,"https://example.org/news.model.json")),1)

    def test_failure_classes_and_maintenance(self):
        self.assertEqual(news.corporate_failure_class({"status":"failed","attempts":[{"status":403}]}),"access_restricted")
        self.assertEqual(news.corporate_failure_class({"status":"failed","attempts":[{"category":"timeout"}]}),"temporary")
        self.assertEqual(news.corporate_failure_class({"status":"extraction_failed","attempts":[{"status":200}]}),"extraction_required")
        self.assertEqual(news.corporate_failure_class({"status":"failed","attempts":[{"status":404}]}),"endpoint_missing")
        with closing(news.connect_db()) as conn:
            attempt = {"url":"https://example.org/news","category":"not_found","status":404}
            now = int(news.time.time())
            for offset in (0,86400,172800):
                news.maintain_corporate_endpoints(conn,"TEST",[attempt],now+offset)
            row=conn.execute("SELECT * FROM corporate_endpoint_lifecycle").fetchone()
            self.assertEqual(row["state"],"retired")
            self.assertEqual(row["consecutive_failures"],3)
            news.maintain_corporate_endpoints(conn,"TEST",[],now+172801,attempt["url"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM corporate_endpoint_lifecycle").fetchone()[0],0)

    def test_acquisition_efficiency_and_coverage_integrity(self):
        with closing(news.connect_db()) as conn:
            stamp = int(news.time.time())
            conn.execute("INSERT INTO news_acquisition_efficiency VALUES(?,?,?,?,?,?,?,?)",("test",stamp,100,60,20,2,0.002,80))
            result=news.acquisition_efficiency(conn,stamp-1,stamp)
            self.assertEqual(result["score"],40)
            self.assertEqual(result["high_relevance_new_per_paid_request"],10)
            self.assertAlmostEqual(result["estimated_usd_per_high_relevance_new"],0.0001)
            self.assertIsNone(news.acquisition_efficiency(conn,stamp+1,stamp+2)["score"])
            news.record_corporate_coverage(conn,stamp,{"successful":134,"no_recent":35,"failed":19,"extraction_failed":46},25)
            self.assertEqual(news.coverage_integrity(news.corporate_coverage_history(conn,stamp,stamp))["status"],"verified")
            with self.assertRaises(ValueError):
                news.record_corporate_coverage(conn,stamp,{"successful":1,"failed":1},2)
            conn.execute("UPDATE corporate_coverage_history SET total=999 WHERE stamp=?",(stamp,))
            self.assertEqual(news.coverage_integrity(news.corporate_coverage_history(conn,stamp,stamp))["status"],"invalid")


    def test_research_efficiency_dashboard_periods_and_pdf(self):
        import asyncio
        from app.options.metrics_routes import MetricsReportInput, research_efficiency_pdf
        from app.application_metrics import PERIODS
        end = int(news.time.time())
        with closing(news.connect_db()) as conn:
            conn.executemany("INSERT INTO news_acquisition_efficiency VALUES(?,?,?,?,?,?,?,?)", [
                ("old",end-1800,100,60,20,2,0.002,80),
                ("latest",end-10,300,30,10,2,None,90)])
            conn.commit()
            latest=news.research_efficiency_dashboard(conn,"current",end)
            self.assertEqual(latest["summary"]["scans"],1)
            self.assertEqual(latest["recent_scans"][0]["run_id"],"latest")
            self.assertIsNone(latest["summary"]["estimated_usd"])
            day=news.research_efficiency_dashboard(conn,"24h",end)
            self.assertEqual(day["summary"]["scans"],2)
            self.assertEqual(day["summary"]["score"],15)
            self.assertEqual(day["summary"]["cost_known"],1)
            self.assertIsNone(day["summary"]["estimated_usd_per_high_relevance_new"])
            for period in PERIODS:
                result=news.research_efficiency_dashboard(conn,period,end)
                self.assertEqual(result["period"],period)
                self.assertLessEqual(len(result["history"]),121)
                self.assertEqual(sum(x["retrieved"] for x in result["history"]),result["summary"]["retrieved"])
            empty=news.research_efficiency_dashboard(conn,"current",end-86400)
            self.assertIsNone(empty["summary"]["score"])
        pdf=asyncio.run(research_efficiency_pdf(MetricsReportInput(period="24h",end=end)))
        self.assertEqual(pdf.media_type,"application/pdf")
        self.assertTrue(pdf.body.startswith(b"%PDF"))
        template=(Path(__file__).resolve().parents[1]/"app/options/templates/research_efficiency.html").read_text()
        for period in PERIODS:
            self.assertIn('value="'+period+'"',template)
