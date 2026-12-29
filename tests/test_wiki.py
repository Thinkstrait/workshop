"""The wiki: texts, links, versions, rights, search. Run: ./test.sh"""

import re
from html import unescape
from pathlib import Path
from unittest import TestCase
from urllib.parse import quote

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from tasks.models import Task
from wiki.finding import excerpt
from wiki.merging import compare, merge
from wiki.models import Link, OldName, Page, PageFile, Version
from wiki.text import links_in, rename_links

from .test_rules import RuleTest

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


class WikiTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.mara, self.max = self.sign_up("mara"), self.sign_up("max")
        self.join(self.hall, "mara", "manager")
        self.join(self.hall, "max", "worker")

    def at(self, wiki):
        return f"/p/{wiki}" if wiki else ""

    def make(self, title, text="", client=None, wiki="HALL", **fields):
        answer = self.try_make(title, text, client, wiki, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Page.objects.latest("pk")

    def try_make(self, title, text="", client=None, wiki="HALL", **fields):
        entries = {"title": title, "text": text} | fields
        return (client or self.wim).post(f"{self.at(wiki)}/new-page", entries)

    def try_edit(self, page, client=None, seen=None, **fields):
        """Saves the form as it was for the version seen, or for the present one."""
        now = page.versions.get(number=seen) if seen else Page.objects.get(pk=page.pk)
        entries = {
            "title": now.title,
            "text": now.text,
            "under": now.parent.title if now.parent else "",
            "version": seen or now.version,
        }
        address = f"{self.at(page.project and page.project.key)}/wiki-pages/{page.pk}/edit"
        return (client or self.wim).post(address, entries | fields)

    def edit(self, page, client=None, seen=None, **fields):
        answer = self.try_edit(page, client, seen, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        page.refresh_from_db()
        return page

    def act(self, page, action, client=None, **fields):
        address = f"{self.at(page.project and page.project.key)}/wiki-pages/{page.pk}/{action}"
        return (client or self.mara).post(address, fields)

    def get(self, address, client=None, status=200):
        answer = (client or self.wim).get(address)
        self.assertEqual(answer.status_code, status, address)
        return answer.content.decode() if status != 302 else answer.url

    def show(self, title, client=None, wiki="HALL"):
        """The formatted text"""
        html = self.get(f"{self.at(wiki)}/wiki/{quote(title, safe='')}", client)
        return html.partition('data-testid="page-text">')[2].partition("</article>")[0]

    def whole(self, title, client=None, wiki="HALL"):
        return self.get(f"{self.at(wiki)}/wiki/{quote(title, safe='')}", client)

    def found(self, html, testid):
        """The texts of the elements with that data-testid, without tags"""
        texts = re.findall(rf'<(\w+)[^>]*data-testid="{testid}"[^>]*>(.*?)</\1>', html, re.DOTALL)
        return [" ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split()) for _, text in texts]


class FormattingTest(WikiTest):
    def test_markdown(self):
        self.make(
            "Plaster",
            "**Lime** and *sand*\nnext line\n\n- one\n- two\n\n| a | b |\n|:-:|--:|\n| 1 | 2 |\n\n"
            "[site](https://example.org) `code` ~~old~~ https://example.org/x",
        )
        html = self.show("Plaster")
        for part in (
            "<strong>Lime</strong>",
            "<em>sand</em><br",
            "<li>one</li>",
            '<th class="center">a</th>',
            '<td class="right">2</td>',
            '<a href="https://example.org" rel="noopener noreferrer">site</a>',
            "<code>code</code>",
            "<s>old</s>",
            ">https://example.org/x</a>",
        ):
            self.assertIn(part, html)
        self.assertNotIn("style=", html)

    def test_no_scripts(self):
        evil = [
            "<script>alert(1)</script>",
            '<img src=x onerror="alert(1)">',
            "[a](javascript:alert(1))",
            "[a](JaVaScRiPt:alert(1))",
            "[a](java\tscript:alert(1))",
            "[a](&#106;avascript:alert(1))",
            "<javascript:alert(1)>",
            "![a](javascript:alert(1))",
            "[a](data:text/html,<script>alert(1)</script>)",
            '[a](http://x "q\\" onclick=\\"alert(1)")',
            '![" onerror="alert(1)](https://x/y.png)',
            '[[" onclick="alert(1)]]',
            "[[<script>x</script>]]",
            "[[x|<script>alert(1)</script>]]",
            "{{<script>x</script>}}",
            '```"><script>\nx\n```',
            "[a]: javascript:alert(1)\n\n[a]",
            "[x](vbscript:x) [y](file:///etc)",
        ]
        self.make("Evil", "\n\n".join(evil))
        task = self.new_task(description="\n\n".join(evil), title="<script>bad()</script>")
        self.make("Task", f"# About #{task.pk}\n\n## b\n\n## c")
        pages = [self.show("Evil"), self.whole("Task"), self.get(f"/t/{task.pk}", self.rita)]
        for html in pages:
            html = html.partition("<main")[2] or html
            self.assertNotIn("<script", html)
            self.assertNotRegex(html, r"""(?i)(href|src)="\s*(javascript|vbscript|data|file):""")
            for tag in re.findall(r"<[a-z][^>]*>", html):
                self.assertNotRegex(re.sub(r'"[^"]*"', "", tag), r"\son\w+\s*=")

    def test_very_long(self):
        task = self.new_task(description="[[" * 150_000)
        self.assertIn("[[[[", self.found(self.get(f"/t/{task.pk}"), "description-shown")[0])
        self.assertEqual(self.try_make("Long", "x" * 200_001).status_code, 422)

    def test_contents(self):
        self.make("Short", "# One\n\n## Two")
        self.assertEqual(self.found(self.whole("Short"), "contents-link"), [])
        self.make(
            "Long", "# Mixing\n\n## With **lime**\n\n```\n# no heading\n```\n\n## Mixing\n\n# list"
        )
        html = self.whole("Long")
        self.assertEqual(
            self.found(html, "contents-link"), ["Mixing", "With lime", "Mixing", "list"]
        )
        links = re.findall(r'contents-link" href="#([^"]+)"', html)
        self.assertEqual(len(set(links)), 4)
        for name in links:
            self.assertEqual(html.count(f'id="{name}"'), 1)

    def test_task_numbers(self):
        secret = self.sign_up("sue")
        self.join(self.roof, "sue", "worker")
        hidden = self.new_task("ROOF", title="Secret tiles")
        done = self.new_task(title="Order sand", status="done", percent=100)
        self.save(self.wim, done, status="done", percent=100)
        text = f"See #{hidden.pk}, (#{done.pk}) and #999, a#{done.pk}, `#{done.pk}`, \\#{done.pk}"
        self.make("Tasks", text)
        html = self.show("Tasks")
        self.assertIn(f'href="/t/{hidden.pk}" title="new">#{hidden.pk} Secret tiles</a>', html)
        self.assertIn(f'class="closed-task"><s>#{done.pk} Order sand</s></a>', html)
        self.assertEqual(html.count("<a "), 2)
        html = self.show("Tasks", self.max)  # isn't a member of ROOF
        self.assertIn(f"See #{hidden.pk},", html)
        self.assertNotIn("Secret", html)
        self.assertNotIn(f'"/t/{hidden.pk}"', html)
        # The same in a task, a comment and in a table of contents
        self.edit(Page.objects.get(title="Tasks"), text=f"# #{hidden.pk}\n\n# b\n\n# c")
        self.assertIn(
            f"#{hidden.pk} Secret tiles", self.found(self.whole("Tasks"), "contents-link")
        )
        self.assertNotIn("Secret", self.whole("Tasks", self.max))
        task = self.new_task(description=f"After #{hidden.pk}")
        self.wim.post(f"/t/{task.pk}/comments", {"comment": f"**Not** before #{hidden.pk}"})
        html = self.get(f"/t/{task.pk}")
        self.assertEqual(
            self.found(html, "description-shown"), [f"After #{hidden.pk} Secret tiles"]
        )
        self.assertIn("<strong>Not</strong>", html)
        self.assertEqual(html.count(f'href="/t/{hidden.pk}"'), 2)
        self.assertNotIn("Secret", self.get(f"/t/{task.pk}", self.max))
        self.assertIn("Secret", self.get(f"/t/{task.pk}", secret))


class LinkTest(WikiTest):
    def test_links(self):
        self.make("Lime plaster", "x")
        self.make("Links", "[[Lime plaster]] [[lime  plaster|how we mix it]] [[Kiln?]] `[[Code]]`")
        html = self.show("Links")
        self.assertIn(
            'data-testid="wiki-link" href="/p/HALL/wiki/Lime%20plaster">Lime plaster</a>', html
        )
        self.assertIn('href="/p/HALL/wiki/Lime%20plaster">how we mix it</a>', html)
        self.assertEqual(self.found(html, "missing-link"), ["Kiln?"])
        self.assertIn("<code>[[Code]]</code>", html)
        address = re.search(r'missing-link" href="([^"]+)"', html)[1]
        self.assertIn('value="Kiln?"', self.get(unescape(address)))
        self.assertEqual(self.found(self.show("Links", self.rita), "missing-link"), ["Kiln?"])
        self.assertNotIn("new-page", self.show("Links", self.rita))
        # Each wiki on its own
        self.make("Links", "[[Lime plaster]]", wiki="")
        self.assertEqual(self.found(self.show("Links", wiki=""), "missing-link"), ["Lime plaster"])

    def test_link_in_a_table(self):
        self.make("Lime", "")
        self.make("Table", "| a | b |\n|---|---|\n| [[Lime|mix]] | [[Lime\\|again]] |")
        html = self.show("Table")
        self.assertRegex(html, r"<td><a [^>]+>mix</a></td>\s*<td><a [^>]+>again</a></td>")

    def test_titles(self):
        for title in (
            "Doors / windows",
            "100% lime?",
            "What #2",
            "Öfen & <Kilns>",
            "a+b;c=d",
            "x\\y",
        ):
            self.make(title, f"about {title}")
            self.assertIn("about", self.show(title))
            address = Page.objects.latest("pk")
            self.assertIn("about", self.get(self.try_edit(address, text="about").url))
            self.assertIn(
                "wiki-link", self.show(self.make(f"To {address.pk}", f"[[{title}]]").title)
            )
        for title in ("", "a[b", "a|b", "..", "a/../b", "{x}", "x" * 201):
            self.assertEqual(self.try_make(title).status_code, 422, title)
        self.assertIn("already", self.error(self.try_make("WHAT  #2")))

    def test_what_links_here(self):
        lime = self.make("Lime", "[[Lime]]")
        self.make("A", "[[lime]] and {{Lime}}")
        self.make("B", "`[[Lime]]`")
        self.make("Lime", "", wiki="")
        self.make("C", "[[Lime]]", wiki="")
        task = self.new_task(title="Mix it", description="[[Lime|this]]")
        other = self.new_task(title="Later")
        self.wim.post(f"/t/{other.pk}/comments", {"comment": "[[Lime]] and [[Lime]]"})
        self.wim.post(f"/t/{other.pk}/comments", {"comment": "again [[Lime]] {{Nothing}}"})
        rows = self.found(self.whole("Lime"), "link-here-row")
        self.assertEqual(rows, ["A", f"#{task.pk} Mix it", f"#{other.pk} Later"])
        self.assertEqual(self.found(self.whole("Lime", wiki=""), "link-here-row"), ["C"])
        # They follow what is changed
        self.save(self.wim, task, description="nothing")
        comment = other.comments.first()
        self.wim.post(f"/t/{other.pk}/comments/{comment.pk}", {"comment_text": "none"})
        self.assertEqual(
            self.found(self.whole("Lime"), "link-here-row"), ["A", f"#{other.pk} Later"]
        )
        self.assertEqual(lime.links.count(), 1)

    def test_lists(self):
        self.make("Start", "[[Used]] [[Old]] [[start]]")
        used = self.make("Used")
        self.make("Alone", "[[Alone]]")
        task = self.new_task(description="[[Gone]] [[used]]")
        html = self.get("/p/HALL/wiki-lists")
        self.assertEqual(self.found(html, "unlinked-row"), ["Alone", "Start"])
        self.assertRegex(html, r'(?s)missing-row">.*Gone.*Make it.*missing-row">.*Old')
        self.assertIn(f"#{task.pk}", html)
        self.assertEqual(html.count("missing-row"), 2)
        self.act(used, "delete")
        self.assertEqual(self.get("/p/HALL/wiki-lists").count("missing-row"), 3)
        self.assertEqual(self.found(self.get("/wiki-lists"), "unlinked-row"), [])

    def test_renaming(self):
        old = self.make("Lime plaster", "I am [[Lime plaster]]")
        self.make(
            "A",
            "[[lime plaster]], [[Lime plaster|mix]], `[[Lime plaster]]`, [[Other]], {{Lime plaster}}",
        )
        self.make("F", "[[Lime plaster]]", wiki="")
        guarded = self.make("G", "[[Lime plaster]]")
        self.act(guarded, "protected", protected="1")
        task = self.new_task(description="First [[Lime plaster]]")
        self.wim.post(
            f"/t/{task.pk}/comments", {"comment": "- [[Lime plaster]]\n- {{Lime plaster}}"}
        )
        self.edit(old, title="Quicklime")
        self.assertEqual(old.text, "I am [[Quicklime]]")
        self.assertEqual(
            Page.objects.get(title="A").text,
            "[[Quicklime]], [[Quicklime|mix]], `[[Lime plaster]]`, [[Other]], {{Quicklime}}",
        )
        self.assertEqual(Page.objects.get(title="F").text, "[[Lime plaster]]")
        self.assertEqual(Page.objects.get(title="G").text, "[[Quicklime]]")
        task = Task.objects.get(pk=task.pk)
        self.assertEqual(task.description, "First [[Quicklime]]")
        self.assertEqual(task.changes.first().field, "description")
        self.assertEqual(task.comments.get().text, "- [[Quicklime]]\n- {{Lime plaster}}")
        # What was corrected is a version, so nothing changes behind anybody's back
        page = Page.objects.get(title="A")
        self.assertEqual((page.version, page.versions.first().text), (2, page.text))
        # The old name leads on ...
        self.assertEqual(
            self.get("/p/HALL/wiki/Lime%20plaster", status=302), "/p/HALL/wiki/Quicklime"
        )
        self.make("B", "[[Lime plaster]]")
        self.assertEqual(self.found(self.show("B"), "missing-link"), [])
        self.assertIn("B", self.found(self.whole("Quicklime"), "link-here-row"))
        self.edit(old, title="Burnt lime")  # also the links by the older name
        self.assertEqual(Page.objects.get(title="B").text, "[[Burnt lime]]")
        self.assertEqual(
            self.get("/p/HALL/wiki/Lime%20plaster", status=302), "/p/HALL/wiki/Burnt%20lime"
        )
        # ... until somebody makes a page with it.
        self.make("Lime plaster", "new one")
        self.assertIn("new one", self.show("Lime plaster"))
        self.assertEqual(
            self.get("/p/HALL/wiki/Quicklime", status=302), "/p/HALL/wiki/Burnt%20lime"
        )
        self.edit(old, title="Quicklime")
        self.assertEqual(self.found(self.show("A"), "missing-link"), ["Other"])
        self.assertEqual(set(OldName.objects.values_list("key", flat=True)), {"burnt lime"})

    def test_renaming_only_capitals(self):
        page = self.make("lime", "")
        self.make("A", "[[lime]]")
        self.edit(page, title="Lime")
        self.assertEqual(Page.objects.get(title="A").text, "[[Lime]]")
        self.assertFalse(OldName.objects.exists())
        self.assertEqual(self.get("/p/HALL/wiki/lime", status=302), "/p/HALL/wiki/Lime")


class ReadingTest(TestCase):
    def test_links_in(self):
        text = (
            "[[A]] `[[no]]` \\[[no]] [[B|b]] {{C}}\n\n    [[no]]\n\n```\n{{no}}\n```\n"
            "> - [[D]]\n\n[x [[no]]](http://x) **[[E]]** [[ ]] [[a[b]] {{ F }}"
        )
        self.assertEqual(sorted(links_in(text).values()), ["A", "B", "C", "D", "E", "F"])
        self.assertEqual(sorted(links_in(text, put_in=False).values()), ["A", "B", "D", "E"])

    def test_rename_links(self):
        text = "[[A]] `[[A]]` [[ a |x]]\r\n\t[[A]]\n\n{{A}} \ufdd0 [[B]] ![[[A]]](x)"
        self.assertEqual(
            rename_links(text, {"a": "Z"}),
            "[[Z]] `[[A]]` [[Z|x]]\r\n\t[[Z]]\n\n{{Z}} \ufdd0 [[B]] ![[[A]]](x)",
        )

    def test_merge(self):
        base = "One\n\nTwo\n\nThree"
        for mine, theirs, result in (
            ("One!\n\nTwo\n\nThree", "One\n\nTwo\n\nThree!", "One!\n\nTwo\n\nThree!"),
            ("One!\n\nTwo\n\nThree", "One\n\nTwo!\n\nThree", "One!\n\nTwo!\n\nThree"),
            ("One!\n\nTwo\n\nThree", "One?\n\nTwo\n\nThree", None),
            ("One!\n\nTwo\n\nThree", "One!\n\nTwo\n\nThree", "One!\n\nTwo\n\nThree"),
            ("One\n\nTwo\n\nThree!", f"{base}\n\nFour", "One\n\nTwo\n\nThree!\n\nFour"),
            (f"{base}\n\nMine", f"{base}\n\nTheirs", None),
            ("Two\n\nThree", f"New\n\n{base}", "New\n\nTwo\n\nThree"),
            ("Two\n\nThree", "One!\n\nTwo\n\nThree", None),
        ):
            self.assertEqual(merge(base, mine, theirs), result)
        self.assertEqual(merge("- a\n- b", "- a!\n- b", "- a\n- b!"), "- a!\n- b!")
        self.assertEqual(merge("a\nb", "a!\nb", "a\nb!"), None)  # one paragraph

    def test_compare(self):
        old, new = "\n".join("abcdefghij"), "\n".join("abcdefXhij")
        self.assertEqual(compare(old, new)[:2], [("left out", 3), ("same", "d")])
        self.assertEqual(
            [row for row in compare(old, new) if row[0] in ("removed", "added")],
            [("removed", "g"), ("added", "X")],
        )
        self.assertEqual(compare("x\n" * 50 + "a", "x\n" * 50 + "b")[0], ("left out", 47))

    def test_excerpt(self):
        text = "word " * 100 + "the **Dächer** & [[Lime|walls]] " + "word " * 100
        found = excerpt(text, ["DÄCHER", "walls"])
        self.assertIn("the <mark>Dächer</mark> &amp; <mark>walls</mark>", found)
        self.assertTrue(found.startswith("… word") and found.endswith("word …"))
        self.assertIn("<mark>secret</mark>", excerpt("[x](http://secret)", ["secret"]))
        self.assertIn("&lt;b&gt;", excerpt("<b> straße", ["STRASSE"]))
        self.assertIn("<mark>straße</mark>", excerpt("<b> straße", ["STRASSE"]))


class PuttingInTest(WikiTest):
    def test_put_in(self):
        self.make("Safety rules", "# Helmets\n\n- always\n\n![](sign.png)")
        self.make(
            "Site", "Before {{Safety rules}} after\n\n## a\n\n## b\n\n{{Not there}}\n\n`{{x}}`"
        )
        html = self.show("Site")
        self.assertRegex(
            html,
            r"(?s)<p>Before\s*</p>\s*<div class=\"put-in\".*<li>always</li>.*</div>\s*<p>\s*after</p>",
        )
        self.assertIn("{{x}}", html)
        self.assertEqual(self.found(html, "missing-link"), ["Not there"])
        self.assertEqual(self.found(self.whole("Site"), "contents-link"), ["Helmets", "a", "b"])
        self.assertEqual(self.found(self.whole("Safety rules"), "link-here-row"), ["Site"])

    def test_pictures_come_along(self):
        rules = self.make("Rules", "![](sign.png)")
        self.act(rules, "files", self.wim, file=SimpleUploadedFile("sign.png", PNG))
        self.make("Site", "{{rules}}")
        file = PageFile.objects.get()
        self.assertIn(f'src="/p/HALL/wiki-pages/{rules.pk}/files/{file.pk}"', self.show("Site"))

    def test_circles(self):
        self.make("Self", "a {{Self}} b")
        html = self.show("Self")
        self.assertIn("contains itself: Self → Self", html)
        self.assertIn("b</p>", html)
        self.make("One", "first {{Two}}")
        self.make("Two", "second {{Three}}")
        self.make("Three", "third {{One}}")
        self.assertIn("contains itself: One → Two → Three → One", self.show("One"))
        self.make("Outside", "{{One}}")
        self.assertIn("One → Two → Three → One", self.show("Outside"))
        self.get(f"/p/HALL/wiki-pages/{Page.objects.get(title='One').pk}/book")

    def test_not_endless(self):
        for number in range(8):
            self.make(f"P{number}", f"{{{{P{number + 1}}}}}\n\n" * 10)
        self.make("P8", "x")
        self.assertIn("too many pages", self.show("P0"))
        for number in range(60):
            self.make(f"Deep{number}", f"{{{{Deep{number + 1}}}}}")
        self.assertIn("too many pages", self.show("Deep0"))

    def test_book(self):
        top = self.make("Handbook", "# Start\n\nhello")
        self.make("Walls", "about walls", under="Handbook")
        self.make("Lime", "about lime", under="Walls")
        self.make("Doors", "about doors", under="Handbook")
        self.make("Other", "about others")
        html = self.get(f"/p/HALL/wiki-pages/{top.pk}/book")
        texts = ["hello", "about doors", "about walls", "about lime"]
        self.assertEqual(sorted(texts, key=html.index), texts)
        self.assertNotIn("about others", html)
        self.assertIn('<h2 id="h-start">Start</h2>', html)


class VersionTest(WikiTest):
    def test_versions(self):
        page = self.make("Lime", "one\ntwo\nthree", note="first try")
        self.edit(page, self.max, text="one\n2\nthree\nfour", note="better")
        self.edit(page, text="one\n2\nthree\nfour")  # each saving makes one
        address = f"/p/HALL/wiki-pages/{page.pk}"
        rows = re.findall(r'(?s)version-row">(.*?)</tr>', self.get(f"{address}/versions"))
        self.assertEqual(len(rows), 3)
        self.assertIn("max", rows[1])
        self.assertIn("better", rows[1])
        self.assertIn("first try", rows[2])
        for pair in ("first=1&second=2", "first=2&second=1"):
            html = self.get(f"{address}/compare?{pair}")
            self.assertEqual(self.found(html, "removed-line"), ["two"])
            self.assertEqual(self.found(html, "added-line"), ["2", "four"])
        self.get(f"{address}/compare?first=1&second=1", status=422)
        self.get(f"{address}/compare?first=1&second=9", status=404)
        self.assertIn("two<br", self.get(f"{address}/versions/1", self.rita))
        self.assertEqual(self.act(page, "versions/1/bring-back", self.rita).status_code, 403)
        self.act(page, "versions/1/bring-back", self.wim)
        page.refresh_from_db()
        self.assertEqual((page.text, page.version), ("one\ntwo\nthree", 4))
        self.assertEqual(page.versions.count(), 4)

    def test_different_paragraphs(self):
        page = self.make("Lime", "one\n\ntwo\n\nthree")
        self.edit(page, self.max, text="one\n\ntwo\n\nTHREE")
        self.edit(page, seen=1, text="ONE\n\ntwo\n\nthree", title="Quicklime")
        self.assertEqual((page.text, page.title), ("ONE\n\ntwo\n\nTHREE", "Quicklime"))
        self.assertEqual(page.version, 3)
        self.assertIn("max had changed other parts", self.whole("Quicklime"))
        self.make("Top")  # somebody moves it, somebody else writes
        self.edit(page, self.max, under="Top")
        self.edit(page, seen=3, text="x")
        self.assertEqual((page.parent.title, page.text), ("Top", "x"))

    def test_same_paragraph(self):
        page = self.make("Lime", "one\n\ntwo")
        self.edit(page, self.max, text="one\n\ntheirs <b>")
        answer = self.try_edit(page, seen=1, text="one\n\nmine", note="my note")
        self.assertEqual(answer.status_code, 409)
        html = answer.content.decode()
        self.assertIn("somebody else has changed", self.error(answer))
        self.assertRegex(
            html, r'(?s)<textarea[^>]*data-testid="text"[^>]*>\s*one\n\nmine</textarea>'
        )
        self.assertRegex(html, r'(?s)data-testid="their-text"[^>]*>one\n\ntheirs &lt;b&gt;</div>')
        self.assertIn("my note", html)
        self.assertEqual(self.found(html, "added-line"), ["theirs <b>"])
        self.assertIn('name="version" value="2"', html)
        page.refresh_from_db()
        self.assertEqual(page.text, "one\n\ntheirs <b>")
        self.edit(page, text="one\n\nmine", version=2)
        self.assertEqual(page.text, "one\n\nmine")

    def test_text_is_never_lost(self):
        page = self.make("Lime", "one")
        self.act(page, "protected", protected="1")
        answer = self.try_edit(page, text="long work")
        self.assertEqual(answer.status_code, 403)
        self.assertIn("long work", answer.content.decode())
        self.act(page, "protected", protected="0")
        answer = self.try_edit(page, text="long work", title="a|b")
        self.assertEqual(answer.status_code, 422)
        self.assertIn("long work", answer.content.decode())
        entries = {"title": "Lime", "text": "long work", "version": 1}
        self.act(page, "delete")
        answer = self.wim.post(f"/p/HALL/wiki-pages/{page.pk}/edit", entries)
        self.assertEqual(answer.status_code, 409)
        self.assertIn("long work", answer.content.decode())
        self.assertIn('action="/p/HALL/new-page"', answer.content.decode())

    def test_renamed_while_writing(self):
        """The links that were corrected in the same paragraph aren't in the way."""
        lime = self.make("Lime", "")
        page = self.make("A", "Take [[Lime]]")
        self.edit(lime, self.max, title="Quicklime")
        self.edit(page, seen=1, text="Take much [[Lime]]")
        self.assertEqual(page.text, "Take much [[Quicklime]]")


class TreeAndRightsTest(WikiTest):
    def test_tree(self):
        self.make("Walls")
        lime = self.make("Lime", under="Walls")
        self.make("Mixing", under="Lime")
        self.make("Doors")
        html = self.get("/p/HALL/wiki")
        self.assertEqual(self.found(html, "page-link"), ["Doors", "Walls", "Lime", "Mixing"])
        nav = html.partition("card tree")[2].partition("</nav>")[0]
        self.assertEqual(re.findall(r"</?[ul][li]", nav).count("<ul"), 3)
        self.assertEqual(nav.count("<li"), nav.count("</li"))
        self.assertEqual(nav.count("<ul"), nav.count("</ul"))
        answer = self.try_edit(lime, under="Mixing")
        self.assertIn("lie under itself", self.error(answer))
        self.assertIn("lie under itself", self.error(self.try_edit(lime, under="lime")))
        answer = self.act(lime, "delete")
        self.assertIn("“Mixing”", self.error(answer))
        self.edit(lime, under="")
        self.assertIsNone(lime.parent)

    def test_rights_in_a_project(self):
        page = self.make("Lime", "text")
        for client in (self.rita, self.guest):  # HALL is public
            html = self.whole("Lime", client)
            for name in ("edit", "add-file", "delete-page"):
                self.assertNotIn(f'data-testid="{name}"', html)
            self.assertEqual(self.try_edit(page, client).status_code, 403)
            self.assertEqual(self.try_make("X", client=client).status_code, 403)
            self.get("/p/HALL/new-page", client, 403)
        for action in ("delete", "protected"):
            self.assertEqual(self.act(page, action, self.wim).status_code, 403)
        self.assertEqual(self.act(page, "protected", protected="1").status_code, 204)
        self.assertEqual(self.try_edit(page).status_code, 403)
        self.get(f"/p/HALL/wiki-pages/{page.pk}/edit", status=403)
        file = SimpleUploadedFile("a.txt", b"a")
        self.assertEqual(self.act(page, "files", self.wim, file=file).status_code, 403)
        self.assertEqual(self.act(page, "versions/1/bring-back", self.wim).status_code, 403)
        self.edit(page, self.mara, text="by a manager")
        self.assertEqual(self.act(page, "delete").status_code, 302)
        self.get("/p/HALL/wiki/Lime", status=404)
        # A hidden project, and the page of another wiki
        page = self.make("Tiles", wiki="ROOF")
        for address in ("wiki", "wiki/Tiles", "wiki-lists", f"wiki-pages/{page.pk}/book"):
            self.get(f"/p/ROOF/{address}", self.mara, 404)
        for address in (f"/p/HALL/wiki-pages/{page.pk}", f"/wiki-pages/{page.pk}"):
            self.get(f"{address}/book", status=404)
            self.get(f"{address}/versions/1", status=404)

    def test_rights_in_the_firm(self):
        page = self.make("Monument office", "Call Eva", client=self.guest, wiki="")
        self.edit(page, self.rita, text="Call Tom")
        self.assertIn("Call Tom", self.show("Monument office", wiki=""))
        for action in ("delete", "protected"):
            self.assertEqual(self.act(page, action, self.mara).status_code, 403)
        self.assertEqual(self.act(page, "protected", self.admin, protected="1").status_code, 204)
        self.assertEqual(self.try_edit(page, self.mara).status_code, 403)
        self.edit(page, self.admin, text="Call Ida")
        self.assertEqual(self.act(page, "delete", self.admin).url, "/wiki")
        self.client.logout()
        self.assertEqual(self.client.get("/wiki").status_code, 302)

    def test_files(self):
        page = self.make(
            "Kiln",
            "![](kiln.png) ![Plan](my kiln (1).png) ![](notes.txt) [n](notes.txt) ![](no.png)",
        )
        for name, content in (
            ("kiln.png", PNG),
            ("my kiln (1).png", PNG),
            ("notes.txt", b"<script>"),
        ):
            answer = self.act(page, "files", self.wim, file=SimpleUploadedFile(name, content))
            self.assertEqual(answer.status_code, 302, self.error(answer))
        html = self.show("Kiln")
        kiln, mine, notes = PageFile.objects.all()
        base = f"/p/HALL/wiki-pages/{page.pk}/files"
        self.assertIn(f'<img src="{base}/{kiln.pk}" alt="kiln.png"', html)
        self.assertIn(f'<img src="{base}/{mine.pk}" alt="Plan"', html)
        self.assertIn(f'<a href="{base}/{notes.pk}">notes.txt</a>', html)
        self.assertIn(f'<a href="{base}/{notes.pk}">n</a>', html)
        self.assertIn("missing-file", html)
        answer = self.rita.get(f"{base}/{kiln.pk}")
        self.assertEqual(answer["Content-Type"], "image/png")
        self.assertIn("sandbox", answer["Content-Security-Policy"])
        self.assertEqual(b"".join(answer.streaming_content), PNG)
        self.assertIn("attachment", self.rita.get(f"{base}/{notes.pk}")["Content-Disposition"])
        again = self.act(page, "files", self.wim, file=SimpleUploadedFile("KILN.png", PNG))
        self.assertIn("already a file", self.error(again))
        self.assertIn("Choose a file", self.error(self.act(page, "files", self.wim)))
        path = Path(settings.MEDIA_ROOT) / kiln.file.name
        with self.captureOnCommitCallbacks(execute=True):
            self.act(page, f"files/{kiln.pk}/remove", self.wim)
        self.assertFalse(path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.act(page, "delete")
        self.assertFalse((Path(settings.MEDIA_ROOT) / mine.file.name).exists())
        self.assertFalse(Version.objects.exists() or Link.objects.exists())

    def test_search(self):
        self.make("Plaster", "Mix the **lime** with " + "sand " * 60 + "and water")
        self.make("Lime", "water", wiki="")
        self.make("Tiles", "lime and water", wiki="ROOF")
        html = self.get("/search?search=LIME water")
        rows = re.findall(r'(?s)page-row">(.*?)</div>', html)
        self.assertEqual(
            [self.found(row, "open") for row in rows], [["Lime"], ["Plaster"], ["Tiles"]]
        )
        self.assertIn("Mix the <mark>lime</mark> with", rows[1])
        self.assertIn("<mark>water</mark>", rows[1])
        self.assertNotIn("Nothing found", html)
        self.assertNotIn("Tiles", self.get("/search?search=lime", self.mara))
        self.assertIn("Nothing found", self.get("/search?search=nowhere"))
