#!/usr/bin/env python3
"""Discoverability tests for writing catalog, index, feed, and schema."""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from tempfile import TemporaryDirectory

from html import unescape
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import writing_catalog

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
CATALOG_PATH = SCRIPTS / "writing-catalog.json"
INDEX = ROOT / "writing" / "index.html"
HOME = ROOT / "index.html"
ESSAY = ROOT / "writing" / "debt-with-diff-attached" / "index.html"
SITEMAP = ROOT / "sitemap.xml"
ATOM = ROOT / "writing" / "atom.xml"
PRIVACY = ROOT / "privacy.html"
DEEP_DIVE = ROOT / "writing" / "legacy-rails-upgrade-with-agents" / "index.html"
COMPARISON = ROOT / "writing" / "upgrade-or-rewrite" / "index.html"
REF = ROOT / "reference"

PAYMENTS = {
    "instapay-is-not-ach",
    "us-and-philippine-payment-rails",
    "payments-glossary",
    "agent-rail-war-red-herring",
}
SNAPSHOT_SLUG = re.compile(r"-\d{8}$")
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def load_catalog() -> list[dict]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def sitemap_locs(text: str) -> set[str]:
    return set(re.findall(r"<loc>([^<]+)</loc>", text))


def is_snapshot_slug(slug: str) -> bool:
    return bool(SNAPSHOT_SLUG.search(slug))


def parse_iso_datetime(value: str) -> datetime:
    if value.endswith("Z"):
        value = f"{value[:-1]}+00:00"
    return datetime.fromisoformat(value)


def bucket_datetimes(html: str) -> dict[str, list[str]]:
    sections = re.findall(
        r'<section class="bucket" id="([^"]+)">(.*?)</section>',
        html,
        re.S,
    )
    return {
        bucket_id: re.findall(r'<time datetime="([^"]+)">', body)
        for bucket_id, body in sections
    }


class MetaDescriptionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.descriptions = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "description":
            self.descriptions.append(attributes.get("content"))


class SiteDiscoverabilityTests(unittest.TestCase):
    def test_site_has_no_gumroad_or_calendly_links(self):
        for path in ROOT.rglob("*.html"):
            if any(part.startswith(".") for part in path.relative_to(ROOT).parts):
                continue
            with self.subTest(page=str(path.relative_to(ROOT))):
                self.assertFalse(
                    re.search(
                        r'href\s*=\s*["\'][^"\']*(?:gumroad|calendly)\.com',
                        path.read_text(encoding="utf-8"),
                        re.I,
                    ),
                    "removed offer or call link remains",
                )

    def test_joins_association_explainer_registered(self):
        route = "/eli5/activerecord-joins-association-loading/"
        self.assertIn(f'href="{route}"', (ROOT / "eli5/index.html").read_text())
        locs = sitemap_locs(SITEMAP.read_text())
        self.assertIn(f"https://ngpestelos.com{route}", locs)
        reference = (REF / "activerecord-eager-loading/index.html").read_text()
        self.assertIn(f'href="{route}"', reference)
        page = (ROOT / route.strip("/") / "index.html").read_text()
        self.assertIn('href="/reference/activerecord-eager-loading/"', page)
        self.assertIn("SELECT DISTINCT authors.*", page)
        self.assertIn("maya.books.loaded?", page)
        self.assertIn("# =&gt; false", page)
        self.assertIn("# =&gt; true", page)
        self.assertIn("separate SELECTs", page)
        self.assertIn("left outer join", page)
        self.assertIn("<noscript>", page)

    def test_catalog_buckets_and_pins(self):
        items = load_catalog()
        slugs = [item["slug"] for item in items]
        self.assertGreaterEqual(len(slugs), 58)
        self.assertEqual(len(slugs), len(set(slugs)))
        for item in items:
            self.assertIn(item["bucket"], {"systems", "payments", "essays"})
            self.assertFalse(is_snapshot_slug(item["slug"]), item["slug"])
        payments = {item["slug"] for item in items if item["bucket"] == "payments"}
        self.assertEqual(payments, PAYMENTS)
        systems_pins = {
            item["pin"]
            for item in items
            if item["bucket"] == "systems" and item.get("pin")
        }
        essays_pins = {
            item["pin"]
            for item in items
            if item["bucket"] == "essays" and item.get("pin")
        }
        self.assertEqual(systems_pins, {1, 2, 3, 4, 5})
        self.assertEqual(essays_pins, {1, 2, 3, 4, 5})

    def test_writing_index_grouped(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn("<h2>Production systems and agents</h2>", html)
        self.assertIn("<h2>Payments</h2>", html)
        self.assertIn("<h2>Essays</h2>", html)
        self.assertNotIn('<p class="tagline">', html)
        self.assertIn('class="next-step"', html)
        self.assertRegex(
            html,
            r'mailto:nestor@pestelos\.net\?subject=[^"\']*writing',
        )
        items = load_catalog()
        for item in items:
            self.assertRegex(
                html,
                rf'href="/writing/{re.escape(item["slug"])}/">[^<]*</a>\s*<time datetime="{item["date"]}"',
            )
        self.assertGreaterEqual(len(re.findall(r'<li class="pin">', html)), 13)
        datetimes = bucket_datetimes(html)
        self.assertEqual(list(datetimes), ["systems", "payments", "essays"])
        for bucket_id, dates in datetimes.items():
            self.assertEqual(dates, sorted(dates, reverse=True), bucket_id)
        systems = re.search(
            r'<section class="bucket" id="systems">.*?</section>', html, re.S
        ).group(0)
        employee = systems.find("/writing/the-employee-you-cant-stop-managing/")
        meat = systems.find("/writing/meat-proxy-problem/")
        source = systems.find("/writing/build-source-of-truth-before-index/")
        self.assertTrue(0 <= employee < meat < source)

    def test_latest_regenerates_from_global_publication_dates(self):
        original = INDEX.read_text(encoding="utf-8")
        items = load_catalog()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "writing").mkdir()
            index = root / "writing" / "index.html"
            index.write_text(original, encoding="utf-8")
            # A catalog update must displace a Latest entry on the next rebuild.
            updated = [dict(item) for item in items]
            updated[-1]["date"] = "2099-01-01"
            for catalog in (items, updated):
                writing_catalog.apply_index_inner(root, catalog)
                rendered = index.read_text(encoding="utf-8")
                latest = re.search(r'<section id="latest">(.*?)</section>', rendered, re.S)
                self.assertIsNotNone(latest, "index rebuild must generate Latest")
                rows = re.findall(r"<li[^>]*>(.*?)</li>", latest.group(1), re.S)
                expected = sorted(catalog, key=lambda item: item["date"], reverse=True)[:3]
                self.assertEqual(len(rows), 3)
                for row, item in zip(rows, expected):
                    self.assertIn(f'href="/writing/{item["slug"]}/"', row)
                    self.assertIn(item["title"], unescape(row))
                    self.assertIn(f'datetime="{item["date"]}"', row)
                    self.assertIn(writing_catalog.display_date(item["date"]), row)
                    self.assertIn(dict(writing_catalog.BUCKETS)[item["bucket"]], row)
                self.assertRegex(rendered, r'<h1>Writing</h1>\s*<section id="latest">')
                self.assertLess(rendered.index('</section>', latest.start()), rendered.index('class="next-step"'))
                topics = re.search(r'<nav aria-label="Browse by topic"[^>]*>(.*?)</nav>\s*<section id="writing">', rendered, re.S)
                self.assertIsNotNone(topics)
                for bucket, label in writing_catalog.BUCKETS:
                    self.assertIn(f'<a href="#{bucket}">{label}</a>', topics.group(1))
                self.assertEqual(rendered.count('id="latest"'), 1)
                self.assertEqual(rendered.count('<nav aria-label="Browse by topic"'), 1)
                writing_catalog.apply_index_inner(root, catalog)
                self.assertEqual(index.read_text(encoding="utf-8"), rendered)
                if catalog is items:
                    self.assertEqual(rendered, original, "checked-in index must match its generator")

    def test_homepage_pins_and_linters(self):
        html = HOME.read_text(encoding="utf-8")
        self.assertNotIn("40+", html)
        self.assertIn("8-check", html)
        self.assertIn('<section id="writing-pins">', html)
        self.assertEqual(html.count('class="hook"'), 3)
        self.assertNotIn("HOOK-", html)
        self.assertNotIn('class="writing-pins"', html)
        self.assertIn("/writing/meat-proxy-problem/", html)
        self.assertIn("/writing/instapay-is-not-ach/", html)
        self.assertIn("/writing/five-checks-against-motivated-reasoning/", html)
        self.assertNotIn("How that upgrade ran", html)
        more = re.search(r'<p class="writing-more">.*?</p>', html, re.S).group(0)
        self.assertIn("/writing/", more)
        self.assertIn("/eli5/", more)
        self.assertIn("/trees/", more)
        self.assertIn("/reference/", more)
        self.assertIn('"@type":"Person"', html)
        self.assertIn('href="mailto:nestor@pestelos.net"', html)
        self.assertIsNone(re.search(r'<p class="next-step">.*?</p>', html, re.S))
        self.assertNotIn('id="proof"', html)
        self.assertNotIn("Track Record", html)
        self.assertEqual(html.count("91% test coverage"), 1)
        self.assertNotIn("25 years", html)
        self.assertNotIn("written readiness read", html)
        self.assertNotIn("book 25 minutes", html)
        self.assertIn("Software engineer since 2001. Manila, UTC+8.", html)
        self.assertIn('<a href="https://rubyonrails.org/">Ruby on Rails</a>', html)
        my_work = html.split('<section id="my-work">', 1)[1].split(
            '<section id="personal">', 1
        )[0]
        self.assertNotIn("overnight coverage", my_work)
        self.assertIn('<section id="my-work">', html)
        self.assertIn("<h2>My Work</h2>", html)
        self.assertIn("<h3>What I Do</h3>", html)
        self.assertIn('<h3 id="projects">Open Source</h3>', html)
        self.assertNotIn('<section id="work">', html)
        self.assertNotIn('<section id="projects">', html)
        self.assertIn('<section id="personal">', html)
        self.assertIn("Family &amp; Hobby", html)
        self.assertNotIn("3 MCP servers", html)
        self.assertNotIn("6+ providers", html)
        self.assertNotIn("BS Computer Science", html)
        self.assertIn("<h4>Ruby on Rails Modernization", html)
        self.assertIn("<h4>Payment System Integration", html)
        self.assertIn("<h4>Agents in the Work", html)
        header = re.search(r'<p class="header-links">.*?</p>', html, re.S).group(0)
        self.assertNotIn("gumroad.com", header)
        self.assertNotIn("/eli5/", header)
        self.assertNotIn("/trees/", header)
        self.assertNotIn("/reference/", header)
        self.assertIn("/writing/", header)
        css = (ROOT / "style.css").read_text(encoding="utf-8")
        self.assertIn(".card h3, .card h4", css)
        self.assertNotIn(".writing-pins {", css)
        self.assertIn("#writing-pins ul.pins", css)
        self.assertIn("#writing-pins .hook", css)
        HTMLParser().feed(html)

    def test_essay_schema_and_head(self):
        essay = ESSAY.read_text(encoding="utf-8")
        self.assertIn('rel="canonical"', essay)
        self.assertIn('property="og:url"', essay)
        self.assertIn('"@type":"Article"', essay)
        self.assertIn("AI-DDoS", essay)
        index = INDEX.read_text(encoding="utf-8")
        self.assertNotIn('"@type":"Article"', index)

    def test_live_essays_have_article_head(self):
        for path in sorted((ROOT / "writing").glob("*/index.html")):
            slug = path.parent.name
            if is_snapshot_slug(slug):
                continue
            html = path.read_text(encoding="utf-8")
            with self.subTest(slug=slug):
                self.assertRegex(html, r"<title>.+</title>")
                self.assertIn('name="description"', html)
                self.assertIn('rel="canonical"', html)
                self.assertIn('property="og:title"', html)
                self.assertIn('property="og:description"', html)
                self.assertIn('property="og:url"', html)
                self.assertIn("application/ld+json", html)
                self.assertIn('"@type":"Article"', html)

    def test_sitemap_and_atom(self):
        items = load_catalog()
        items_by_url = {
            f"https://ngpestelos.com/writing/{item['slug']}/": item for item in items
        }
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn("https://ngpestelos.com/", locs)
        self.assertIn("https://ngpestelos.com/writing/", locs)
        self.assertIn("https://ngpestelos.com/writing/atom.xml", locs)
        for item in items:
            self.assertIn(f"https://ngpestelos.com/writing/{item['slug']}/", locs)
        self.assertTrue(ATOM.is_file(), ATOM)
        root = ET.parse(ATOM).getroot()
        entries = root.findall("atom:entry", ATOM_NS)
        if not entries:
            entries = root.findall("entry")
        self.assertEqual(len(entries), len(items))
        feed_updated = parse_iso_datetime(root.findtext("atom:updated", namespaces=ATOM_NS))
        for entry in entries:
            entry_id = entry.findtext("atom:id", namespaces=ATOM_NS)
            self.assertIn(entry_id, items_by_url)
            item = items_by_url[entry_id]
            article = ROOT / "writing" / item["slug"] / "index.html"
            parser = MetaDescriptionParser()
            parser.feed(article.read_text(encoding="utf-8"))
            self.assertEqual(len(parser.descriptions), 1, article)
            summaries = entry.findall("atom:summary", ATOM_NS)
            self.assertEqual(len(summaries), 1, entry_id)
            self.assertEqual(summaries[0].text, parser.descriptions[0])
            entry_updated = parse_iso_datetime(
                entry.findtext("atom:updated", namespaces=ATOM_NS)
            )
            self.assertEqual(entry_updated.utcoffset(), timedelta(hours=8))
            self.assertLessEqual(entry_updated, feed_updated)

    def test_privacy_mentions_cloudflare(self):
        html = PRIVACY.read_text(encoding="utf-8")
        self.assertIn("Cloudflare Web Analytics", html)
        self.assertNotIn("beacon.min.js", html)

    def test_proof_pages(self):
        deep = DEEP_DIVE.read_text(encoding="utf-8")
        comparison = COMPARISON.read_text(encoding="utf-8")
        for html in (deep, comparison):
            self.assertNotRegex(html, r"(?i)chaos")
            self.assertNotIn("40+ linters", html)
            self.assertNotIn("3,797", html)
            self.assertNotIn("91%", html)
            self.assertNotIn("6.8M", html)
            self.assertNotIn("66%", html)
            self.assertNotIn('class="next-step"', html)
        self.assertIn("8-check", deep)
        self.assertIn("1,116,726", deep)
        self.assertNotIn("ROI", comparison)

    def test_eli5_attention_is_registered(self):
        html = (ROOT / "eli5" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/eli5/attention/"', html)
        self.assertTrue((ROOT / "eli5" / "attention" / "index.html").is_file())
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn("https://ngpestelos.com/eli5/attention/", locs)


class ReferenceSeoTests(unittest.TestCase):
    def test_reference_entries_have_semantic_paragraph_kickers(self):
        generic_labels = {"reference", "reference entry", "reference document", "reference guide"}
        for path in sorted(REF.glob("*/index.html")):
            html = path.read_text(encoding="utf-8")
            with self.subTest(slug=path.parent.name):
                kickers = re.findall(
                    r'<(\w+) class="kicker">(.*?)</\1>', html, re.S
                )
                self.assertEqual(len(kickers), 1)
                tag, content = kickers[0]
                self.assertEqual(tag, "p")
                label = " ".join(unescape(re.sub(r"<[^>]+>", "", content)).split())
                self.assertTrue(label)
                # Keep the archived page faithful to its pre-revision text.
                if path.parent.name != "agents-20260908":
                    self.assertNotIn(label.casefold(), generic_labels)

    def test_reference_titles_use_middot_not_emdash(self):
        for path in sorted(REF.rglob("index.html")):
            raw = path.read_bytes()
            m = re.search(rb"<title>(.*?)</title>", raw, re.I | re.S)
            self.assertIsNotNone(m, path)
            title = m.group(1).decode("utf-8")
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertNotIn("—", title)
                self.assertNotIn("&mdash;", title)

    def test_reference_entries_have_definedterm_jsonld(self):
        for path in sorted(REF.glob("*/index.html")):
            html = path.read_text(encoding="utf-8")
            with self.subTest(slug=path.parent.name):
                self.assertIn("application/ld+json", html)
                self.assertIn('"@type":"DefinedTerm"', html)

    def test_reference_index_has_jsonld(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", html)

    def test_intermediate_packets_is_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/intermediate-packets/"', html)
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn(
            "https://ngpestelos.com/reference/intermediate-packets/",
            locs,
        )

    def test_personal_knowledge_management_is_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/personal-knowledge-management/"', html)
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn(
            "https://ngpestelos.com/reference/personal-knowledge-management/",
            locs,
        )

    def test_adversarial_review_title_scopes_ai_agents(self):
        raw = (REF / "adversarial-agent-review" / "index.html").read_bytes()
        title = re.search(rb"<title>(.*?)</title>", raw, re.I | re.S).group(1).decode("utf-8")
        h1 = (REF / "adversarial-agent-review" / "index.html").read_text(encoding="utf-8")
        self.assertIn("AI Agents", title)
        self.assertIn("Adversarial Review (AI Agents)", h1)
        self.assertNotIn("—", title)

    def test_amdahls_title_targets_parallel_agents(self):
        raw = (REF / "amdahls-law" / "index.html").read_bytes()
        title = re.search(rb"<title>(.*?)</title>", raw, re.I | re.S).group(1).decode("utf-8")
        html = (REF / "amdahls-law" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Parallel AI Agents", title)
        self.assertIn("Amdahl's Law for Parallel AI Agents", html)
        self.assertNotIn("—", title)

    def test_llm_reference_expansion_is_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        for slug in ("transformer-architecture", "llm-inference", "prompt-injection"):
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(
                f"https://ngpestelos.com/reference/{slug}/",
                locs,
                f"Missing from sitemap.xml: {slug}",
            )

    def test_large_language_models_cross_links(self):
        html = (REF / "large-language-models" / "index.html").read_text(encoding="utf-8")
        expected_links = [
            "/reference/transformer-architecture/",
            "/reference/llm-inference/",
            "/reference/prompt-injection/",
            "/reference/autoregressive/",
            "/reference/deep-neural-networks/",
            "/reference/softmax/",
            "/reference/tokens/",
            "/reference/embeddings/",
            "/reference/vector-search/",
            "/reference/context-engineering/",
            "/reference/context-window/",
            "/reference/prompt-engineering/",
            "/reference/llm-gateway/",
            "/reference/model-router/",
            "/reference/semantic-caching/",
            "/reference/prompt-caching/",
            "/reference/llm-evaluations/",
            "/reference/llm-mutation-testing/",
            "/reference/firewall-llm/",
            "/reference/plan-approve-execute/",
        ]
        for link in expected_links:
            self.assertIn(link, html, f"Missing cross-link in large-language-models: {link}")


    def test_learning_paradigms_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        for slug in ("supervised-learning", "unsupervised-learning"):
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(
                f"https://ngpestelos.com/reference/{slug}/",
                locs,
                f"Missing from sitemap.xml: {slug}",
            )
            entry_html = (REF / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn("application/ld+json", entry_html)
            self.assertIn('"@type":"DefinedTerm"', entry_html)

        ml_html = (REF / "machine-learning" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/supervised-learning/"', ml_html)
        self.assertIn('href="/reference/unsupervised-learning/"', ml_html)


    def test_vector_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/vector/"', html, "Missing from reference/index.html: vector")
        self.assertIn("https://ngpestelos.com/reference/vector/", locs, "Missing from sitemap.xml: vector")
        entry_html = (REF / "vector" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        vs_html = (REF / "vector-search" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/vector/"', vs_html)


    def test_tensor_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/tensor/"', html, "Missing from reference/index.html: tensor")
        self.assertIn("https://ngpestelos.com/reference/tensor/", locs, "Missing from sitemap.xml: tensor")
        entry_html = (REF / "tensor" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        self.assertIn('<h2 id="first-principles">', entry_html)
        v_html = (REF / "vector" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/tensor/"', v_html)


    def test_computer_vision_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/computer-vision/"', html, "Missing from reference/index.html: computer-vision")
        self.assertIn("https://ngpestelos.com/reference/computer-vision/", locs, "Missing from sitemap.xml: computer-vision")
        entry_html = (REF / "computer-vision" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        p_html = (REF / "perception" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/computer-vision/"', p_html)

    def test_payment_tier1_references_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        tier1_slugs = ("interchange", "payment-tokenization", "payment-gateway")
        for slug in tier1_slugs:
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(f"https://ngpestelos.com/reference/{slug}/", locs, f"Missing from sitemap.xml: {slug}")
            entry_html = (REF / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn("application/ld+json", entry_html)
            self.assertIn('"@type":"DefinedTerm"', entry_html)

        online_payments_html = (REF / "online-payments" / "index.html").read_text(encoding="utf-8")
        for slug in tier1_slugs:
            self.assertIn(f'href="/reference/{slug}/"', online_payments_html)

    def test_top_k_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/top-k/"', html, "Missing from reference/index.html: top-k")
        self.assertIn("https://ngpestelos.com/reference/top-k/", locs, "Missing from sitemap.xml: top-k")
        entry_html = (REF / "top-k" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        self.assertIn('<h2 id="first-principles">', entry_html)
        sm_html = (REF / "softmax" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/top-k/"', sm_html)

    def test_jude_1_2_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/jude-1-2/"', html, "Missing from reference/index.html: jude-1-2")
        self.assertIn("https://ngpestelos.com/reference/jude-1-2/", locs, "Missing from sitemap.xml: jude-1-2")
        entry_html = (REF / "jude-1-2" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        self.assertIn('id="first-principles"', entry_html)

    def test_esp32_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/esp32/"', html, "Missing from reference/index.html: esp32")
        self.assertIn("https://ngpestelos.com/reference/esp32/", locs, "Missing from sitemap.xml: esp32")
        entry_html = (REF / "esp32" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        self.assertIn('<h2 id="first-principles">', entry_html)
        for sibling in ("ohms-law", "volts", "watts"):
            sibling_html = (REF / sibling / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="/reference/esp32/"', sibling_html, f"Missing ESP32 link in {sibling}")

    def test_self_attention_reference_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        self.assertIn('href="/reference/self-attention/"', html, "Missing from reference/index.html: self-attention")
        self.assertIn("https://ngpestelos.com/reference/self-attention/", locs, "Missing from sitemap.xml: self-attention")
        entry_html = (REF / "self-attention" / "index.html").read_text(encoding="utf-8")
        self.assertIn("application/ld+json", entry_html)
        self.assertIn('"@type":"DefinedTerm"', entry_html)
        self.assertIn('<h2 id="first-principles">', entry_html)
        att_html = (REF / "attention" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/self-attention/"', att_html)
        trans_html = (REF / "transformer-architecture" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/self-attention/"', trans_html)

    def test_transformer_block_and_lm_head_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        for slug in ("transformer-block", "lm-head"):
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(
                f"https://ngpestelos.com/reference/{slug}/",
                locs,
                f"Missing from sitemap.xml: {slug}",
            )
            entry_html = (REF / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn("application/ld+json", entry_html)
            self.assertIn('"@type":"DefinedTerm"', entry_html)
            self.assertIn('<h2 id="first-principles">', entry_html)
        trans_html = (REF / "transformer-architecture" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/transformer-block/"', trans_html)
        self.assertIn('href="/reference/lm-head/"', trans_html)
        self_attn_html = (REF / "self-attention" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/transformer-block/"', self_attn_html)
        moe_html = (REF / "mixture-of-experts" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/reference/transformer-block/"', moe_html)

    def test_reference_numbered_toc_suppresses_list_style(self):
        for path in sorted(REF.glob("*/index.html")):
            html = path.read_text(encoding="utf-8")
            m = re.search(r"<nav class=[\"\']toc[\"\'][^>]*>(.*?)</nav>", html, re.S)
            if not m:
                continue
            toc_html = m.group(1)
            if re.search(r"<li>\s*<a[^>]*>\s*\d+\.", toc_html):
                with self.subTest(slug=path.parent.name):
                    self.assertRegex(
                        html,
                        r"\.toc\s+ol\s*\{[^}]*list-style:\s*none",
                        f"Numbered TOC in {path.parent.name} missing 'list-style: none' styling",
                    )

    def test_geometry_references_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        geom_slugs = ("triangle-perimeter", "triangle-inequality-theorem", "polygon-perimeter")
        for slug in geom_slugs:
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(f"https://ngpestelos.com/reference/{slug}/", locs, f"Missing from sitemap.xml: {slug}")
            entry_html = (REF / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn("application/ld+json", entry_html)
            self.assertIn('"@type":"DefinedTerm"', entry_html)
            self.assertIn('id="first-principles"', entry_html)

    def test_foundational_math_references_registered(self):
        html = (REF / "index.html").read_text(encoding="utf-8")
        locs = sitemap_locs(SITEMAP.read_text(encoding="utf-8"))
        math_slugs = (
            "absolute-value-inequalities",
            "circle-fundamentals",
            "composite-shapes",
            "compound-inequalities",
            "domain-and-range",
            "exponent-rules",
            "exponential-functions",
            "function-transformations",
            "linear-equation-forms",
            "linear-systems-classification",
            "piecewise-functions",
            "polynomial-factoring",
            "properties-of-polygons",
            "radical-operations",
            "systems-of-linear-equations",
        )
        for slug in math_slugs:
            self.assertIn(f'href="/reference/{slug}/"', html, f"Missing from reference/index.html: {slug}")
            self.assertIn(
                f"https://ngpestelos.com/reference/{slug}/",
                locs,
                f"Missing from sitemap.xml: {slug}",
            )
            entry_html = (REF / slug / "index.html").read_text(encoding="utf-8")
            self.assertIn("application/ld+json", entry_html)
            self.assertIn('"@type":"DefinedTerm"', entry_html)
            self.assertIn('id="first-principles"', entry_html)


# Grandfathered legacy baselines pinned at 9a255a89ba (no regrowth; stale entries fail).
LEGACY_KATEX_DOLLAR_LIVE = {
    "agents": 1,
    "artificial-intelligence": 1,
    "autoregressive": 1,
    "context-engineering": 1,
    "deep-neural-networks": 1,
    "llm-inference": 1,
    "machine-learning": 1,
    "natural-language-processing": 1,
    "ooda-loop": 1,
    "pomdp": 1,
    "prompt-engineering": 1,
    "transformer-architecture": 1,
}
LEGACY_KATEX_DOLLAR_SNAPSHOTS = {
    "agents-20260908": 1,
    "agents-before-pomdp-20260908": 1,
    "autoregressive-20260909": 1,
    "large-language-models-20260908": 1,
    "transformer-architecture-20260911": 1,
}
LEGACY_MISSING_FIRST_PRINCIPLES = frozenset({
    "adversarial-agent-review", "agent-substrate", "ai-agent-observability",
    "amdahls-law", "andy-matuschak", "artificial-intelligence", "atomic-note",
    "attention", "big-design-up-front", "bm25", "chiquito", "computer-vision",
    "consciousness", "context-engineering", "context-window", "continuous-batching",
    "culture", "dead-internet-theory", "deep-neural-networks", "eastern-han",
    "embeddings", "epistemology", "evergreen-notes", "exponential-backoff",
    "exponential-decay", "exponential-growth", "fail-closed", "fine-tuning",
    "firewall-llm", "first-principles", "foveation", "frontier-models",
    "gustafsons-law", "hanlons-razor", "how-to-take-smart-notes",
    "intermediate-packets", "kitbashing", "leiningen-and-the-ants",
    "linking-your-thinking", "llm-evaluations", "llm-gateway", "llm-inference",
    "llm-mutation-testing", "lupang-hinirang", "machine-learning", "map-of-content",
    "marginal-price", "memex", "model-router", "model-transfer",
    "natural-language-processing", "neural-networks", "nick-milo", "niklas-luhmann",
    "ooda-loop", "perception", "personal-knowledge-management",
    "plan-approve-execute", "pre-training", "prompt", "prompt-caching",
    "prompt-engineering", "prompt-injection", "prosody", "recursion",
    "reinforcement-learning", "retrieval-augmented-generation", "reward-hacking",
    "romance-of-the-three-kingdoms", "rule-britannia", "semantic-caching",
    "shisa-kanko", "silence-as-communication", "softmax", "sonke-ahrens",
    "steelmanning", "subvocalization", "supervised-learning", "sycophancy",
    "theory-of-constraints", "tiago-forte", "time-to-first-token",
    "toctou-race-condition", "tokens", "unsupervised-learning", "url-urn-uri",
    "vannevar-bush", "vector", "vector-search", "x402", "zettelkasten",
    "zhuge-liang",
})
LEGACY_MISSING_BACK_TO_TOP = frozenset({
    "polygon-perimeter",
    "triangle-inequality-theorem",
    "triangle-perimeter",
})
LEGACY_EMDASH_COUNTS = {
    "adversarial-agent-review": 7,
    "artificial-intelligence": 4,
    "context-engineering": 5,
    "deep-neural-networks": 5,
    "epistemology": 8,
    "exponential-backoff": 15,
    "exponential-decay": 2,
    "exponential-growth": 3,
    "frontier-models": 6,
    "natural-language-processing": 4,
    "nick-milo": 1,
    "ooda-loop": 5,
    "prompt-engineering": 8,
    "retrieval-augmented-generation": 9,
    "silence-as-communication": 8,
    "softmax": 6,
    "steelmanning": 1,
    "sycophancy": 3,
    "tiago-forte": 6,
    "toctou-race-condition": 13,
    "url-urn-uri": 10,
    "zettelkasten": 1,
}

_KATEX_BASE_DELIMITERS = {
    ("$$", "$$", True),
    (r"\(", r"\)", False),
    (r"\[", r"\]", True),
}
_KATEX_DOLLAR_DELIMITER = ("$", "$", False)
_KATEX_SCRIPT_SRC_RE = re.compile(r"(?:katex|auto-render)", re.I)
_CLASSIC_JS_SCRIPT_TYPES = frozenset({
    "",
    "text/javascript",
    "application/javascript",
    "text/ecmascript",
    "application/ecmascript",
    "text/javascript1.0",
    "text/javascript1.1",
    "text/javascript1.2",
    "text/javascript1.3",
    "text/javascript1.4",
    "text/javascript1.5",
    "text/jscript",
    "text/livescript",
    "text/x-ecmascript",
    "text/x-javascript",
    "application/x-ecmascript",
    "application/x-javascript",
})
_HTML_TAG_STRIP_RE = re.compile(
    rb"(?is)<!--.*?-->|<!DOCTYPE[^>]*>|</?[a-zA-Z][a-zA-Z0-9:-]*(?:\s+[^<>]*)?/?>"
)
_FORMULA_RE = re.compile(rb"(?s)\$\$.*?\$\$|\\\(.*?\\\)|\\\[.*?\\\]")
_PRIVATE_PATTERNS = ("para.ngpcloud.org", "/Users/", "~/src/")
_RAW_CALLOUT_RE = re.compile(r"(?:>|&gt;)\s*\[![a-zA-Z]")
_NON_PUBLISHABLE_DIRS = frozenset({
    ".git", ".worktrees", ".github", ".venv", "__pycache__", "node_modules",
})
_KATEX_NODE_SCRIPT = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const batches = JSON.parse(fs.readFileSync(0, 'utf8'));
const hasOwn = Object.prototype.hasOwnProperty;
const isValidEntry = (d) => (
  d !== null && typeof d === 'object' && !Array.isArray(d)
  && Object.keys(d).length === 3
  && hasOwn.call(d, 'left') && typeof d.left === 'string'
  && hasOwn.call(d, 'right') && typeof d.right === 'string'
  && hasOwn.call(d, 'display') && typeof d.display === 'boolean'
);
const out = batches.map((blocks) => {
  const calls = [];
  let hadError = false;
  for (const [kind, code] of blocks) {
    const listeners = [];
    const body = {};
    const noop = () => {};
    const onEvent = (ev, cb) => {
      if ((ev === 'DOMContentLoaded' || ev === 'load') && typeof cb === 'function') {
        listeners.push(cb);
      }
    };
    const record = (_el, opts) => {
      if (opts !== null && typeof opts === 'object' && hasOwn.call(opts, 'delimiters')) {
        const raw = opts.delimiters;
        if (Array.isArray(raw) && raw.length > 0) {
          const parsed = [];
          let ok = true;
          for (let i = 0; i < raw.length; i += 1) {
            if (!hasOwn.call(raw, i) || !isValidEntry(raw[i])) {
              ok = false;
              break;
            }
            parsed.push([raw[i].left, raw[i].right, raw[i].display]);
          }
          if (ok) {
            calls.push(parsed);
            return;
          }
        }
      }
      calls.push(null);
    };
    const doc = {
      body,
      readyState: 'loading',
      addEventListener: onEvent,
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    const win = {
      document: doc,
      addEventListener: onEvent,
      renderMathInElement: record,
      onload: null,
    };
    const sandbox = {
      document: doc,
      window: win,
      self: win,
      addEventListener: onEvent,
      console: { log: noop, warn: noop, error: noop },
      renderMathInElement: record,
    };
    Object.defineProperty(sandbox, '__katexFire', {
      value: () => {
        for (const cb of listeners) cb();
        if (typeof win.onload === 'function') win.onload();
      },
      writable: false,
      configurable: false,
      enumerable: false,
    });
    const ctx = vm.createContext(sandbox);
    const source = kind === 'handler'
      ? `(function(event){\n${code}\n}).call(document.body, {});`
      : code;
    try {
      vm.runInContext(source, ctx, { timeout: 100 });
      vm.runInContext('__katexFire();', ctx, { timeout: 100 });
    } catch (_err) {
      hadError = true;
    }
  }
  return { calls, hadError };
});
process.stdout.write(JSON.stringify(out));
"""
_KATEX_JS_CACHE: dict[tuple[tuple[str, str], ...], tuple[list[list[tuple[str, str, bool]] | None], bool]] = {}


class _JsContextParser(HTMLParser):
    """Collect executable JS blocks (<script> bodies and on* handlers) and KaTeX script srcs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.has_katex_script_src = False
        self.katex_js_blocks: list[tuple[str, str]] = []
        self._in_js_script = False
        self._script_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        d = {k.lower(): (v or "") for k, v in attrs}
        for k, v in d.items():
            if k.startswith("on") and len(k) > 2 and "renderMathInElement" in v:
                self.katex_js_blocks.append(("handler", v))
        if tag == "script":
            src = d.get("src", "")
            script_type = d.get("type", "").strip().lower().split(";", 1)[0]
            if src and _KATEX_SCRIPT_SRC_RE.search(src):
                self.has_katex_script_src = True
            if "src" not in d and script_type in _CLASSIC_JS_SCRIPT_TYPES:
                self._in_js_script = True
                self._script_parts = []

    def handle_endtag(self, tag: str):
        if tag.lower() == "script" and self._in_js_script:
            code = "".join(self._script_parts)
            if "renderMathInElement" in code:
                self.katex_js_blocks.append(("script", code))
            self._in_js_script = False
            self._script_parts = []

    def handle_data(self, data: str):
        if self._in_js_script:
            self._script_parts.append(data)


def _extract_katex_context(raw: bytes) -> tuple[bool, tuple[tuple[str, str], ...]]:
    parser = _JsContextParser()
    parser.feed(raw.decode("utf-8", errors="surrogateescape"))
    parser.close()
    return parser.has_katex_script_src, tuple(parser.katex_js_blocks)


def _eval_katex_js_batch(batches: list[tuple[tuple[str, str], ...]]) -> None:
    """Evaluate uncached JS block tuples in one isolated node:vm process."""
    missing = list(dict.fromkeys(b for b in batches if b and b not in _KATEX_JS_CACHE))
    if not missing:
        return
    try:
        proc = subprocess.run(
            ["node", "-e", _KATEX_NODE_SCRIPT],
            input=json.dumps([[list(item) for item in b] for b in missing]),
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("node is required to parse KaTeX JS configuration") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"node KaTeX parser failed: {exc.stderr.strip()}") from exc
    results = json.loads(proc.stdout)
    for key, item in zip(missing, results, strict=True):
        parsed_calls: list[list[tuple[str, str, bool]] | None] = [
            None if call is None else [(left, right, display) for left, right, display in call]
            for call in item["calls"]
        ]
        _KATEX_JS_CACHE[key] = (parsed_calls, bool(item["hadError"]))


def _parse_katex_calls(raw: bytes) -> tuple[bool, list[list[tuple[str, str, bool]] | None]]:
    """Parse active renderMathInElement delimiter lists via Node's V8 (node:vm).

    Supported grammar: executable classic <script> bodies (absent src attribute
    and empty or classic JavaScript MIME type) and on* event handler attributes
    (evaluated as function bodies) referencing renderMathInElement, executed in
    an isolated node:vm context with 100ms timeout on both top-level execution
    and DOMContentLoaded/load/window.onload callbacks. Each call must pass an
    object with own property `delimiters` containing a non-empty dense array of
    3-key {left, right, display} objects. Syntax errors, runtime errors,
    timeouts, sparse/empty arrays, nested options, or invalid types fail closed
    (None entry, dollar count 0 for the page).
    Non-goals: dynamic DOM-dependent control flow, click/scroll handlers, and
    runtime-fetched configs are out of scope.
    """
    has_src, blocks = _extract_katex_context(raw)
    if not blocks:
        return has_src, []
    _eval_katex_js_batch([blocks])
    parsed_calls, had_error = _KATEX_JS_CACHE[blocks]
    calls = list(parsed_calls)
    if had_error:
        calls.append(None)
    uses_katex = has_src or bool(calls)
    return uses_katex, calls


def count_katex_dollar_delimiters(raw: bytes) -> int:
    uses_katex, parsed_calls = _parse_katex_calls(raw)
    if not uses_katex or not parsed_calls or any(entries is None for entries in parsed_calls):
        return 0
    return sum(
        1
        for entries in parsed_calls
        for item in entries
        if item == _KATEX_DOLLAR_DELIMITER
    )


def check_katex_bytes(raw: bytes, *, allow_dollar: bool = False) -> list[str]:
    """Validate binary KaTeX safety: control bytes, formula whitespace, JS delimiters."""
    errors: list[str] = []
    if any(b < 32 and b not in (9, 10, 13) for b in raw):
        errors.append("corrupted control bytes found")
    text = re.sub(rb"(?is)<(?:script|style)\b.*?</(?:script|style)>", b"", raw)
    text = _HTML_TAG_STRIP_RE.sub(b"", text).replace(b"\r\n", b"\n")
    for formula in _FORMULA_RE.findall(text):
        if b"\r" in formula or b"\t" in formula:
            errors.append("CR/TAB in formula: check macro prefixes")
            break
    uses_katex, parsed_calls = _parse_katex_calls(raw)
    if uses_katex:
        if not parsed_calls:
            errors.append("literal delimiter configuration required")
        else:
            allowed = (
                _KATEX_BASE_DELIMITERS | {_KATEX_DOLLAR_DELIMITER}
                if allow_dollar
                else _KATEX_BASE_DELIMITERS
            )
            missing_config = False
            bad_delim = False
            for entries in parsed_calls:
                if entries is None:
                    missing_config = True
                    continue
                if any(item not in allowed for item in entries):
                    bad_delim = True
            if missing_config:
                errors.append("literal delimiter configuration required")
            if bad_delim:
                errors.append("invalid JS math delimiters")
    return errors


def allowed_katex_dollar_count(rel_path: str) -> int:
    m = re.fullmatch(r"reference/([^/]+)/index\.html", rel_path)
    if not m:
        return 0
    slug = m.group(1)
    if slug in LEGACY_KATEX_DOLLAR_LIVE:
        return LEGACY_KATEX_DOLLAR_LIVE[slug]
    if slug in LEGACY_KATEX_DOLLAR_SNAPSHOTS:
        return LEGACY_KATEX_DOLLAR_SNAPSHOTS[slug]
    if is_snapshot_slug(slug):
        base_slug = SNAPSHOT_SLUG.sub("", slug)
        if base_slug in LEGACY_KATEX_DOLLAR_LIVE:
            return LEGACY_KATEX_DOLLAR_LIVE[base_slug]
    return 0


def private_path_leaks(html: str) -> list[str]:
    return [token for token in _PRIVATE_PATTERNS if token in html]


class _RawMarkdownScanParser(HTMLParser):
    _CODE_TAGS = frozenset({"pre", "code", "script", "style"})
    _BLOCK_BREAK_TAGS = frozenset({
        "p", "div", "section", "article", "main", "header", "footer", "nav",
        "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "blockquote",
        "table", "tr", "td", "th", "br", "hr",
    })

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.descriptions: list[tuple[str, str]] = []
        self._code_stack: list[str] = []
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        if tag == "meta":
            d = {k.lower(): (v or "") for k, v in attrs}
            if d.get("name", "").lower() == "description":
                self.descriptions.append(("description", d.get("content", "")))
            if d.get("property", "").lower() == "og:description":
                self.descriptions.append(("og:description", d.get("content", "")))
        if tag in self._CODE_TAGS:
            self._code_stack.append(tag)
            self._chunks.append("\n")
        elif tag in self._BLOCK_BREAK_TAGS and not self._code_stack:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag in self._CODE_TAGS and tag in self._code_stack:
            while self._code_stack:
                popped = self._code_stack.pop()
                if popped == tag:
                    break
            self._chunks.append("\n")
        elif tag in self._BLOCK_BREAK_TAGS and not self._code_stack:
            self._chunks.append("\n")

    def handle_data(self, data: str):
        if not self._code_stack:
            self._chunks.append(data)

    @property
    def visible_text(self) -> str:
        return "".join(self._chunks)


def raw_markdown_leaks(html: str) -> list[str]:
    errors: list[str] = []
    parser = _RawMarkdownScanParser()
    parser.feed(html)
    parser.close()
    visible = parser.visible_text
    if _RAW_CALLOUT_RE.search(visible):
        errors.append("raw callout marker in body")
    if "![[" in visible:
        errors.append("raw Obsidian embed in body")
    for field, value in parser.descriptions:
        if _RAW_CALLOUT_RE.search(value):
            errors.append(f"raw callout marker in {field}")
        if "![[" in value:
            errors.append(f"raw Obsidian embed in {field}")
    return errors


class _TocAndIdsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.h2_ids: set[str] = set()
        self.toc_anchors: list[str] = []
        self._toc_stack: list[tuple[str, int]] = []
        self._skip_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_stack.append(tag)
            return
        if self._skip_stack:
            return
        d = {k.lower(): (v or "") for k, v in attrs}
        el_id = d.get("id", "")
        if el_id:
            self.ids.add(el_id)
            if tag == "h2":
                self.h2_ids.add(el_id)
        if self._toc_stack:
            top_tag, depth = self._toc_stack[-1]
            if tag == top_tag:
                self._toc_stack[-1] = (top_tag, depth + 1)
            if tag == "a":
                href = d.get("href", "")
                if href.startswith("#") and len(href) > 1:
                    self.toc_anchors.append(href[1:])
        elif tag in ("nav", "div") and "toc" in d.get("class", "").split():
            self._toc_stack.append((tag, 1))

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if self._skip_stack:
            if self._skip_stack[-1] == tag:
                self._skip_stack.pop()
            return
        if self._toc_stack:
            top_tag, depth = self._toc_stack[-1]
            if tag == top_tag:
                if depth == 1:
                    self._toc_stack.pop()
                else:
                    self._toc_stack[-1] = (top_tag, depth - 1)


def broken_toc_anchors(html: str) -> list[str]:
    parser = _TocAndIdsParser()
    parser.feed(html)
    parser.close()
    return [anchor for anchor in parser.toc_anchors if anchor not in parser.ids]


class _EmDashOutsideReferencesParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self._ref_container: tuple[str, int] | None = None
        self._in_ref_heading_section = False
        self._ref_heading_level = 2
        self.count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_stack.append(tag)
            return
        if self._skip_stack:
            return
        d = {k.lower(): (v or "") for k, v in attrs}
        if self._ref_container is not None:
            ctag, depth = self._ref_container
            if tag == ctag:
                self._ref_container = (ctag, depth + 1)
            return
        if self._in_ref_heading_section:
            if (
                tag in ("h1", "h2", "footer")
                or (tag == "h3" and self._ref_heading_level >= 3)
                or (tag == "section" and d.get("id") != "references")
            ):
                self._in_ref_heading_section = False
        if d.get("id") == "references":
            if tag in ("h1", "h2", "h3"):
                self._in_ref_heading_section = True
                self._ref_heading_level = int(tag[1])
            else:
                self._ref_container = (tag, 1)

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if self._skip_stack:
            if self._skip_stack[-1] == tag:
                self._skip_stack.pop()
            return
        if self._ref_container is not None:
            ctag, depth = self._ref_container
            if tag == ctag:
                if depth == 1:
                    self._ref_container = None
                else:
                    self._ref_container = (ctag, depth - 1)
        elif self._in_ref_heading_section and tag in ("section", "main", "article"):
            self._in_ref_heading_section = False

    def handle_data(self, data: str):
        if self._skip_stack or self._ref_container is not None or self._in_ref_heading_section:
            return
        self.count += data.count("\u2014")


def count_emdashes_outside_references(html: str) -> int:
    parser = _EmDashOutsideReferencesParser()
    parser.feed(html)
    parser.close()
    return parser.count


def has_first_principles_heading(html: str) -> bool:
    parser = _TocAndIdsParser()
    parser.feed(html)
    parser.close()
    return "first-principles" in parser.h2_ids


def has_back_to_top(html: str) -> bool:
    parser = _TocAndIdsParser()
    parser.feed(html)
    parser.close()
    return "backToTop" in parser.ids


def check_legacy_set_no_regrowth(observed: set[str], legacy: frozenset[str], label: str) -> list[str]:
    errors: list[str] = []
    new_bad = sorted(observed - legacy)
    stale = sorted(legacy - observed)
    if new_bad:
        errors.append(f"new {label} violation(s): {', '.join(new_bad)}")
    if stale:
        errors.append(f"stale {label} exemption(s): {', '.join(stale)}")
    return errors


def check_legacy_counts_no_regrowth(observed: dict[str, int], legacy: dict[str, int], label: str) -> list[str]:
    errors: list[str] = []
    for slug, count in sorted(observed.items()):
        expected = legacy.get(slug, 0)
        if count > expected:
            errors.append(f"{slug}: {label} count grew ({count} > {expected})")
    for slug, expected in sorted(legacy.items()):
        actual = observed.get(slug, 0)
        if actual < expected:
            errors.append(f"{slug}: stale {label} exemption ({actual} < {expected})")
    return errors


def _site_html_files() -> list[Path]:
    return sorted(
        p for p in ROOT.rglob("*.html")
        if not any(part in _NON_PUBLISHABLE_DIRS for part in p.relative_to(ROOT).parts)
    )


class SiteQualityGuardTests(unittest.TestCase):
    def test_site_has_no_private_vault_or_local_paths(self):
        for path in _site_html_files():
            rel = str(path.relative_to(ROOT))
            with self.subTest(page=rel):
                self.assertEqual([], private_path_leaks(path.read_text(encoding="utf-8")))

    def test_site_has_no_raw_markdown_callouts_or_embeds(self):
        for path in _site_html_files():
            rel = str(path.relative_to(ROOT))
            with self.subTest(page=rel):
                self.assertEqual([], raw_markdown_leaks(path.read_text(encoding="utf-8")))

    def test_site_katex_guards_and_control_bytes(self):
        observed_live_dollar: dict[str, int] = {}
        observed_pinned_snapshot_dollar: dict[str, int] = {}
        pages = [(str(path.relative_to(ROOT)), path.read_bytes()) for path in _site_html_files()]
        _eval_katex_js_batch([_extract_katex_context(raw)[1] for _, raw in pages])
        for rel, raw in pages:
            allowed_dollar = allowed_katex_dollar_count(rel)
            dollar_count = count_katex_dollar_delimiters(raw)
            with self.subTest(page=rel):
                self.assertEqual(
                    [],
                    check_katex_bytes(raw, allow_dollar=allowed_dollar > 0),
                )
                self.assertLessEqual(
                    dollar_count,
                    allowed_dollar,
                    f"unexpected/extra $ delimiter config ({dollar_count} > {allowed_dollar})",
                )
            m = re.fullmatch(r"reference/([^/]+)/index\.html", rel)
            if m and dollar_count:
                slug = m.group(1)
                if not is_snapshot_slug(slug):
                    observed_live_dollar[slug] = dollar_count
                elif slug in LEGACY_KATEX_DOLLAR_SNAPSHOTS:
                    observed_pinned_snapshot_dollar[slug] = dollar_count
        self.assertEqual(
            [],
            check_legacy_counts_no_regrowth(
                observed_live_dollar, LEGACY_KATEX_DOLLAR_LIVE, "live KaTeX $ delimiter"
            ),
        )
        self.assertEqual(
            [],
            check_legacy_counts_no_regrowth(
                observed_pinned_snapshot_dollar,
                LEGACY_KATEX_DOLLAR_SNAPSHOTS,
                "pinned snapshot KaTeX $ delimiter",
            ),
        )

    def test_reference_toc_anchors_resolve(self):
        for path in sorted(REF.glob("*/index.html")):
            rel = str(path.relative_to(ROOT))
            with self.subTest(page=rel):
                self.assertEqual([], broken_toc_anchors(path.read_text(encoding="utf-8")))

    def test_reference_entries_first_principles_and_back_to_top_no_regrowth(self):
        missing_fp: set[str] = set()
        missing_btt: set[str] = set()
        for path in sorted(REF.glob("*/index.html")):
            slug = path.parent.name
            if is_snapshot_slug(slug):
                continue
            html = path.read_text(encoding="utf-8")
            if not has_first_principles_heading(html):
                missing_fp.add(slug)
            if not has_back_to_top(html):
                missing_btt.add(slug)
        self.assertEqual([], check_legacy_set_no_regrowth(missing_fp, LEGACY_MISSING_FIRST_PRINCIPLES, 'first-principles'))
        self.assertEqual([], check_legacy_set_no_regrowth(missing_btt, LEGACY_MISSING_BACK_TO_TOP, 'backToTop'))

    def test_reference_entries_emdash_outside_references_no_regrowth(self):
        observed: dict[str, int] = {}
        for path in sorted(REF.glob("*/index.html")):
            slug = path.parent.name
            if is_snapshot_slug(slug):
                continue
            count = count_emdashes_outside_references(path.read_text(encoding="utf-8"))
            if count:
                observed[slug] = count
        self.assertEqual([], check_legacy_counts_no_regrowth(observed, LEGACY_EMDASH_COUNTS, "em-dash outside #references"))

    def test_guard_helpers_catch_synthetic_defects_and_accept_valid_cases(self):
        # Privacy
        for leak in ("https://para.ngpcloud.org/note", "/Users/ngpestelos/src/a", "~/src/b"):
            self.assertTrue(private_path_leaks(f"<p>{leak}</p>"), leak)
        self.assertEqual([], private_path_leaks("<p>https://ngpestelos.com/reference/x/</p>"))

        # Callouts & embeds in body vs illustrative code (including nested pre/code) vs meta descriptions
        self.assertTrue(raw_markdown_leaks("<p>&gt; [!tldr] summary</p>"))
        self.assertTrue(raw_markdown_leaks("<p>> [!note] summary</p>"))
        self.assertTrue(raw_markdown_leaks("<p>![[secret.png]]</p>"))
        self.assertTrue(raw_markdown_leaks('<meta name="description" content="Example &gt; [!tldr].">'))
        self.assertTrue(raw_markdown_leaks('<meta property="og:description" content="Example ![[img]].">'))
        self.assertEqual(
            [],
            raw_markdown_leaks(
                '<meta name="description" content="Example.">'
                "<p>Example <code>&gt; [!tldr]</code> and <code>![[img]]</code>.</p>"
                "<pre><code>> [!note]\n![[img.png]]</code></pre>"
                "<pre><code>foo</code>\n![[example]]</pre>"
            ),
        )

        # KaTeX CRLF, bare CR, TAB (including literal < inequality), control bytes, delimiters, CSS-only
        def katex_page(delims: bytes, formula: bytes = b"$$x=1$$") -> bytes:
            return (
                b'<script src="katex.js"></script><script>'
                b"renderMathInElement(document.body, {delimiters: ["
                + delims
                + b"]});</script><p>"
                + formula
                + b"</p>"
            )

        good_delims = br"{left: '\\(', right: '\\)', display: false}"
        self.assertEqual([], check_katex_bytes(b"<p>\tOK\r\n</p>" + katex_page(good_delims, b"$$x\r\n=1$$")))
        self.assertTrue(check_katex_bytes(katex_page(good_delims, b"$$x\r=1$$")))
        self.assertTrue(check_katex_bytes(katex_page(good_delims, b"$$x\t=1$$")))
        self.assertTrue(check_katex_bytes(b"<p>$$x < y\t+ z$$</p>"))
        self.assertTrue(check_katex_bytes(b"<p>$$x<y\t+z$$</p>"))
        self.assertTrue(check_katex_bytes(b"<p>\x0c</p>" + katex_page(good_delims)))
        self.assertTrue(check_katex_bytes(katex_page(br"{left: '\(', right: '\)', display: false}")))
        # Unrelated delimiters object or renamed property must not satisfy renderMathInElement
        self.assertTrue(
            check_katex_bytes(
                b'<script src="katex.js"></script><script>'
                b'const unused={delimiters:[{left:"$$",right:"$$",display:true}]};'
                b"renderMathInElement(document.body);</script>"
            )
        )
        self.assertTrue(
            check_katex_bytes(
                b'<script src="katex.js"></script><script>'
                b"renderMathInElement(document.body, {old_delimiters:[{left:'$',right:'$',display:false}]});"
                b"</script>",
                allow_dollar=True,
            )
        )
        # Commented-out or overridden delimiter arrays must fail both check and dollar count
        commented_delims = (
            b'<script src="katex.js"></script><script>'
            b"renderMathInElement(document.body, {/* delimiters:[{left:'$',right:'$',display:false}] */});"
            b"</script>"
        )
        self.assertTrue(check_katex_bytes(commented_delims, allow_dollar=True))
        self.assertEqual(0, count_katex_dollar_delimiters(commented_delims))
        overridden_delims = (
            b'<script src="katex.js"></script><script>'
            b"renderMathInElement(document.body, {delimiters:[{left:'$',right:'$',display:false}], delimiters: []});"
            b"</script>"
        )
        self.assertTrue(check_katex_bytes(overridden_delims, allow_dollar=True))
        self.assertEqual(0, count_katex_dollar_delimiters(overridden_delims))
        # Missing array comma, nested options object, sparse array, or bad field type fail closed
        missing_comma = katex_page(
            b"{left: '$$', right: '$$', display: true} {left: '$', right: '$', display: false}"
        )
        self.assertTrue(check_katex_bytes(missing_comma, allow_dollar=True))
        self.assertEqual(0, count_katex_dollar_delimiters(missing_comma))
        trailing_comma = katex_page(
            b"{left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false},"
        )
        self.assertEqual([], check_katex_bytes(trailing_comma, allow_dollar=True))
        self.assertEqual(1, count_katex_dollar_delimiters(trailing_comma))
        nested_options = (
            b'<script src="katex.js"></script><script>'
            b"renderMathInElement(document.body, {options: {delimiters:[{left:'$',right:'$',display:false}]}});"
            b"</script>"
        )
        self.assertTrue(check_katex_bytes(nested_options, allow_dollar=True))
        self.assertEqual(0, count_katex_dollar_delimiters(nested_options))
        sparse_array = katex_page(b"{left: '$$', right: '$$', display: true}, ,")
        self.assertTrue(check_katex_bytes(sparse_array))
        bad_field_type = katex_page(b"{left: '$$', right: '$$', display: 'true'}")
        self.assertTrue(check_katex_bytes(bad_field_type))
        # Commented or string-literal renderMathInElement on a non-KaTeX page stays clean
        self.assertEqual([], check_katex_bytes(b'<script>// renderMathInElement(document.body)</script>'))
        self.assertEqual([], check_katex_bytes(b'<script>const s = "renderMathInElement(document.body)";</script>'))
        # Inactive script bodies (custom type or present empty src) cannot satisfy KaTeX config
        for inactive in (
            b'<script src="katex.js"></script><script type="text/x-template">'
            b"renderMathInElement(document.body, {delimiters:[{left:'$',right:'$',display:false}]});</script>",
            b'<script src="katex.js"></script><script src="">'
            b"renderMathInElement(document.body, {delimiters:[{left:'$',right:'$',display:false}]});</script>",
        ):
            self.assertTrue(check_katex_bytes(inactive, allow_dollar=True))
            self.assertEqual(0, count_katex_dollar_delimiters(inactive))
        # Event handler function bodies accept `return`, while failed pages return dollar count 0
        handler_return = (
            b'<script src="katex.js" onload="return renderMathInElement(document.body, '
            b"{delimiters:[{left:'$',right:'$',display:false}]});\"></script>"
        )
        self.assertEqual([], check_katex_bytes(handler_return, allow_dollar=True))
        self.assertEqual(1, count_katex_dollar_delimiters(handler_return))
        for partial_fail in (
            b'<script src="katex.js" onload="renderMathInElement(document.body, '
            b"{delimiters:[{left:'$',right:'$',display:false}]}); throw Error();\"></script>",
            b'<script src="katex.js"></script>'
            b"<script>renderMathInElement(document.body, {delimiters:[{left:'$',right:'$',display:false}]});</script>"
            b"<script>renderMathInElement(document.body, {delimiters:[]});</script>",
        ):
            self.assertTrue(check_katex_bytes(partial_fail, allow_dollar=True))
            self.assertEqual(0, count_katex_dollar_delimiters(partial_fail))
        # Load callbacks run under the 100ms timeout and fail closed on stall
        for slow_cb in (
            b'<script src="katex.js"></script><script>window.onload = () => { const end = Date.now()+300; '
            b"while(Date.now()<end){} renderMathInElement(document.body,{delimiters:[{left:'$',right:'$',display:false}]}); };</script>",
            b'<script src="katex.js"></script><script>window.addEventListener("load", () => { const end = Date.now()+300; '
            b"while(Date.now()<end){} renderMathInElement(document.body,{delimiters:[{left:'$',right:'$',display:false}]}); });</script>",
        ):
            self.assertTrue(check_katex_bytes(slow_cb, allow_dollar=True))
            self.assertEqual(0, count_katex_dollar_delimiters(slow_cb))
        # Ordinary prose/code mentioning auto-render or katex.js must not trigger KaTeX JS gate
        self.assertEqual([], check_katex_bytes(b"<p>We auto-render the preview.</p>"))
        self.assertEqual([], check_katex_bytes(b"<code>katex.js</code>"))
        # Actual unconfigured KaTeX script still fails
        self.assertTrue(check_katex_bytes(b'<script src="https://cdn.example/katex.min.js"></script>'))
        dollar_page = katex_page(b"{left: '$', right: '$', display: false}")
        self.assertTrue(check_katex_bytes(dollar_page, allow_dollar=False))
        self.assertEqual([], check_katex_bytes(dollar_page, allow_dollar=True))
        self.assertEqual([], check_katex_bytes(b"<style>.katex-display { overflow-x: auto; }</style>"))
        # Faithful snapshot of legacy live $ page vs new page
        self.assertEqual(1, allowed_katex_dollar_count("reference/agents-20261229/index.html"))
        self.assertEqual(0, allowed_katex_dollar_count("reference/brand-new/index.html"))
        self.assertEqual(0, allowed_katex_dollar_count("reference/brand-new-20261229/index.html"))

        # Publishable dot-prefixed paths like .well-known are included; .git/.worktrees excluded
        with TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            for rel in (".well-known/page.html", ".git/ignored.html", ".worktrees/ignored.html", "index.html"):
                p = tmp_root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("<p>ok</p>", encoding="utf-8")
            orig_root = globals()["ROOT"]
            globals()["ROOT"] = tmp_root
            try:
                scanned = [str(p.relative_to(tmp_root)) for p in _site_html_files()]
            finally:
                globals()["ROOT"] = orig_root
            self.assertEqual([".well-known/page.html", "index.html"], scanned)

        # TOC anchors (nested divs, single-quoted href, real id vs data-id)
        self.assertEqual(
            ["missing"],
            broken_toc_anchors('<div class="toc"><div>Menu</div><a href="#missing">X</a></div>'),
        )
        self.assertEqual(
            ["missing"],
            broken_toc_anchors("<nav class='toc'><a href='#missing'>X</a></nav><div data-id='missing'></div>"),
        )
        self.assertEqual(
            [],
            broken_toc_anchors("<div class='toc'><div>Menu</div><a href='#ok'>X</a></div><h2 id='ok'>OK</h2>"),
        )

        # Required IDs reject data-id
        self.assertFalse(has_first_principles_heading('<h2 data-id="first-principles">FP</h2>'))
        self.assertTrue(has_first_principles_heading('<h2 id="first-principles">FP</h2>'))
        self.assertFalse(has_back_to_top('<button data-id="backToTop">Top</button>'))
        self.assertTrue(has_back_to_top('<button id="backToTop">Top</button>'))

        # Em-dash counting skips #references but resumes for subsequent sections (e.g. See Also)
        self.assertEqual(
            1,
            count_emdashes_outside_references(
                '<h2 id="references">References</h2><ol><li>Author — 2026</li></ol>'
                '<h2 id="see-also">9. See Also — Related</h2>'
            ),
        )
        self.assertEqual(
            1,
            count_emdashes_outside_references(
                '<section id="references"><ol><li>Author &mdash; 2026</li></ol></section>'
                '<p>After — prose</p>'
            ),
        )

        # TOC anchors for both <nav class="toc"> and <div class="toc">
        for tag in ("nav", "div"):
            self.assertEqual(
                ["missing"],
                broken_toc_anchors(f'<{tag} class="toc"><a href="#ok">Ok</a><a href="#missing">Bad</a></{tag}><h2 id="ok">Ok</h2>'),
            )
            self.assertEqual(
                [],
                broken_toc_anchors(f'<{tag} class="toc"><a href="#ok">Ok</a></{tag}><h2 id="ok">Ok</h2>'),
            )

        # Em-dash outside vs inside #references
        self.assertEqual(2, count_emdashes_outside_references('<p>A — B &mdash; C</p><section id="references"><p>D — E</p></section>'))
        self.assertEqual(0, count_emdashes_outside_references('<p>Clean</p><section id="references"><p>D — E</p></section>'))

        # First-principles heading
        self.assertTrue(has_first_principles_heading('<h2 id="first-principles">1. First Principles</h2>'))
        self.assertFalse(has_first_principles_heading('<div id="first-principles">Not heading</div>'))

        # Non-regrowth & stale-exemption helpers
        baseline_counts = {"exempt": 2}
        self.assertEqual([], check_legacy_counts_no_regrowth({"exempt": 2}, baseline_counts, "em-dash"))
        self.assertTrue(check_legacy_counts_no_regrowth({"exempt": 3}, baseline_counts, "em-dash"))
        self.assertTrue(check_legacy_counts_no_regrowth({"exempt": 1}, baseline_counts, "em-dash"))
        self.assertTrue(check_legacy_counts_no_regrowth({"exempt": 2, "new-page": 1}, baseline_counts, "em-dash"))
        baseline_set = frozenset({"old-page"})
        self.assertEqual([], check_legacy_set_no_regrowth({"old-page"}, baseline_set, "backToTop"))
        self.assertTrue(check_legacy_set_no_regrowth({"old-page", "new-page"}, baseline_set, "backToTop"))
        self.assertTrue(check_legacy_set_no_regrowth(set(), baseline_set, "backToTop"))


if __name__ == "__main__":
    unittest.main()



