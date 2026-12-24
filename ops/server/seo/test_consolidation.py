#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for the 2026-12-07 consolidation: redirect pages for merged
articles, the blog index cards, and the homepage patches. No network.

    python3 -m unittest discover -s ops/server/seo -p 'test_*.py'
"""
import importlib.util
import json
import pathlib
import re
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'nursery-facts'))
import facts  # noqa: E402

_spec = importlib.util.spec_from_file_location('publish_under_test', HERE / 'publish.py')
pub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pub)

REPO_PUBLIC = HERE.parents[2] / 'public'


class RedirectMaps(unittest.TestCase):
    def test_no_slug_is_both_redirected_and_canonicalised(self):
        self.assertFalse(set(pub.REDIRECTED) & set(pub.CANONICAL_TO))

    def test_targets_are_not_themselves_retired(self):
        for slug in pub.REDIRECTED:
            target = pub.REDIRECTED[slug]
            if not target.startswith('/'):
                self.assertNotIn(target, pub.REDIRECTED, slug)
                self.assertNotIn(target, pub.CANONICAL_TO, slug)

    def test_redirect_path(self):
        self.assertEqual(pub.redirect_path('nursery-jeddah'), '/')
        self.assertEqual(pub.redirect_path('best-nursery-guide-jeddah'), '/blog/best-montessori-nursery-jeddah/')

    def test_canonical_links_rewrites_to_the_target(self):
        html = ('<a href="/blog/nursery-jeddah/">a</a><a href="/blog/best-nursery-guide-jeddah/">b</a>'
                '<a href="/blog/nursery-al-faisaliyah-jeddah/">c</a><a href="/blog/nursery-prices-jeddah/">d</a>')
        self.assertEqual(pub.canonical_links(html),
                         '<a href="/">a</a><a href="/blog/best-montessori-nursery-jeddah/">b</a>'
                         '<a href="/">c</a><a href="/blog/nursery-prices-jeddah/">d</a>')

    def test_nginx_has_a_rule_for_every_redirect_that_was_ever_live(self):
        conf = (HERE.parents[1] / 'nginx' / 'montessori-ksa.conf').read_text(encoding='utf-8')
        for slug in pub.REDIRECTED:
            if slug == 'infant-nursery-jeddah-what-to-check':   # never published
                continue
            rule = 'location = /blog/%s/ {\n        return 301 %s;' % (slug, pub.redirect_path(slug))
            self.assertIn(rule, conf, slug)

    def test_no_inline_link_points_at_a_retired_article(self):
        for _phrase, target in pub.INLINE_LINKS:
            self.assertNotIn(target, pub.REDIRECTED)


class RedirectStub(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.saved = (pub.ROOT, pub.OPT, pub.LOG, pub.shadowing_redirect)
        pub.shadowing_redirect = lambda slug: None
        pub.ROOT, pub.OPT = root / 'web', root / 'opt'
        pub.LOG = pub.OPT / 'publish.log'
        pub.OPT.mkdir()
        self.page = pub.ROOT / 'blog' / 'nursery-jeddah' / 'index.html'
        self.page.parent.mkdir(parents=True)
        self.page.write_text('<html><title>old article</title></html>', encoding='utf-8')

    def tearDown(self):
        pub.ROOT, pub.OPT, pub.LOG, pub.shadowing_redirect = self.saved
        self.tmp.cleanup()

    def test_stub_forwards_to_the_target_and_passes_the_facts_audit(self):
        stub = pub.redirect_stub('best-quality-price-nursery-jeddah')
        target = 'https://montessori-ksa.com/blog/nursery-prices-jeddah/'
        self.assertIn('<link rel="canonical" href="%s"/>' % target, stub)
        self.assertIn('<meta http-equiv="refresh" content="0; url=%s"/>' % target, stub)
        self.assertNotIn('noindex', stub)
        self.assertNotIn('<script', stub)
        self.assertEqual(facts.check_html(stub), [])

    def test_the_page_becomes_a_stub_and_the_article_is_kept(self):
        pub.retire_redirected_page('nursery-jeddah')
        self.assertEqual(self.page.read_text(encoding='utf-8'), pub.redirect_stub('nursery-jeddah'))
        kept = pub.OPT / 'retired' / 'nursery-jeddah' / 'index.html'
        self.assertIn('old article', kept.read_text(encoding='utf-8'))
        # a second run changes nothing and does not replace the kept article by the stub
        before = self.page.stat().st_mtime_ns
        pub.retire_redirected_page('nursery-jeddah')
        self.assertEqual(self.page.stat().st_mtime_ns, before)
        self.assertIn('old article', kept.read_text(encoding='utf-8'))

    def test_the_page_is_never_deleted_even_while_nginx_redirects(self):
        # nginx's 301 rules are restored away every morning by the security
        # scan: a page removed while the 301 was live would be a 404 after it
        pub.shadowing_redirect = lambda slug: 'https://montessori-ksa.com/'
        pub.retire_redirected_page('nursery-jeddah')
        self.assertEqual(self.page.read_text(encoding='utf-8'), pub.redirect_stub('nursery-jeddah'))

    def test_a_page_removed_by_an_earlier_run_gets_its_stub_back(self):
        pub.retire_redirected_page('nursery-jeddah')
        self.page.unlink(); self.page.parent.rmdir()
        pub.retire_redirected_page('nursery-jeddah')
        self.assertEqual(self.page.read_text(encoding='utf-8'), pub.redirect_stub('nursery-jeddah'))

    def test_a_slug_that_never_had_a_page_is_left_alone(self):
        self.page.unlink()
        pub.retire_redirected_page('nursery-jeddah')
        self.assertFalse(self.page.exists())

    def test_a_copy_that_cannot_be_kept_does_not_stop_the_stub(self):
        (pub.OPT / 'retired').write_text('not a directory', encoding='utf-8')
        pub.retire_redirected_page('nursery-jeddah')
        self.assertEqual(self.page.read_text(encoding='utf-8'), pub.redirect_stub('nursery-jeddah'))


class BlogIndex(unittest.TestCase):
    CARD = ('<a class="bcard" href="/blog/%s/"><span class="bcard__cat">c</span>'
            '<h3 class="bcard__title">%s</h3><p class="bcard__desc">d</p></a>')
    BIG = ('<a class="bcard bcard--big" href="/blog/%s/">\n  <span class="bcard__cat">c</span>\n'
           '  <h3 class="bcard__title">%s</h3>\n</a>')

    def page(self):
        ld = {"@context": "https://schema.org", "@type": "Blog", "blogPost": [
            {"@type": "BlogPosting", "url": "https://montessori-ksa.com/blog/nursery-jeddah/"},
            {"@type": "BlogPosting", "url": "https://montessori-ksa.com/blog/best-nurseries-jeddah-2026/"},
            {"@type": "BlogPosting", "url": "https://montessori-ksa.com/blog/nursery-prices-jeddah/"}]}
        return ('<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False, separators=(',', ':'))
                + '</script><div class="bgrid bgrid--feat">' + self.BIG % ('best-montessori-nursery-jeddah', 'pillar')
                + self.BIG % ('nursery-jeddah', 'old featured') + '</div><div class="bgrid">'
                + self.CARD % ('nursery-jeddah', 'old') + self.CARD % ('top-rated-nursery-kindergarten-jeddah', 'top rated')
                + self.CARD % ('trusted-nursery-recommendation-jeddah', 'merged') + self.CARD % ('nursery-prices-jeddah', 'prices')
                + '</div>')

    def test_retired_cards_go_and_the_featured_slot_is_handed_over(self):
        out = pub.retire_index_cards(self.page())
        self.assertNotIn('/blog/nursery-jeddah/', out)
        self.assertNotIn('trusted-nursery-recommendation-jeddah', out)
        self.assertNotIn('best-nurseries-jeddah-2026', out)
        self.assertIn('<a class="bcard bcard--big" href="/blog/top-rated-nursery-kindergarten-jeddah/">', out)
        self.assertEqual(out.count('bcard--big" href'), 2)
        self.assertEqual(out.count('href="/blog/top-rated-nursery-kindergarten-jeddah/"'), 2)   # featured + its own card
        self.assertIn('href="/blog/nursery-prices-jeddah/"', out)
        blog = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', out, re.S).group(1))
        self.assertEqual([p['url'] for p in blog['blogPost']], ['https://montessori-ksa.com/blog/nursery-prices-jeddah/'])
        self.assertEqual(pub.retire_index_cards(out), out)

    def test_shipped_blog_index_is_already_clean(self):
        shipped = (REPO_PUBLIC / 'blog' / 'index.html').read_text(encoding='utf-8')
        self.assertEqual(pub.retire_index_cards(shipped), shipped)
        for slug in list(pub.REDIRECTED) + list(pub.CANONICAL_TO):
            self.assertNotIn('/blog/%s/' % slug, shipped, slug)


class Homepage(unittest.TestCase):
    def test_shipped_homepages_carry_every_fix(self):
        for rel, english in (('index.html', False), ('en/index.html', True)):
            shipped = (REPO_PUBLIC / rel).read_text(encoding='utf-8')
            self.assertEqual(pub.home_seo_fixes(shipped, english), shipped, rel)
            self.assertNotIn('/blog/nursery-jeddah/', shipped, rel)
            self.assertRegex(shipped, r'[^\s>] <span class="k-h1-sub">', rel)
            for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', shipped, re.S):
                json.loads(block)
            self.assertIn('"postalCode": "23447"', shipped, rel)

    def test_patches_apply_to_the_page_as_it_was(self):
        old = ('<h1 id="hero-title">حضانة أطفال مونتيسوري في جدة<span class="k-h1-sub">روضة</span></h1>'
               '"streetAddress": "شارع محمد عبدالكريم، حي الفيصلية",'
               '<a href="/blog/">المدوّنة</a><a href="/blog/nursery-jeddah/">حضانة في جدة</a>')
        new = pub.home_seo_fixes(old, False)
        self.assertIn('في جدة <span class="k-h1-sub">', new)
        self.assertIn('"streetAddress": "8603 شارع محمد عبدالكريم، حي الفيصلية",\n    "postalCode": "23447",', new)
        self.assertIn('<a href="/blog/jeddah-nurseries-districts-guide/">حضانات جدة بالأحياء</a>', new)
        self.assertNotIn('nursery-jeddah/', new)
        self.assertEqual(pub.home_seo_fixes(new, False), new)

    def test_english_homepage_links_the_nursery_guide_by_topic(self):
        old = ('<li><a href="/en/blog/nursery-in-jeddah/"><b>How to compare nurseries</b></a></li>'
               '<a href="/en/blog/">Guides</a><a href="/en/blog/daycare-in-jeddah/">Daycare in Jeddah</a>')
        new = pub.home_seo_fixes(old, True)
        self.assertIn('<b>How to choose a nursery in Jeddah</b>', new)
        self.assertIn('<a href="/en/blog/nursery-in-jeddah/">Choosing a nursery in Jeddah</a>'
                      '<a href="/en/blog/daycare-in-jeddah/">', new)
        self.assertEqual(pub.home_seo_fixes(new, True), new)

    def test_english_nursery_guide_states_only_our_admission_ages(self):
        shipped = (REPO_PUBLIC / 'en/blog/nursery-in-jeddah/index.html').read_text(encoding='utf-8')
        self.assertEqual(pub.en_age_fixes(shipped), shipped)
        for old, new in pub.EN_AGE_FIXES:
            self.assertNotIn(old, shipped)
            self.assertIn(new, shipped)
            self.assertEqual(pub.en_age_fixes(old), new)

    def test_footer_link_already_rewritten_to_the_homepage_is_fixed_too(self):
        new = pub.home_seo_fixes('<a href="/blog/">المدوّنة</a><a href="/">حضانة في جدة</a>', False)
        self.assertEqual(new, '<a href="/blog/">المدوّنة</a>'
                              '<a href="/blog/jeddah-nurseries-districts-guide/">حضانات جدة بالأحياء</a>')

    def test_fallback_summary_matches_the_shipped_page_and_the_facts(self):
        for rel, english in (('index.html', False), ('en/index.html', True)):
            shipped = (REPO_PUBLIC / rel).read_text(encoding='utf-8')
            self.assertIn(pub.HOME_SUMMARY[english].strip(), shipped, rel)
            self.assertNotIn('١٠ سنوات', pub.HOME_SUMMARY[english])
            self.assertNotIn('10 years', pub.HOME_SUMMARY[english])
        self.assertEqual(facts.check_html((REPO_PUBLIC / 'index.html').read_text(encoding='utf-8')), [])


class HomeAnchors(unittest.TestCase):
    def test_brand_mention_followed_by_the_district_links_home_with_it(self):
        a = {'slug': 'x', 'bodyHtml': '<p>في روضة كوكب الطفل الحر في حي الفيصلية بجدة نرتّب الفصل.</p>'}
        self.assertIn('<a href="/">روضة كوكب الطفل الحر في حي الفيصلية بجدة</a>', pub.add_inline_links(a, {}))

    def test_bare_brand_mention_still_links_home(self):
        a = {'slug': 'x', 'bodyHtml': '<p>زوروا روضة كوكب الطفل الحر هذا الأسبوع.</p>'}
        self.assertIn('<a href="/">روضة كوكب الطفل الحر</a>', pub.add_inline_links(a, {}))


if __name__ == '__main__':
    unittest.main()
