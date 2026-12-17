#!/usr/bin/env python3
# test_org_edit.py: tests for org_edit.py. Unit tests need nothing else; the reference tests
#   compare with Emacs (skipped when emacs is not installed) and the real-file tests read
#   copies of Org files listed in ORG_EDIT_SAMPLES (default: Org files of /work).
# Usage: python3 -I test_org_edit.py [-v] [TestClass[.test_name]]
# Requires: Python 3.9+; Emacs 29+ with Org 9.6+ for the reference tests.
import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import org_edit  # noqa: E402

TOOL = os.path.join(HERE, "org_edit.py")
INSTALL = os.path.join(HERE, "install.sh")
EMACS = shutil.which("emacs")
DEFAULT_SAMPLES = ["/work/agent-stack/README.org", "/work/emacs-modular-guide.org",
                   "/work/llm.org", "/work/llm-cyber.org", "/work/lsp/lsp.org", "/work/c.org",
                   "/work/agent-tools-review/helper/model_test/procedure.org",
                   "/work/agent-tools-review/helper/model_test/fixtures/"
                   "HELPER-2026-10-23-start.org"]
OLD_ORGEDIT = "/work/agent-tools-review/helper/orgedit.py"
DANGEROUS = ["-", "+", "*", "**", "2026.", "1)", "|x|", "#", "#+x", ":", ":tag:", "-----",
             "[fn:1]", "\\begin{x}", "%%(x)", "+-+", ":tag:.", "SCHEDULED:", "CLOCK:"]


def read(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return handle.read()


def samples():
    paths = os.environ.get("ORG_EDIT_SAMPLES")
    found = paths.split(os.pathsep) if paths else DEFAULT_SAMPLES
    return [path for path in found if os.path.isfile(path)]


def edit(text, function, *args, **options):
    doc = org_edit.parse(text)
    function(doc, *args, **options)
    return doc.text()


def run_tool(*args, text=None, path=None):
    folder = tempfile.mkdtemp()
    path = path or os.path.join(folder, "t.org")
    if text is not None:
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
    result = subprocess.run([sys.executable, "-I", TOOL, args[0], path] + list(args[1:]),
                            capture_output=True, text=True)
    return result, read(path)


def line_starts(lines):
    return [org_edit.first_word(line) for line in lines[1:]]


class BlockTests(unittest.TestCase):
    def test_item_markers_keep_their_prefix(self):
        for marker in ["- ", "+ ", "  * ", "1. ", "1) ", "- [ ] ", "- [@3] ", "- term :: "]:
            text = marker + "alpha beta gamma delta epsilon zeta eta theta iota kappa\n"
            result = edit(text, org_edit.replace, "kappa", "lambda", width=30)
            self.assertTrue(result.startswith(marker + "alpha"), result)
            self.assertIn("lambda", result)

    def test_continuation_aligns_under_the_text(self):
        text = "10. alpha beta gamma delta epsilon zeta eta theta\n"
        result = edit(text, org_edit.reflow, ["alpha"], width=20)
        self.assertEqual(result, "10. alpha beta gamma\n    delta epsilon\n    zeta eta theta\n")

    def test_sub_items_are_left_alone(self):
        text = "- parent words here\n  - child words here\n"
        result = edit(text, org_edit.replace, "parent", "mother", width=80)
        self.assertEqual(result, "- mother words here\n  - child words here\n")

    def test_indented_paragraph_keeps_its_indentation(self):
        text = "- item\n\n  second paragraph of the item with several words\n"
        result = edit(text, org_edit.reflow, ["second"], width=24)
        expected = "- item\n\n  second paragraph of\n  the item with several\n  words\n"
        self.assertEqual(result, expected)

    def test_structure_lines_end_a_block(self):
        for stop in ["| a |", "#+begin_src sh", ":PROPERTIES:", ": fixed", "# comment",
                     "* Heading", "-----", "#+TITLE: x"]:
            text = f"alpha beta\n{stop}\n"
            result = edit(text, org_edit.replace, "beta", "gamma", width=80)
            self.assertEqual(result, f"alpha gamma\n{stop}\n")

    def test_footnote_definition_is_editable(self):
        text = "[fn:1] a note with words\n"
        self.assertEqual(edit(text, org_edit.replace, "words", "text"), "[fn:1] a note with text\n")


class ProtectionTests(unittest.TestCase):
    def assert_refused(self, text, phrase, word):
        with self.assertRaises(org_edit.OrgEditError) as raised:
            edit(text, org_edit.replace, phrase, "x")
        self.assertIn(word, raised.exception.message)

    def test_verbatim_blocks_drawers_tables_headings(self):
        self.assert_refused("#+begin_src sh\necho secret\n#+end_src\n", "secret", "block")
        self.assert_refused("#+BEGIN_EXAMPLE\nsecret\n#+END_EXAMPLE\n", "secret", "block")
        self.assert_refused("#+begin_verse\nsecret line\n#+end_verse\n", "secret", "block")
        self.assert_refused(":NOTES:\nsecret\n:END:\n", "secret", "drawer")
        self.assert_refused("| secret |\n", "secret", "table")
        self.assert_refused("* secret\n", "secret", "heading")
        self.assert_refused("# secret\n", "secret", "comment")
        self.assert_refused(": secret\n", "secret", "fixed-width")

    def test_quote_block_content_is_prose(self):
        text = "#+begin_quote\nsome words\n#+end_quote\n"
        result = edit(text, org_edit.replace, "some", "other")
        self.assertEqual(result, "#+begin_quote\nother words\n#+end_quote\n")

    def test_unterminated_block_is_not_a_block(self):
        text = "#+begin_src\nwords here\n"
        self.assertEqual(edit(text, org_edit.replace, "words", "text"), "#+begin_src\ntext here\n")

    def test_headings_inside_blocks_are_not_headings(self):
        text = "* A\n#+begin_example\n* B\n#+end_example\n- item\n"
        result = edit(text, org_edit.add_item, "A", "new")
        self.assertTrue(result.endswith("- item\n- new\n"), result)


class MatchTests(unittest.TestCase):
    def test_not_found_and_ambiguous(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("- one\n", org_edit.replace, "two", "x")
        with self.assertRaises(org_edit.OrgEditError) as raised:
            edit("- one one\n", org_edit.replace, "one", "x")
        self.assertIn("2 times", raised.exception.message)
        with self.assertRaises(org_edit.OrgEditError):
            edit("- one\n- one\n", org_edit.replace, "one", "x")

    def test_spacing_and_line_breaks_do_not_matter(self):
        text = "- alpha beta\n  gamma  delta\n"
        result = edit(text, org_edit.replace, "beta gamma delta", "x", width=80)
        self.assertEqual(result, "- alpha x\n")

    def test_regex_characters_are_literal(self):
        self.assertEqual(edit("- a (b) [c]*\n", org_edit.replace, "(b) [c]*", "d"), "- a d\n")

    def test_under_and_in_narrow_the_search(self):
        text = "* IF-50 x\n- word\n* IF-5 y\n- word\n- other word\n"
        result = edit(text, org_edit.replace, "word", "W", under="IF-50")
        self.assertEqual(result, "* IF-50 x\n- W\n* IF-5 y\n- word\n- other word\n")
        result = edit(text, org_edit.replace, "word", "W", under="IF-5", within="other")
        self.assertTrue(result.endswith("- word\n- other W\n"), result)

    def test_heading_words_are_whole(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("* IF-50 x\n", org_edit.set_todo, "IF-5", "TODO")


class WrapTests(unittest.TestCase):
    def test_no_line_starts_with_structure(self):
        for word in DANGEROUS:
            for width in range(12, 30):
                text = f"alpha beta gamma {word} delta epsilon zeta eta"
                lines = org_edit.wrap(text, "- ", "  ", width)
                self.assertTrue(all(not org_edit.starts_structure(w) for w in line_starts(lines)),
                                (word, width, lines))
                self.assertEqual(" ".join(" ".join(lines)[2:].split()), text)

    def test_heading_cannot_appear_at_column_zero(self):
        text = "a b c d e f g h i j k l m n o p q r s t u v w x y z ** heading words"
        for width in range(10, 40):
            self.assertFalse(any(line.startswith("*") for line in org_edit.wrap(text, "", "",
                                                                                 width)))

    def test_links_are_never_split(self):
        text = "see [[https://example.com/a b][the long description]] for more"
        lines = org_edit.wrap(text, "", "", 20)
        self.assertIn("[[https://example.com/a b][the long description]]", lines)

    def test_long_word_gets_a_warning(self):
        doc = org_edit.parse("- see https://example.com/" + "x" * 50 + " now\n")
        change = org_edit.reflow(doc, ["see"], width=30)[0]
        self.assertEqual(len(change.warnings), 1)

    def test_width_is_reached_exactly(self):
        self.assertEqual(org_edit.wrap("aaaa bbbb cccc", "", "", 9), ["aaaa bbbb", "cccc"])

    def test_wide_characters_count_two(self):
        self.assertEqual(org_edit.wrap("日本 日本 日本", "", "", 10), ["日本 日本", "日本"])

    def test_spaces_inside_a_line_are_kept(self):
        self.assertEqual(org_edit.wrap("a  b =x  y= c", "", "", 80), ["a  b =x  y= c"])

    def test_replacement_starting_a_paragraph_with_a_marker_is_refused(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("Alpha beta.\n", org_edit.replace, "Alpha", "- Alpha", width=80)

    def test_reflow_is_idempotent(self):
        text = "- " + " ".join(f"word{i}" for i in range(40)) + "\n"
        once = edit(text, org_edit.reflow, ["word1 "], width=33)
        self.assertEqual(edit(once, org_edit.reflow, ["word1 "], width=33), once)

    def test_tabs_are_refused(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("- a\tb\n", org_edit.replace, "a", "c")


class NoWidthTests(unittest.TestCase):
    def test_line_breaks_are_kept(self):
        text = "- The file is named\n  config.org at the root.\n"
        result = edit(text, org_edit.replace, "named config.org", "named models.org")
        self.assertEqual(result, "- The file is named models.org\n  at the root.\n")

    def test_rest_of_a_spanned_line_stays_on_its_line(self):
        text = "Alpha beta\ngamma - delta\n"
        with self.assertRaises(org_edit.OrgEditError):
            edit(text, org_edit.replace, "beta gamma", "B")
        result = edit("Alpha beta\ngamma delta\nend\n", org_edit.replace, "beta gamma", "B")
        self.assertEqual(result, "Alpha B\ndelta\nend\n")

    def test_emptied_line_is_removed(self):
        text = "Alpha\nbeta\ngamma\n"
        self.assertEqual(edit(text, org_edit.replace, "beta", ""), "Alpha\ngamma\n")

    def test_marker_at_a_line_start_is_refused(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("Alpha\nbeta gamma\n", org_edit.replace, "beta", "-")

    def test_long_line_warning(self):
        doc = org_edit.parse("- short\n- another\n")
        change = org_edit.replace(doc, "short", "x" * 40)
        self.assertTrue(change.warnings)

    def test_append(self):
        self.assertEqual(edit("- a b\n", org_edit.append, "a", "c d"), "- a b c d\n")

    def test_reflow_needs_a_width(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("- a\n", org_edit.reflow, ["a"])

    def test_empty_result_is_refused(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("- a\n", org_edit.replace, "a", "")


class ReflowAllTests(unittest.TestCase):
    TEXT = ("* A\n- alpha beta gamma delta epsilon zeta eta theta\n  iota\n"
            "#+begin_src sh\necho one two three four five six seven\n#+end_src\n"
            "| a | b |\nSome paragraph text\nwith short lines\n* B\n- one two three four"
            " five six seven eight nine\n")

    def test_only_line_breaks_change(self):
        doc = org_edit.parse(self.TEXT)
        change = org_edit.reflow(doc, all_blocks=True, width=24)[0]
        self.assertIn("words and structure checked unchanged", change.note)
        self.assertIn("echo one two three four five six seven", doc.lines)
        self.assertIn("Some paragraph text with", doc.lines)
        self.assertEqual(edit(doc.text(), org_edit.reflow, all_blocks=True, width=24),
                         doc.text())

    def test_one_section_only(self):
        result = edit(self.TEXT, org_edit.reflow, under="B", all_blocks=True, width=24)
        self.assertTrue(result.startswith(self.TEXT.split("* B")[0]))
        self.assertTrue(result.endswith("- one two three four\n  five six seven eight\n  nine\n"))

    def test_a_rewrap_that_changes_words_is_refused(self):
        doc = org_edit.parse(self.TEXT)
        broken = lambda text, prefix, indent, width: [prefix + text.rsplit(" ", 1)[0]]
        with mock.patch.object(org_edit, "wrap", broken):
            with self.assertRaises(org_edit.OrgEditError):
                org_edit.reflow(doc, all_blocks=True, width=24)
        self.assertEqual(doc.text(), self.TEXT)

    def test_blocks_with_tabs_are_skipped(self):
        doc = org_edit.parse("- a\tb c d e f g h i j k l\n- m n o p q r s t u v w\n")
        change = org_edit.reflow(doc, all_blocks=True, width=10)[0]
        self.assertIn("tabs", change.warnings[0])
        self.assertEqual(doc.lines[0], "- a\tb c d e f g h i j k l")

    def test_phrases_and_all_are_exclusive(self):
        result, _ = run_tool("reflow", "--width", "20", "--all", "a", text="- a b\n")
        self.assertEqual(result.returncode, 2)


class FileTests(unittest.TestCase):
    def test_line_endings_and_final_newline(self):
        for text in ["- a b\r\n- c\r\n", "- a b\n- c", "- a b\n- c\n", "- é a\n"]:
            result = edit(text, org_edit.replace, "a", "x")
            self.assertEqual(result, text.replace("a", "x", 1))

    def test_bad_input(self):
        with self.assertRaises(org_edit.OrgEditError):
            org_edit.parse("a\r\nb\n")
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "bad.org")
        with open(path, "wb") as handle:
            handle.write(b"- caf\xe9\n")
        with self.assertRaises(org_edit.OrgEditError):
            org_edit.load(path)

    def test_symlink_and_permissions_are_kept(self):
        folder = tempfile.mkdtemp()
        target, link = os.path.join(folder, "t.org"), os.path.join(folder, "l.org")
        with open(target, "w") as handle:
            handle.write("- a\n")
        os.chmod(target, 0o640)
        os.symlink(target, link)
        doc = org_edit.load(link)
        org_edit.replace(doc, "a", "b")
        org_edit.save(doc)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(read(target), "- b\n")
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o640)

    def test_local_variables(self):
        doc = org_edit.parse("# -*- mode: org; fill-column: 20 -*-\n- a\n")
        self.assertEqual(org_edit.file_width(doc), 20)
        doc = org_edit.parse("- a\n# Local Variables:\n# fill-column: 33\n"
                             "# org-hide-emphasis-markers: nil\n# End:\n")
        self.assertEqual(org_edit.file_width(doc), 33)
        self.assertFalse(org_edit.hides_emphasis(doc))
        self.assertTrue(org_edit.hides_emphasis(org_edit.parse("- a\n")))


class HeadingTests(unittest.TestCase):
    TRACKER = "#+TODO: TODO(t) DOING(d!) DEFERRED | DONE(D@/!)\n* DOING [#A] IF-50 Topic  :tag:\n"

    def test_todo_keywords(self):
        result = edit(self.TRACKER, org_edit.set_todo, "IF-50", "DONE")
        self.assertIn("* DONE [#A] IF-50 Topic  :tag:", result)
        result = edit("* Plain title\n", org_edit.set_todo, "Plain", "TODO")
        self.assertEqual(result, "* TODO Plain title\n")

    def test_undeclared_keyword_needs_states(self):
        with self.assertRaises(org_edit.OrgEditError):
            edit("* NEXT Call\n", org_edit.set_todo, "Call", "DONE")
        result = edit("* NEXT Call\n", org_edit.set_todo, "Call", "DONE", states="NEXT | DONE")
        self.assertEqual(result, "* DONE Call\n")
        with self.assertRaises(org_edit.OrgEditError):
            edit(self.TRACKER, org_edit.set_todo, "IF-50", "CLOSED")

    def test_add_item_continues_the_list(self):
        text = "* D-1 x\n1. one\n2. two\n** Sub\n"
        self.assertIn("2. two\n3. new\n** Sub", edit(text, org_edit.add_item, "D-1", "new"))
        text = "* D-1 x\n1) one\n   more\n"
        self.assertTrue(edit(text, org_edit.add_item, "D-1", "new").endswith("more\n2) new\n"))
        text = "* D-1 x\n- one\n\n- two\n  - nested\n"
        self.assertTrue(edit(text, org_edit.add_item, "D-1", "new").endswith("nested\n\n- new\n"))

    def test_add_item_starts_a_list(self):
        self.assertEqual(edit("* D-1 x\nSome text.\n", org_edit.add_item, "D-1", "new"),
                         "* D-1 x\nSome text.\n\n- new\n")
        self.assertEqual(edit("* D-1 x\n* D-2\n", org_edit.add_item, "D-1", "new"),
                         "* D-1 x\n- new\n* D-2\n")

    def test_set_property(self):
        text = "* A\nSCHEDULED: <2026-12-20 Sun>\nBody.\n"
        result = edit(text, org_edit.set_property, "A", "ID", "x1")
        self.assertEqual(result, "* A\nSCHEDULED: <2026-12-20 Sun>\n:PROPERTIES:\n"
                                 ":ID:       x1\n:END:\nBody.\n")
        result = edit(result, org_edit.set_property, "A", "ID", "x2")
        self.assertIn(":ID:       x2\n:END:", result)
        with self.assertRaises(org_edit.OrgEditError):
            edit(text, org_edit.set_property, "A", "bad key", "x")


class TableAndCheckTests(unittest.TestCase):
    def test_align_table(self):
        text = "| a | =code= |\n|-\n| 日本 | 1 |\n"
        result = edit(text, org_edit.align_table, "code")
        self.assertEqual(result, "| a    | =code= |\n|------+------|\n| 日本 |    1 |\n")
        result = edit(text, org_edit.align_table, "code", show_emphasis=True)
        self.assertEqual(result, "| a    | =code= |\n|------+--------|\n| 日本 |      1 |\n")

    def test_check(self):
        text = ("- a line that is much too long for the width\n"
                "Some text that goes on\n- like this\n| a | b |\n|--+--|\n")
        problems = org_edit.check(org_edit.parse(text), width=30)
        self.assertEqual([p.line for p in problems], [1, 3, 5])


class CommandLineTests(unittest.TestCase):
    def test_success_error_and_dry_run(self):
        result, text = run_tool("replace", "old", "new", text="- old\n")
        self.assertEqual((result.returncode, text), (0, "- new\n"))
        self.assertIn("+- new", result.stdout)
        result, text = run_tool("replace", "absent", "new", text="- old\n")
        self.assertEqual((result.returncode, text), (2, "- old\n"))
        result, text = run_tool("replace", "--dry-run", "old", "new", text="- old\n")
        self.assertEqual((result.returncode, text), (0, "- old\n"))

    def test_dash_phrases_json_and_check_exit(self):
        result, text = run_tool("replace", "--json", "--", "-x", "y", text="- a -x b\n")
        self.assertEqual(text, "- a y b\n")
        self.assertTrue(json.loads(result.stdout)["ok"])
        result, _ = run_tool("check", "--width", "5", text="- far too long\n")
        self.assertEqual(result.returncode, 3)


class RandomTests(unittest.TestCase):
    def test_random_text_wraps_safely(self):
        rng = random.Random(7)
        vocabulary = ["word", "a", "longerword", "日本語", "x=y", "[[a b][c d]]"] + DANGEROUS
        for _ in range(3000):
            words = [rng.choice(vocabulary) for _ in range(rng.randint(1, 30))]
            width = rng.randint(8, 60)
            lines = org_edit.wrap(" ".join(words), "- ", "  ", width)
            self.assertEqual(" ".join(lines)[2:].split(), " ".join(words).split())
            for line in lines[1:]:
                self.assertFalse(org_edit.starts_structure(org_edit.first_word(line)), lines)
            for line in lines:
                words_on_line = org_edit.split_words(line[2:])[0]
                fits = org_edit.text_width(line) <= width
                self.assertTrue(fits or len(words_on_line) == 1
                                or any(org_edit.starts_structure(w) for w in words_on_line),
                                (width, lines))


class InstallTests(unittest.TestCase):
    README = ("# Agent tools\n\nIntro.\n\n## Tools\n\n- orgedit.py: old.\n  Usage: old.\n"
              "- keep.sh: kept.\n  Usage: sh keep.sh\n- tracker_fix.py: old.\n\n"
              "## Commands\n\n- Run a thing: cmd\n")

    def project(self):
        root = tempfile.mkdtemp()
        tools = os.path.join(root, "agent-tools")
        os.makedirs(os.path.join(tools, "model_test"))
        for name in ("orgedit.py", "tracker_fix.py", "keep.sh"):
            open(os.path.join(tools, name), "w").close()
        with open(os.path.join(tools, "README.md"), "w") as handle:
            handle.write(self.README)
        return root, tools

    def install(self, *args):
        return subprocess.run(["sh", INSTALL] + list(args), capture_output=True, text=True)

    def test_install_replaces_the_old_tools(self):
        root, tools = self.project()
        self.assertEqual(self.install(root).returncode, 0)
        self.assertEqual(sorted(os.listdir(tools)),
                         ["README.md", "keep.sh", "model_test", "org_edit.py"])
        readme = read(os.path.join(tools, "README.md"))
        self.assertNotIn("orgedit", readme)
        self.assertNotIn("tracker_fix", readme)
        self.assertIn("## Tools\n\n- org_edit.py:", readme)
        kept = "- keep.sh: kept.\n  Usage: sh keep.sh\n\n## Commands\n\n- Run a thing"
        self.assertIn(kept, readme)
        self.assertEqual(read(os.path.join(tools, "org_edit.py")), read(TOOL))
        self.assertIn("already up to date", self.install(root).stdout)

    def test_dry_run_and_modified_copy(self):
        root, tools = self.project()
        dry_run = self.install("--dry-run", root).stdout
        self.assertIn("would delete orgedit.py tracker_fix.py", dry_run)
        self.assertTrue(os.path.exists(os.path.join(tools, "orgedit.py")))
        self.install(root)
        with open(os.path.join(tools, "org_edit.py"), "a") as handle:
            handle.write("# local change\n")
        self.assertIn("differed from the master copy", self.install(root).stdout)

    def test_new_project_and_errors(self):
        root = tempfile.mkdtemp()
        self.assertIn("README.md created", self.install(root).stdout)
        self.assertEqual(self.install(os.path.join(root, "missing")).returncode, 1)
        self.assertEqual(self.install(HERE).returncode, 1)


def emacs_run(path, body, hide=True):
    setup = (f'(setq org-hide-emphasis-markers {"t" if hide else "nil"}) '
             '(set-language-environment "UTF-8") (setq org-adapt-indentation nil) '
             f'(find-file "{path}") (font-lock-ensure) ')
    result = subprocess.run([EMACS, "-Q", "--batch", "--eval", f"(progn {setup}{body})"],
                            capture_output=True, text=True, timeout=600)
    return result.stdout


def emacs_align(text, hide=True):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "t.org")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    emacs_run(path, "(org-table-map-tables (lambda () (org-table-align)) t) (save-buffer)", hide)
    return read(path)


def emacs_structure(text):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "t.org")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    types = ("'(headline paragraph plain-list item table table-row src-block example-block "
             "quote-block verse-block drawer property-drawer keyword fixed-width comment "
             "horizontal-rule footnote-definition planning clock)")
    body = (f"(princ (mapconcat #'identity (org-element-map (org-element-parse-buffer) {types} "
            "(lambda (e) (symbol-name (org-element-type e)))) \" \"))")
    return emacs_run(path, body)


def random_table(rng):
    cells = ["a", "word", "12", "-3.5", "", "日本", "é", "=code=", "~a b~", "*bold* x",
             "[[https://x.org][link]]", "[[*Heading]]", "x*y*z", "(=v=)", "<c>", "1e3", "n/a"]
    columns = rng.randint(1, 5)
    rows = []
    for _ in range(rng.randint(1, 6)):
        if rng.random() < 0.2:
            rows.append("|-")
        else:
            row = [rng.choice(cells) for _ in range(rng.randint(1, columns))]
            rows.append("|" + "|".join(f" {cell} " for cell in row) + "|")
    indent = rng.choice(["", "  "])
    return "\n".join(indent + row for row in rows)


@unittest.skipUnless(EMACS, "emacs is not installed")
class EmacsTests(unittest.TestCase):
    def test_random_tables_align_as_in_emacs(self):
        rng = random.Random(11)
        text = "\n\n".join(random_table(rng) for _ in range(150)) + "\n"
        for hide in (True, False):
            mine = edit(text, org_edit.align_table, all_tables=True, show_emphasis=not hide)
            self.assertEqual(mine, emacs_align(text, hide))

    def test_real_tables_align_as_in_emacs(self):
        for path in samples():
            text = read(path)
            mine = edit(text, org_edit.align_table, all_tables=True)
            self.assertEqual(mine, emacs_align(text), path)

    def test_rewrapping_keeps_the_structure(self):
        rng = random.Random(5)
        vocabulary = ["word", "words", "2026.", "x"] + DANGEROUS
        items = []
        for k in range(200):
            words = " ".join(rng.choice(vocabulary) for _ in range(rng.randint(3, 25)))
            items.append(rng.choice(["- ", "1. ", "", "  + "]) + f"start{k}end {words}.")
        text = "* H\n" + "\n\n".join(items) + "\n"
        doc = org_edit.parse(text)
        org_edit.reflow(doc, [f"start{k}end" for k in range(200)], width=rng.randint(15, 40))
        self.assertEqual(emacs_structure(doc.text()), emacs_structure(text))


@unittest.skipUnless(samples(), "no sample Org files")
class RealFileTests(unittest.TestCase):
    def test_reflow_all_keeps_words_and_structure(self):
        for path in samples():
            doc = org_edit.load(path)
            before = doc.text()
            org_edit.reflow(doc, all_blocks=True, width=96)
            self.assertEqual(org_edit.reflow(doc, all_blocks=True, width=96)[0].old, [], path)
            if EMACS:
                self.assertEqual(emacs_structure(doc.text()), emacs_structure(before), path)


@unittest.skipUnless(os.path.isfile(OLD_ORGEDIT) and os.path.isfile(DEFAULT_SAMPLES[-1]),
                     "old orgedit.py or the HELPER fixture is missing")
class OldToolTests(unittest.TestCase):
    def test_same_result_as_orgedit_on_helper(self):
        sys.path.insert(0, os.path.dirname(OLD_ORGEDIT))
        import orgedit
        lines = read(DEFAULT_SAMPLES[-1]).split("\n")
        outline = org_edit.Outline(lines)
        bullets = [b for b in outline.blocks if b.kind == "item"
                   and lines[b.start].startswith("- ") and b.end - b.start >= 2]
        differences = []
        for block in random.Random(3).sample(bullets, 80):
            phrase = " ".join(outline.body(block))
            try:
                reference = orgedit.edit_containing(list(lines), phrase, phrase + " added")
            except SystemExit:
                continue
            doc = org_edit.Doc(list(lines))
            try:
                org_edit.replace(doc, phrase, phrase + " added", width=96)
            except org_edit.OrgEditError as error:
                differences.append((block.start + 1, error.message))
                continue
            if reference != doc.lines:
                differences.append((block.start + 1, "different lines"))
        self.assertEqual(differences, [])


if __name__ == "__main__":
    unittest.main()
