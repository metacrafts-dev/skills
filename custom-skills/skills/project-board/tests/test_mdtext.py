"""Tests for engine.mdtext."""
from tests.base import BoardTest
from engine import mdtext

class MdtextTest(BoardTest):
    def test_front_matter_title_and_fallback(self):
        fields, body = mdtext.split_front_matter("---\ntitle: 'A title'\nstatus: Accepted\n---\n# Heading\n")
        self.assertEqual(fields["title"], "A title")
        self.assertEqual(fields["status"], "Accepted")
        self.assertIn("# Heading", body)
        self.assertEqual(mdtext.title("---\ntitle: **Hello** world\n---\nbody"), "Hello world")
        self.assertEqual(mdtext.title("# My *Heading*\n\ntext"), "My Heading")
        self.assertEqual(mdtext.title("plain line\nnext"), "plain line")
        self.assertEqual(mdtext.title("", fallback="fallback"), "fallback")
        self.assertEqual(mdtext.title("# عنوان عربي\n", fallback="x"), "عنوان عربي")

    def test_strip_marks(self):
        text = "**bold** and [a link](http://example.com) and `code` and ![img](x.png) and __u__"
        self.assertEqual(mdtext.strip_marks(text), "bold and a link and code and img and u")
        self.assertEqual(mdtext.strip_marks("- **item**\n> quote"), "item\nquote")
        self.assertEqual(mdtext.strip_marks("snake_case stays"), "snake_case stays")
        self.assertEqual(mdtext.strip_marks("&amp; <b>tag</b>"), "& tag")

    def test_first_useful_sentence(self):
        text = """---
title: X
---
# Heading
[Docs](/docs) / [Guide](/guide)

> Draft for the owner.

Short.

Draft for the owner.

Not approved. This paragraph has a real sentence that explains why the tool exists.

Another long enough sentence that must not be used.
"""
        self.assertEqual(mdtext.first_useful_sentence(text), "This paragraph has a real sentence that explains why the tool exists.")
        arabic = "# عنوان\n\nهذه جملة عربية طويلة ومعبرة عن المشروع بشكل واضح.\n"
        self.assertEqual(mdtext.first_useful_sentence(arabic), "هذه جملة عربية طويلة ومعبرة عن المشروع بشكل واضح.")
        self.assertIsNone(mdtext.first_useful_sentence("# Only\n\n> Draft for the owner.\n\nToo short.\n"))
        self.assertIsNone(mdtext.first_useful_sentence("---\ntitle: x\n---\n\n```sh\nthis is a long sentence inside code and must be skipped\n```\n"))

    def test_cut_at_word_and_limit(self):
        source = "alpha beta gamma delta epsilon zeta eta theta iota kappa " * 12
        cut = mdtext.cut(source, 140)
        self.assertLessEqual(len(cut), 140)
        self.assertTrue(cut.endswith("\u2026"))
        words = cut[:-1].split()
        self.assertTrue(all(word in source.split() for word in words))
        self.assertEqual(mdtext.cut("short", 140), "short")

    def test_tables_with_escaped_pipes(self):
        text = """| ID | Decision | Note |
|---|---|---|
| A1 | Use a \\| b | ok |
| A2 | quote "yes" | done |

```
| not | a table |
| --- | --- |
```
"""
        tables = mdtext.tables(text)
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["header"], ["ID", "Decision", "Note"])
        self.assertEqual(tables[0]["rows"][0], ["A1", "Use a | b", "ok"])
        self.assertEqual(tables[0]["rows"][1][1], 'quote "yes"')

    def test_checkboxes_and_fences(self):
        text = "- [ ] first\n* [x] second\n1. [X] third\n\n```\n- [ ] ignored\n```\n"
        self.assertEqual(mdtext.checkboxes(text), [(False, "first"), (True, "second"), (True, "third")])
        blocks = mdtext.fenced_blocks("```sh\nrm -rf x\n```\n~~~\nplain\n~~~")
        self.assertEqual(blocks, [("sh", "rm -rf x"), ("", "plain")])
