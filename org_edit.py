#!/usr/bin/env python3
# org_edit.py: edits Org files safely. Replaces text in one list item or paragraph and rewraps
#   it, adds list items, sets TODO keywords and properties, aligns tables as Emacs does, and
#   checks a file. Never edits source/example/export/comment/verse blocks, drawers, headings
#   or tables (except align-table). Text is found by a phrase that must match exactly once.
# Usage: python3 agent-tools/org_edit.py COMMAND FILE ... [options]
#   replace FILE OLD NEW               OLD in the one item or paragraph holding it
#   append FILE ANCHOR TEXT            TEXT added at the end of the block holding ANCHOR
#   reflow FILE ANCHOR... | --all      rewraps the blocks holding each ANCHOR, or all of them
#                                      (needs a width; only line breaks may change: checked)
#   add-item FILE --under HEADING TEXT new item at the end of HEADING's own text
#   todo FILE HEADING STATE            sets HEADING's TODO keyword
#   set-property FILE HEADING KEY VALUE  sets KEY in HEADING's :PROPERTIES: drawer
#   align-table FILE [ANCHOR] [--all]  aligns the table holding ANCHOR, or every table
#   check FILE                         reports over-wide lines, lines Org reads as list items
#                                      after an unfinished sentence, and unaligned tables
#   Options: --width N (else the file's Emacs fill-column; neither: no rewrapping, line breaks
#   kept), --under HEADING (search one section), --in ANCHOR (search one block), --states
#   "TODO NEXT | DONE" (when the file has no #+TODO line), --show-emphasis (tables: count
#   emphasis markers; default hidden, as in an Emacs with org-hide-emphasis-markers), --dry-run,
#   --json, --quiet (no diff). A phrase matches ignoring spacing and line breaks; HEADING matches
#   whole words of the heading line. Put "--" before a phrase that starts with "-".
#   Exit: 0 done, 2 error (nothing written), 3 check found problems.
# Python: sys.path.insert(0, "agent-tools"); import org_edit; doc = org_edit.load(path);
#   org_edit.replace(doc, old, new, under=None, within=None, width=None); org_edit.save(doc).
#   Also append, reflow, add_item, set_todo, set_property, align_table, check; parse(text) and
#   doc.text() without files. Errors raise org_edit.OrgEditError and change nothing.
# Example: printf -- '- an old item\n' > /tmp/x.org &&
#   python3 agent-tools/org_edit.py replace /tmp/x.org old new
#   prints "replace: item at line 1, line breaks kept" and a diff turning "- an old item" into
#   "- an new item".
# Requires: Python 3.9+, no extra packages. Master copy: /work/org_edit/.
import argparse
import difflib
import json
import os
import re
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

ERROR_EXIT = 2
PROBLEM_EXIT = 3

HEADING_RE = re.compile(r"^(\*+)(?:[ \t]+|$)")
ITEM_RE = re.compile(r"^([ \t]*)([-+*]|\d+[.)])(?=[ \t]|$)")
BLOCK_BEGIN_RE = re.compile(r"^[ \t]*#\+begin(?:_(\S+)|:)", re.I)
TABLE_RE = re.compile(r"^[ \t]*(?:\||\+[-=])")
RULE_RE = re.compile(r"^[ \t]*-{5,}[ \t]*$")
DRAWER_RE = re.compile(r"^[ \t]*:([\w-]+):[ \t]*$")
DRAWER_END_RE = re.compile(r"^[ \t]*:END:[ \t]*$", re.I)
LATEX_BEGIN_RE = re.compile(r"^[ \t]*\\begin\{([^}]+)\}")
FOOTNOTE_RE = re.compile(r"^\[fn:[^\]\s]+\][ \t]*")
PLANNING_RE = re.compile(r"^[ \t]*(?:SCHEDULED|DEADLINE|CLOSED):")
STRUCTURE_RES = [
    re.compile(r"^[ \t]*#\+\S"),                # keyword, or a block line without its pair
    re.compile(r"^[ \t]*#(?:[ \t]|$)"),         # comment
    re.compile(r"^[ \t]*:(?:[ \t]|$)"),         # fixed-width line
    re.compile(r"^[ \t]*:[\w-]+:[ \t]*$"),      # drawer line without its pair
    PLANNING_RE,
    re.compile(r"^[ \t]*CLOCK:"),
    re.compile(r"^%%\("),                       # diary sexp
    LATEX_BEGIN_RE,
]
VERBATIM_BLOCKS = {"src", "example", "export", "comment", "verse"}
TODO_DECL_RE = re.compile(r"^#\+(?:SEQ_|TYP_)?TODO:[ \t]*(.*)$", re.I)
PROPERTY_RE = re.compile(r"^([ \t]*):([^\s:]+):(?:[ \t]+(.*?))?[ \t]*$")
TOKEN_RE = re.compile(r"(?:\[\[.*?\]\]|\S)+")
STRUCTURE_START_RE = re.compile(
    r"[-+]|\*+|\d+[.)]|\|.*|#|#\+.*|:|:[\w-]+:|-{5,}|\[fn:.*|\\begin\{.*|%%\(.*|\+[-=].*"
    r"|(?:SCHEDULED|DEADLINE|CLOSED|CLOCK):.*")
LINK_RE = re.compile(r"\[\[((?:[^\]\\]|\\.)*)\](?:\[(.*?)\])?\]")
EMPHASIS_RE = re.compile(
    r"(?:(?<=[\s\-('\"{])|^)([*/_+=~])(\S|\S.*?\S)\1(?=[\s\-.,:!?;'\")}\\\[]|$)")
NUMBER_RE = re.compile(
    r"(?:[<>]?[-+^.0-9]*[0-9][-+^.0-9eEdDx()%:]*|[<>]?[-+]?0[xX][0-9a-fA-F.]+"
    r"|[<>]?[-+]?[0-9]+#[0-9a-zA-Z.]+|nan|[-+u]?inf)")
COOKIE_RE = re.compile(r"<([lrc])?(\d+)?>")
SOFT_HYPHEN = "\u00ad"
SENTENCE_END = (":", ".", ";", ")", "?", "!", "'", '"', ",", "}")
KIND_NAMES = {
    "heading": "a heading", "table": "a table", "rule": "a horizontal rule",
    "structure": "a keyword, comment, drawer or fixed-width line",
    "open": "the first line of a block or drawer", "close": "the last line of a block or drawer",
    "protected": "a source, example, export, comment or verse block, a drawer or a LaTeX block",
}


class OrgEditError(Exception):
    def __init__(self, message, details=()):
        super().__init__(message)
        self.message = message
        self.details = list(details)


@dataclass
class Doc:
    lines: List[str]
    newline: str = "\n"
    final_newline: bool = True
    path: Optional[str] = None

    def text(self):
        if not self.lines:
            return ""
        end = self.newline if self.final_newline else ""
        return self.newline.join(self.lines) + end


@dataclass
class Change:
    op: str
    line: int
    old: List[str]
    new: List[str]
    note: str
    warnings: List[str] = field(default_factory=list)


@dataclass
class Problem:
    line: int
    message: str


@dataclass
class Block:
    start: int
    end: int
    kind: str
    prefix: str
    indent: str


def parse(text, path=None):
    newline = "\r\n" if "\r\n" in text else "\n"
    if newline == "\r\n" and "\n" in text.replace("\r\n", ""):
        raise OrgEditError("mixed line endings (CRLF and LF): make them consistent first")
    final = text.endswith(newline) or not text
    body = text[:-len(newline)] if text.endswith(newline) else text
    lines = body.split(newline) if text else []
    return Doc(lines, newline, final, path)


def load(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as error:
        raise OrgEditError(f"cannot read {path}: {error.strerror}") from error
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise OrgEditError(f"{path} is not valid UTF-8 (byte {error.start})") from error
    return parse(text, path)


def save(doc, path=None):
    target = os.path.realpath(path or doc.path)
    mode = os.stat(target).st_mode & 0o7777 if os.path.exists(target) else None
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".org_edit-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(doc.text().encode("utf-8"))
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


def local_variables(lines):
    found = {}
    if lines:
        first = lines[1] if lines[0].startswith("#!") and len(lines) > 1 else lines[0]
        match = re.search(r"-\*-(.*?)-\*-", first)
        if match:
            for pair in match.group(1).split(";"):
                add_variable(found, pair)
    read_local_block(lines, found)
    return found


def add_variable(found, pair):
    name, colon, value = pair.partition(":")
    if colon:
        found[name.strip().lower()] = value.strip()


def read_local_block(lines, found):
    size, start = 0, len(lines)
    while start > 0 and size < 3000:
        start -= 1
        size += len(lines[start]) + 1
    for i in range(len(lines) - 1, start - 1, -1):
        match = re.match(r"^(.*?)Local Variables:(.*)$", lines[i], re.I)
        if match:
            read_local_lines(lines[i + 1:], match.group(1), match.group(2).strip(), found)
            return


def read_local_lines(lines, prefix, suffix, found):
    for line in lines:
        if not line.startswith(prefix):
            return
        content = line[len(prefix):]
        if suffix and content.rstrip().endswith(suffix):
            content = content.rstrip()[:-len(suffix)]
        if content.strip().lower() == "end:":
            return
        add_variable(found, content)


def file_width(doc):
    value = local_variables(doc.lines).get("fill-column")
    return int(value) if value and value.isdigit() else None


def hides_emphasis(doc, show_emphasis=None):
    if show_emphasis is not None:
        return not show_emphasis
    value = local_variables(doc.lines).get("org-hide-emphasis-markers")
    return value is None or value != "nil"


def char_width(char):
    category = unicodedata.category(char)
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    if char != SOFT_HYPHEN and (unicodedata.combining(char) or category in ("Mn", "Me", "Cf")):
        return 0
    return 1


def text_width(text):
    return sum(char_width(char) for char in text)


def shown_width(text, hide_emphasis):
    shown = LINK_RE.sub(shown_link, text)
    if hide_emphasis:
        shown = EMPHASIS_RE.sub(lambda match: match.group(2), shown)
    return text_width(shown)


def shown_link(match):
    if match.group(2) == "":
        return match.group(0)
    return match.group(2) or match.group(1)


def indentation(line):
    return len(line) - len(line.lstrip(" \t"))


def classify(lines):
    kinds = [""] * len(lines)
    i = 0
    while i < len(lines):
        end = region_end(lines, i)
        if end is None:
            kinds[i] = line_kind(lines[i])
            i += 1
            continue
        kinds[i], kinds[end] = "open", "close"
        for j in range(i + 1, end):
            kinds[j] = "protected"
        i = end + 1
    return kinds


def region_end(lines, i):
    line = lines[i]
    block = BLOCK_BEGIN_RE.match(line)
    if block:
        name = block.group(1)
        if name is None:
            return find_line(lines, i, re.compile(r"^[ \t]*#\+end:", re.I))
        if name.lower() in VERBATIM_BLOCKS:
            closing = re.compile(r"^[ \t]*#\+end_" + re.escape(name) + r"[ \t]*$", re.I)
            return find_line(lines, i, closing)
        return None
    if DRAWER_RE.match(line) and not DRAWER_END_RE.match(line):
        return find_line(lines, i, DRAWER_END_RE, stop=HEADING_RE)
    latex = LATEX_BEGIN_RE.match(line)
    if latex:
        closing = re.compile(r"^[ \t]*\\end\{" + re.escape(latex.group(1)) + r"\}")
        return find_line(lines, i, closing)
    return None


def find_line(lines, start, pattern, stop=None):
    for j in range(start + 1, len(lines)):
        if pattern.match(lines[j]):
            return j
        if stop and stop.match(lines[j]):
            return None
    return None


def line_kind(line):
    if not line.strip():
        return "blank"
    if HEADING_RE.match(line):
        return "heading"
    if ITEM_RE.match(line):
        return "item"
    if TABLE_RE.match(line):
        return "table"
    if RULE_RE.match(line):
        return "rule"
    if any(pattern.match(line) for pattern in STRUCTURE_RES):
        return "structure"
    if FOOTNOTE_RE.match(line):
        return "footnote"
    return "text"


def find_blocks(lines, kinds):
    blocks, i = [], 0
    while i < len(lines):
        kind = kinds[i]
        if kind == "item":
            prefix, column = item_prefix(lines[i])
            end = continuation_end(lines, kinds, i, indentation(lines[i]) + 1)
            blocks.append(Block(i, end, "item", prefix, " " * column))
        elif kind == "footnote":
            prefix = FOOTNOTE_RE.match(lines[i]).group(0)
            end = continuation_end(lines, kinds, i, 0)
            blocks.append(Block(i, end, "footnote", prefix, ""))
        elif kind == "text":
            prefix = lines[i][:indentation(lines[i])]
            end = continuation_end(lines, kinds, i, len(prefix))
            blocks.append(Block(i, end, "paragraph", prefix, prefix))
        else:
            i += 1
            continue
        i = end
    return blocks


def continuation_end(lines, kinds, start, least_indent):
    end = start + 1
    while end < len(lines) and kinds[end] == "text" and indentation(lines[end]) >= least_indent:
        end += 1
    return end


def item_prefix(line):
    match = ITEM_RE.match(line)
    position = match.end() + indentation(line[match.end():])
    for pattern in (r"\[@(?:\d+|[A-Za-z])\][ \t]*", r"\[[ X-]\](?:[ \t]+|$)"):
        extra = re.match(pattern, line[position:])
        if extra:
            position += extra.end()
    if not match.group(2)[0].isdigit():
        tag = re.match(r".*?[ \t]+::(?:[ \t]+|$)", line[position:])
        if tag:
            position += tag.end()
    return line[:position], len(match.group(1)) + len(match.group(2)) + 1


class Outline:
    def __init__(self, lines):
        self.lines = lines
        self.kinds = classify(lines)
        self.blocks = find_blocks(lines, self.kinds)
        self.headings = [(i, len(HEADING_RE.match(lines[i]).group(1)))
                         for i, kind in enumerate(self.kinds) if kind == "heading"]

    def heading_index(self, text):
        pattern = heading_pattern(text)
        hits = [i for i, _ in self.headings if pattern.search(self.lines[i])]
        if len(hits) != 1:
            what = "no heading matches" if not hits else f"{len(hits)} headings match"
            raise OrgEditError(f"{what} {text!r}: give words that only its heading has",
                               [quote_line(self.lines, i) for i in hits[:10]])
        return hits[0]

    def section_end(self, index):
        level = next(depth for i, depth in self.headings if i == index)
        later = [i for i, depth in self.headings if i > index and depth <= level]
        return later[0] if later else len(self.lines)

    def body_end(self, index):
        later = [i for i, _ in self.headings if i > index]
        return later[0] if later else len(self.lines)

    def scope(self, under):
        if under is None:
            return 0, len(self.lines)
        index = self.heading_index(under)
        return index + 1, self.section_end(index)

    def blocks_in(self, low, high):
        return [block for block in self.blocks if block.start >= low and block.end <= high]

    def body(self, block):
        first = self.lines[block.start][len(block.prefix):].strip()
        return [first] + [self.lines[j].strip() for j in range(block.start + 1, block.end)]


def heading_pattern(text):
    words = text.split()
    if not words:
        raise OrgEditError("the heading text is empty")
    body = r"\s+".join(re.escape(word) for word in words)
    before = r"(?<!\w)" if re.match(r"\w", words[0]) else ""
    after = r"(?!\w)" if re.search(r"\w$", words[-1]) else ""
    return re.compile(r"^\*+\s.*?" + before + body + after)


def phrase_pattern(text):
    words = text.split()
    if not words:
        raise OrgEditError("the text to find is empty")
    return re.compile(r"\s+".join(re.escape(word) for word in words))


def quote_line(lines, index):
    text = lines[index].strip()
    return f"line {index + 1}: {text[:70]}{'...' if len(text) > 70 else ''}"


def locate(outline, text, low, high, within=None):
    pattern = phrase_pattern(text)
    blocks = outline.blocks_in(low, high)
    if within is not None:
        blocks = [anchor_block(outline, within, blocks)]
    hits = []
    for block in blocks:
        joined = "\n".join(outline.body(block))
        hits += [(block, match) for match in pattern.finditer(joined)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        starts = sorted({block.start for block, _ in hits})
        raise OrgEditError(f"{text!r} is found {len(hits)} times: give more words, --in or "
                           f"--under", [quote_line(outline.lines, start) for start in starts[:10]])
    raise not_found(outline, text, pattern, low, high)


def anchor_block(outline, anchor, blocks):
    pattern = phrase_pattern(anchor)
    found = [block for block in blocks if pattern.search("\n".join(outline.body(block)))]
    if len(found) != 1:
        if not found:
            raise not_found(outline, anchor, pattern, 0, len(outline.lines))
        raise OrgEditError(f"{anchor!r} is in {len(found)} items or paragraphs: give more words",
                           [quote_line(outline.lines, block.start) for block in found[:10]])
    return found[0]


def not_found(outline, text, pattern, low, high):
    for i in range(low, high):
        kind = outline.kinds[i]
        if kind in KIND_NAMES and pattern.search(outline.lines[i]):
            hint = "use align-table or the Edit tool" if kind == "table" else "use the Edit tool"
            return OrgEditError(f"{text!r} is only in {KIND_NAMES[kind]}, which org_edit.py does "
                                f"not edit: {hint}", [quote_line(outline.lines, i)])
    return OrgEditError(f"{text!r} is not found in any item or paragraph"
                        + ("" if low == 0 and high == len(outline.lines) else " of that section"))


def check_tabs(lines, block):
    for i in range(block.start, block.end):
        if "\t" in lines[i]:
            raise OrgEditError(f"line {i + 1} holds a tab, which Emacs may measure differently: "
                               "replace it with spaces first (the Edit tool can)")


def split_words(text):
    words, gaps, position = [], [], 0
    for match in TOKEN_RE.finditer(text):
        gaps.append(text[position:match.start()])
        words.append(match.group())
        position = match.end()
    return words, gaps


def starts_structure(word):
    return STRUCTURE_START_RE.fullmatch(word) is not None


def wrap(text, prefix, indent, width):
    words, gaps = split_words(text)
    lines, start = [], 0
    while start < len(words):
        lead = indent if lines else prefix
        end = fill_end(words, gaps, start, width - text_width(lead))
        end = safe_end(words, start, end)
        chunk = words[start] + "".join(gaps[k] + words[k] for k in range(start + 1, end))
        lines.append(lead + chunk)
        start = end
    return lines or [prefix.rstrip()]


def fill_end(words, gaps, start, room):
    used, end = text_width(words[start]), start + 1
    while end < len(words):
        extra = text_width(gaps[end]) + text_width(words[end])
        if used + extra > room:
            break
        used += extra
        end += 1
    return end


def safe_end(words, start, end):
    if end >= len(words):
        return end
    earlier = end
    while earlier > start and starts_structure(words[earlier]):
        earlier -= 1
    if earlier > start:
        return earlier
    while end < len(words) and starts_structure(words[end]):
        end += 1
    return end


def first_word(text):
    words = split_words(text)[0]
    return words[0] if words else ""


def check_first_word(old_text, new_text, line_number):
    word = first_word(new_text)
    if starts_structure(word) and first_word(old_text) != word:
        raise OrgEditError(f"line {line_number} would start with {word!r}, which Org reads as "
                           "structure (a list item, heading, table...): rephrase the text")


def rewrap(outline, block, text, width):
    check_first_word(" ".join(outline.body(block)), text, block.start + 1)
    lines = wrap(text, block.prefix, block.indent, width)
    warnings = [f"line {block.start + k + 1} is {text_width(line)} columns (width {width}): "
                "a word or link longer than the width" for k, line in enumerate(lines)
                if text_width(line) > width]
    return lines, warnings


def keep_breaks(outline, block, joined, span, new):
    start, end = span
    first_line = joined.count("\n", 0, start)
    removed = joined.count("\n", start, end)
    tail = joined[end:]
    if removed and tail and not tail.startswith("\n"):
        tail = "\n" + tail.lstrip(" ")
        removed -= 1
    old_parts = joined.split("\n")
    parts = (joined[:start] + new + tail).split("\n")
    lines = []
    for k, part in enumerate(parts):
        source = k if k <= first_line else k + removed
        if k in (first_line, first_line + 1):
            check_first_word(old_parts[source], part, block.start + k + 1)
        if k == 0:
            lines.append((block.prefix + part).rstrip())
        elif part.strip():
            original = outline.lines[block.start + source]
            lines.append(original[:indentation(original)] + part)
    return lines


def width_warnings(lines, block, new_lines):
    others = [text_width(line) for i, line in enumerate(lines)
              if not block.start <= i < block.end]
    if not others:
        return []
    longest = max(others + [text_width(line) for line in lines[block.start:block.end]])
    return [f"no width given: line {block.start + k + 1} is now {text_width(line)} columns, "
            f"longer than any other line ({longest}): pass --width or set fill-column"
            for k, line in enumerate(new_lines) if text_width(line) > longest]


def apply(doc, op, start, end, new_lines, note, warnings=()):
    change = Change(op, start + 1, doc.lines[start:end], list(new_lines), note, list(warnings))
    doc.lines[start:end] = new_lines
    return change


def describe(op, block, width):
    how = f"rewrapped at {width}" if width else "line breaks kept"
    return f"{op}: {block.kind} at line {block.start + 1}, {how}"


def edited_block(doc, outline, block, joined, span, new, width):
    if "\n" in new or "\r" in new:
        raise OrgEditError("the new text must be one line: the tool wraps it itself")
    text = joined[:span[0]] + new + joined[span[1]:]
    if not text.strip():
        raise OrgEditError("the edit would leave the item or paragraph empty: delete it with "
                           "the Edit tool")
    check_tabs(doc.lines, block)
    if width:
        return rewrap(outline, block, " ".join(text.split("\n")), width)
    new_lines = keep_breaks(outline, block, joined, span, new)
    return new_lines, width_warnings(doc.lines, block, new_lines)


def replace(doc, old, new, under=None, within=None, width=None):
    width = width or file_width(doc)
    outline = Outline(doc.lines)
    low, high = outline.scope(under)
    block, match = locate(outline, old, low, high, within)
    joined = "\n".join(outline.body(block))
    lines, warnings = edited_block(doc, outline, block, joined, match.span(), new, width)
    return apply(doc, "replace", block.start, block.end, lines, describe("replace", block, width),
                 warnings)


def append(doc, anchor, text, under=None, width=None):
    width = width or file_width(doc)
    outline = Outline(doc.lines)
    low, high = outline.scope(under)
    block = anchor_block(outline, anchor, outline.blocks_in(low, high))
    joined = "\n".join(outline.body(block))
    addition = (" " if joined.strip() else "") + text.strip()
    span = (len(joined), len(joined))
    lines, warnings = edited_block(doc, outline, block, joined, span, addition, width)
    return apply(doc, "append", block.start, block.end, lines, describe("append", block, width),
                 warnings)


def reflow(doc, anchors=(), under=None, width=None, all_blocks=False):
    width = width or file_width(doc)
    if not width:
        raise OrgEditError("reflow needs a width: pass --width or set fill-column in the file")
    if bool(anchors) == all_blocks:
        raise OrgEditError("give a phrase found in each block to rewrap, or --all (not both)")
    outline = Outline(doc.lines)
    low, high = outline.scope(under)
    before = list(doc.lines)
    if all_blocks:
        changes = [reflow_all(doc, outline, low, high, width)]
    else:
        changes = reflow_blocks(doc, outline, anchors, low, high, width)
    check_layout_only(doc, before)
    return changes


def reflow_blocks(doc, outline, anchors, low, high, width):
    blocks = {}
    for anchor in anchors:
        block = anchor_block(outline, anchor, outline.blocks_in(low, high))
        blocks[block.start] = block
    changes = []
    for start in sorted(blocks, reverse=True):
        block = blocks[start]
        check_tabs(doc.lines, block)
        lines, warnings = rewrap(outline, block, " ".join(outline.body(block)), width)
        changes.append(apply(doc, "reflow", start, block.end, lines,
                             describe("reflow", block, width), warnings))
    return changes[::-1]


def reflow_all(doc, outline, low, high, width):
    before = list(doc.lines)
    blocks = outline.blocks_in(low, high)
    changed, skipped = 0, []
    for block in reversed(blocks):
        if any("\t" in line for line in before[block.start:block.end]):
            skipped.append(block.start + 1)
            continue
        lines = wrap(" ".join(outline.body(block)), block.prefix, block.indent, width)
        if lines != before[block.start:block.end]:
            changed += 1
            doc.lines[block.start:block.end] = lines
    warnings = [f"{len(skipped)} blocks holding tabs left as they were: lines "
                + ", ".join(map(str, sorted(skipped)))] if skipped else []
    warnings += over_width(doc.lines, width)
    note = (f"reflow --all: {changed} of {len(blocks)} items and paragraphs rewrapped at {width};"
            " words and structure checked unchanged")
    return whole_change("reflow", before, doc.lines, note, warnings)


def over_width(lines, width):
    outline = Outline(lines)
    return [f"line {i + 1} is {text_width(lines[i])} columns (width {width}): a word or link "
            "longer than the width" for block in outline.blocks
            for i in range(block.start, block.end) if text_width(lines[i]) > width]


def whole_change(op, before, after, note, warnings):
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    old_end, new_end = len(before), len(after)
    while old_end > start and new_end > start and before[old_end - 1] == after[new_end - 1]:
        old_end -= 1
        new_end -= 1
    return Change(op, start + 1, before[start:old_end], after[start:new_end], note, warnings)


def layout(lines):
    outline = Outline(lines)
    starts = {block.start: block for block in outline.blocks}
    result, i = [], 0
    while i < len(lines):
        block = starts.get(i)
        if block is None:
            result.append(("line", lines[i]))
            i += 1
            continue
        words = " ".join(outline.body(block)).split()
        result.append((block.kind, block.prefix, block.indent, words))
        i = block.end
    return result


def check_layout_only(doc, before):
    expected, found = layout(before), layout(doc.lines)
    if expected == found:
        return
    position = next((k for k, pair in enumerate(zip(expected, found)) if pair[0] != pair[1]),
                    min(len(expected), len(found)))
    doc.lines[:] = before
    raise OrgEditError(f"rewrapping would change more than line breaks (element {position + 1}"
                       " of the file): nothing written; please report this case")


def add_item(doc, heading, text, width=None):
    width = width or file_width(doc)
    if "\n" in text or not text.strip():
        raise OrgEditError("the item text must be one non-empty line")
    outline = Outline(doc.lines)
    index = outline.heading_index(heading)
    low, high = index + 1, outline.body_end(index)
    filled = [i for i in range(low, high) if outline.kinds[i] != "blank"]
    last = filled[-1] if filled else index
    marker, indent, blank = new_item_marker(outline, filled)
    prefix, block_indent = indent + marker + " ", indent + " " * (len(marker) + 1)
    check_first_word("", text, last + 2)
    lines = wrap(text.strip(), prefix, block_indent, width) if width else [prefix + text.strip()]
    lines = [""] + lines if blank else lines
    note = f"add-item: under line {index + 1}, " + (f"wrapped at {width}" if width else "one line")
    return apply(doc, "add-item", last + 1, last + 1, lines, note)


def new_item_marker(outline, filled):
    reference = reference_item(outline, filled)
    if reference is None:
        indent = min((indentation(outline.lines[i]) for i in filled), default=0)
        return "-", " " * indent, bool(filled)
    line = outline.lines[reference]
    match = ITEM_RE.match(line)
    marker = match.group(2)
    if marker[0].isdigit():
        marker = str(int(marker[:-1]) + 1) + marker[-1]
    return marker, match.group(1), has_blank_sibling(outline, reference)


def reference_item(outline, filled):
    reference, least = None, None
    for i in reversed(filled):
        depth = indentation(outline.lines[i])
        if outline.kinds[i] == "item" and (least is None or depth < least):
            reference = i
        least = depth if least is None else min(least, depth)
    return reference


def has_blank_sibling(outline, reference):
    depth = indentation(outline.lines[reference])
    for i in range(reference - 1, -1, -1):
        kind = outline.kinds[i]
        if kind != "blank" and indentation(outline.lines[i]) <= depth:
            return kind == "item" and outline.kinds[reference - 1] == "blank"
    return False


def todo_keywords(doc, states=None):
    if states:
        return parse_keywords(states), True
    found = []
    for line in doc.lines:
        match = TODO_DECL_RE.match(line)
        if match:
            found += parse_keywords(match.group(1))
    return (found, True) if found else (["TODO", "DONE"], False)


def parse_keywords(text):
    return [re.sub(r"\(.*\)$", "", word) for word in text.split() if word != "|"]


def set_todo(doc, heading, state, states=None):
    keywords, declared = todo_keywords(doc, states)
    if state not in keywords:
        raise OrgEditError(f"{state!r} is not a TODO keyword here (known: {' '.join(keywords)}): "
                           "pass --states with the file's keywords")
    outline = Outline(doc.lines)
    index = outline.heading_index(heading)
    line = doc.lines[index]
    stars = HEADING_RE.match(line).group(1)
    first, _, rest = line[len(stars):].strip().partition(" ")
    if first in keywords:
        title = rest.strip()
    elif not declared and re.fullmatch(r"[A-Z]{2,}", first):
        message = (f"the heading starts with {first!r}: if it is a TODO keyword, pass --states "
                   "with the keywords your Emacs uses")
        raise OrgEditError(message, [quote_line(doc.lines, index)])
    else:
        title = line[len(stars):].strip()
    new_line = stars + " " + state + (" " + title if title else "")
    done = "already" if new_line == line else "set to"
    note = f"todo: line {index + 1} {done} {state}"
    return apply(doc, "todo", index, index + 1, [new_line], note)


def set_property(doc, heading, key, value):
    if not re.fullmatch(r"[^\s:]+", key) or key.upper() in ("END", "PROPERTIES"):
        raise OrgEditError(f"{key!r} is not a valid property name")
    if "\n" in value or "\r" in value:
        raise OrgEditError("the property value must be one line")
    outline = Outline(doc.lines)
    index = outline.heading_index(heading)
    position = index + 1
    if position < len(doc.lines) and PLANNING_RE.match(doc.lines[position]):
        position += 1
    entry = f"{':' + key + ':':<10} {value}".rstrip()
    note = f"set-property: {key} under line {index + 1}"
    if position < len(doc.lines) and doc.lines[position].strip().upper() == ":PROPERTIES:":
        return update_drawer(doc, outline, index, position, key, entry, note)
    return apply(doc, "set-property", position, position, [":PROPERTIES:", entry, ":END:"], note)


def update_drawer(doc, outline, index, start, key, entry, note):
    indent = doc.lines[start][:indentation(doc.lines[start])]
    end = start + 1
    while end < outline.body_end(index) and not DRAWER_END_RE.match(doc.lines[end]):
        end += 1
    if end >= outline.body_end(index):
        raise OrgEditError(f"the :PROPERTIES: drawer at line {start + 1} has no :END: line")
    for i in range(start + 1, end):
        match = PROPERTY_RE.match(doc.lines[i])
        if match and match.group(2).lower() == key.lower():
            return apply(doc, "set-property", i, i + 1, [indent + entry], note)
    return apply(doc, "set-property", end, end, [indent + entry], note)


def find_tables(outline):
    tables, i = [], 0
    while i < len(outline.lines):
        if outline.kinds[i] != "table":
            i += 1
            continue
        end = i
        while end < len(outline.lines) and outline.kinds[end] == "table":
            end += 1
        if all(outline.lines[j].lstrip().startswith("|") for j in range(i, end)):
            tables.append((i, end))
        i = end
    return tables


def split_row(line):
    text = line.strip()[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def column_formats(rows, count, hide):
    widths, aligns = [], []
    for column in range(count):
        cells = [row[column] for row in rows if row is not None]
        widths.append(max([1] + [shown_width(cell, hide) for cell in cells]))
        aligns.append(column_align(cells))
    return widths, aligns


def column_align(cells):
    for cell in cells:
        cookie = COOKIE_RE.fullmatch(cell)
        if cookie and cookie.group(1):
            return cookie.group(1)
    filled = [cell for cell in cells if cell and not COOKIE_RE.fullmatch(cell)]
    numbers = [cell for cell in filled if NUMBER_RE.fullmatch(cell)]
    return "r" if filled and len(numbers) >= 0.5 * len(filled) else "l"


def pad_cell(cell, width, align, hide):
    space = width - shown_width(cell, hide)
    if align == "r":
        return " " * space + cell
    if align == "c":
        return " " * (space // 2) + cell + " " * (space - space // 2)
    return cell + " " * space


def aligned_table(lines, hide):
    indent = lines[0][:indentation(lines[0])]
    rows = [None if line.strip().startswith("|-") else split_row(line) for line in lines]
    count = max([len(row) for row in rows if row is not None], default=1)
    rows = [None if row is None else row + [""] * (count - len(row)) for row in rows]
    widths, aligns = column_formats(rows, count, hide)
    result = []
    for row in rows:
        if row is None:
            result.append(indent + "|" + "+".join("-" * (w + 2) for w in widths) + "|")
        else:
            cells = [pad_cell(c, w, a, hide) for c, w, a in zip(row, widths, aligns)]
            result.append(indent + "| " + " | ".join(cells) + " |")
    return result


def align_table(doc, anchor=None, under=None, all_tables=False, show_emphasis=None):
    hide = hides_emphasis(doc, show_emphasis)
    outline = Outline(doc.lines)
    low, high = outline.scope(under)
    tables = [(s, e) for s, e in find_tables(outline) if s >= low and e <= high]
    if not all_tables:
        tables = [table_with(outline, tables, anchor)]
    changes = []
    for start, end in reversed(tables):
        new_lines = aligned_table(doc.lines[start:end], hide)
        if new_lines != doc.lines[start:end]:
            note = f"align-table: table at line {start + 1}"
            changes.append(apply(doc, "align-table", start, end, new_lines, note))
    return changes[::-1]


def table_with(outline, tables, anchor):
    if anchor is None:
        raise OrgEditError("give a phrase found in the table, or --all")
    pattern = phrase_pattern(anchor)
    found = [t for t in tables if pattern.search("\n".join(outline.lines[t[0]:t[1]]))]
    if len(found) != 1:
        raise OrgEditError(f"{anchor!r} is in {len(found)} tables: give words only one table has",
                           [quote_line(outline.lines, start) for start, _ in found[:10]])
    return found[0]


def check(doc, width=None, show_emphasis=None):
    width = width or file_width(doc)
    outline = Outline(doc.lines)
    problems = []
    for i, line in enumerate(doc.lines):
        if width and text_width(line) > width:
            problems.append(Problem(i + 1, f"{text_width(line)} columns (width {width})"))
        if i and reads_as_item(outline, i):
            problems.append(Problem(i + 1, f"starts with {first_word(line)!r} after an unfinished"
                                    " sentence: Org reads it as a list item"))
    hide = hides_emphasis(doc, show_emphasis)
    for start, end in find_tables(outline):
        aligned = aligned_table(doc.lines[start:end], hide)
        wrong = [start + k + 1 for k, line in enumerate(aligned) if line != doc.lines[start + k]]
        if wrong:
            problems.append(Problem(wrong[0], f"table at line {start + 1} is not aligned "
                                    f"({len(wrong)} rows): run align-table"))
    return sorted(problems, key=lambda problem: problem.line)


def reads_as_item(outline, i):
    previous, line = outline.lines[i - 1], outline.lines[i]
    if outline.kinds[i] != "item" or outline.kinds[i - 1] not in ("text", "item", "footnote"):
        return False
    if previous.rstrip().endswith(SENTENCE_END) or indentation(line) < indentation(previous):
        return False
    return not (outline.kinds[i - 1] == "item" and indentation(line) == indentation(previous))


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("file")
    common.add_argument("--width", type=int, help="wrap width (else the file's fill-column)")
    common.add_argument("--dry-run", action="store_true", help="show the change, write nothing")
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    common.add_argument("--quiet", action="store_true", help="print no diff")
    parser = argparse.ArgumentParser(prog="org_edit.py", description="Edits Org files safely.")
    commands = parser.add_subparsers(dest="command", required=True)
    add_text_commands(commands, common)
    add_heading_commands(commands, common)
    return parser


def add_text_commands(commands, common):
    command = commands.add_parser("replace", parents=[common])
    command.add_argument("old")
    command.add_argument("new")
    command.add_argument("--under", help="heading of the section to search")
    command.add_argument("--in", dest="within", help="text of the block to search")
    command = commands.add_parser("append", parents=[common])
    command.add_argument("anchor")
    command.add_argument("text")
    command.add_argument("--under", help="heading of the section to search")
    command = commands.add_parser("reflow", parents=[common])
    command.add_argument("anchors", nargs="*")
    command.add_argument("--under", help="heading of the section to search")
    command.add_argument("--all", action="store_true", help="every item and paragraph")
    command = commands.add_parser("align-table", parents=[common])
    command.add_argument("anchor", nargs="?")
    command.add_argument("--under", help="heading of the section to search")
    command.add_argument("--all", action="store_true", help="align every table")
    command.add_argument("--show-emphasis", action="store_true", default=None)
    command = commands.add_parser("check", parents=[common])
    command.add_argument("--show-emphasis", action="store_true", default=None)


def add_heading_commands(commands, common):
    command = commands.add_parser("add-item", parents=[common])
    command.add_argument("text")
    command.add_argument("--under", required=True, help="heading text")
    command = commands.add_parser("todo", parents=[common])
    command.add_argument("heading")
    command.add_argument("state")
    command.add_argument("--states", help='keywords, such as "TODO NEXT | DONE"')
    command = commands.add_parser("set-property", parents=[common])
    command.add_argument("heading")
    command.add_argument("key")
    command.add_argument("value")


def run_command(doc, args):
    if args.command == "replace":
        return [replace(doc, args.old, args.new, args.under, args.within, args.width)]
    if args.command == "append":
        return [append(doc, args.anchor, args.text, args.under, args.width)]
    if args.command == "reflow":
        return reflow(doc, args.anchors, args.under, args.width, args.all)
    if args.command == "add-item":
        return [add_item(doc, args.under, args.text, args.width)]
    if args.command == "todo":
        return [set_todo(doc, args.heading, args.state, args.states)]
    if args.command == "set-property":
        return [set_property(doc, args.heading, args.key, args.value)]
    if args.anchor is None and not args.all:
        raise OrgEditError("give a phrase found in the table, or --all")
    return align_table(doc, args.anchor, args.under, args.all, args.show_emphasis)


def print_changes(args, before, doc, changes):
    if args.json:
        written = doc.lines != before and not args.dry_run
        print(json.dumps({"ok": True, "file": args.file, "written": written,
                          "changes": [vars(change) for change in changes],
                          "warnings": [w for change in changes for w in change.warnings]},
                         ensure_ascii=False, indent=1))
        return
    for change in changes:
        for warning in change.warnings:
            print(f"warning: {warning}", file=sys.stderr)
    if args.quiet:
        return
    for change in changes:
        print(change.note + (" (dry run, not written)" if args.dry_run else ""))
    if not changes:
        print("nothing to change")
    name = os.path.basename(args.file)
    for line in difflib.unified_diff(before, doc.lines, f"a/{name}", f"b/{name}", n=0,
                                     lineterm=""):
        print(line)


def print_problems(args, problems):
    if args.json:
        print(json.dumps({"ok": True, "file": args.file,
                          "problems": [vars(problem) for problem in problems]},
                         ensure_ascii=False, indent=1))
        return
    for problem in problems:
        print(f"{args.file}:{problem.line}: {problem.message}")
    if not problems and not args.quiet:
        print(f"{args.file}: no problems found")


def run(args):
    doc = load(args.file)
    if args.command == "check":
        problems = check(doc, args.width, args.show_emphasis)
        print_problems(args, problems)
        return PROBLEM_EXIT if problems else 0
    before = list(doc.lines)
    changes = run_command(doc, args)
    if doc.lines != before and not args.dry_run:
        save(doc)
    print_changes(args, before, doc, changes)
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OrgEditError as error:
        if args.json:
            print(json.dumps({"ok": False, "error": error.message, "details": error.details},
                             ensure_ascii=False, indent=1))
        else:
            print(f"org_edit.py: error: {error.message}", file=sys.stderr)
            for detail in error.details:
                print(f"  {detail}", file=sys.stderr)
        return ERROR_EXIT


if __name__ == "__main__":
    sys.exit(main())
