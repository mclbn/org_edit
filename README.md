# org_edit

Master copy of `org_edit.py`, the shared tool agents use to edit Org files safely. Projects
get a copy in their `agent-tools/` folder; the tool is developed and tested only here.

| File | Role |
|---|---|
| `org_edit.py` | the tool: one file, Python 3.9+, standard library only; full usage in its header |
| `test_org_edit.py` | its tests (stay here, never copied to projects) |
| `install.sh` | installs or updates the tool in projects |
| `README.md` | this file |

## Commands

| Command | What it does |
|---|---|
| `replace FILE OLD NEW` | replaces OLD in the one item or paragraph holding it, rewraps the whole block |
| `append FILE ANCHOR TEXT` | adds TEXT at the end of the block holding ANCHOR |
| `reflow FILE ANCHOR...` or `--all` | rewraps the blocks holding each ANCHOR, or every block (needs a width; only line breaks may change, checked before writing) |
| `add-item FILE --under HEADING TEXT` | new item at the end of HEADING's own text, before sub-headings |
| `todo FILE HEADING STATE` | changes the TODO keyword only |
| `set-property FILE HEADING KEY VALUE` | creates or updates the `:PROPERTIES:` drawer, as Emacs does |
| `align-table FILE [ANCHOR] [--all]` | aligns a table, or every table, as Emacs's `C-c C-c` does |
| `check FILE` | reports over-wide lines, lines Org reads as list items, unaligned tables |

Options: `--width N`, `--under HEADING`, `--in ANCHOR`, `--states "A B | C"`, `--show-emphasis`,
`--dry-run`, `--json`, `--quiet`. Exit codes: 0 done, 2 error (nothing written), 3 `check`
found problems. Every command is also a Python function (`import org_edit`).

## Rules

- **Finding text.** OLD or ANCHOR must match exactly once, ignoring spacing and line breaks.
  `--under` limits the search to one section, `--in` to one block. HEADING matches whole
  words of a heading line (`IF-5` never matches `IF-50`).
- **Never edited:** source, example, export, comment and verse blocks, drawers, headings,
  tables (except `align-table`), keyword, comment and fixed-width lines. Quote and center
  blocks are prose and are edited.
- **Width.** It comes from `--width`, else from the file's Emacs `fill-column` (a `-*-` first
  line or a Local Variables block). Without either, nothing is rewrapped: the edit is made in
  place and the other line breaks stay; a warning appears if a line becomes longer than any
  other line in the file.
- **Rewrapping** always covers the whole item or paragraph, filling each line as far as it goes,
  like Emacs `M-q`. A line never starts with something Org reads as structure (`-`, `+`, `*`,
  `2026.`, `1)`, `|`, `#`, `:`, `[fn:`...): the word before moves down with it. Links and words
  longer than the width are never split (with a warning). Spaces inside a line are kept.
- **Widths** are on-screen columns: Chinese, Japanese, Korean and most emoji count 2, combining
  marks 0. Wrapping counts the file's text as it is; tables count what Emacs shows (links as
  their description, emphasis markers hidden unless `--show-emphasis` or the file says
  `org-hide-emphasis-markers: nil`).
- **Writing.** All checks run before anything is written; the file is replaced through a
  temporary file, following symbolic links and keeping permissions, line endings (LF or CRLF)
  and the final newline. Tabs in a block to edit, mixed line endings and non-UTF-8 files are
  refused.
- **`add-item`** continues a list ending the heading's text (`3.` after `2.`, same marker and
  indentation, blank line between items only if the list already has them); otherwise it starts
  a `- ` list.
- **`reflow`** checks, before writing, that only line breaks changed: same words in the same
  order, same items, prefixes and structure, every other line untouched. Otherwise it writes
  nothing. With `--all`, blocks holding tabs are left as they are, with a warning.
- **`todo`** reads the file's `#+TODO:` lines (marks such as `DONE(d@/!)` ignored), else TODO
  and DONE; `--states` replaces them. A heading starting with an undeclared upper-case word is
  refused rather than guessed. No `CLOSED:` line is written.

## Installing in a project

```
sh install.sh --dry-run /path/to/project    # shows what would change, README diff included
sh install.sh /path/to/project...           # installs, or updates after a change here
```

For each project, `install.sh`:
- copies `org_edit.py` into `agent-tools/`, creating the folder if needed, over any copy already
  there; a copy that differed from this one (an agent's change) is reported in one line, and
  `--dry-run` prints the `diff` command to compare them first;
- deletes the Org tools it replaces: `orgedit.py`, `reflow_org_items.py`, `tracker_done.py`,
  `tracker_fix.py`, `org_table_widths.py`, and their cached bytecode;
- removes their entries from `agent-tools/README.md` and adds or updates `org_edit.py`'s entry
  at the top of its Tools section (creating the README if needed).

It touches no other file: other tools, folders such as `model_test/`, and mentions of the old
tools outside the README entries stay as they are. Running it again changes nothing.

## Tidying a document once

Text wrapped by hand is often shorter than the width allows (631 of the 1,574 items and
paragraphs of the HELPER fixture). The first edit of such a block rewraps all of it, so its
diff mixes the real change with lines that only moved. To avoid that, tidy each document once,
in a commit of its own, when no other copy of it has edits waiting (they would conflict):

```
python3 agent-tools/org_edit.py reflow HELPER.org --all --width 96
```

It prints `reflow --all: 631 of 1574 items and paragraphs rewrapped at 96; words and structure
checked unchanged`, so the large diff needs no reading. Afterwards an edit's diff shows only the
lines it changed. To keep `git blame` on the real authors, list the tidy commit in a
`.git-blame-ignore-revs` file (`git config blame.ignoreRevsFile .git-blame-ignore-revs`).

## Tests

```
python3 -I test_org_edit.py        # about 20 s
```

60 tests:
- one or more per rule above;
- random tests: 3,000 random texts full of dangerous words;
- against Emacs (skipped without `emacs`): 150 random tables (markers hidden, then shown) and
  every table of the sample files must align exactly as `org-table-align` does, and Org's own
  parser must see the same structure after rewrapping;
- on copies of real files (`ORG_EDIT_SAMPLES`, paths separated by `:`; default: Org files
  under `/work`): `reflow --all` at 96 keeps every word and the structure, and a second run
  changes nothing;
- against the old `orgedit.py`, when present: identical results on 80 items of the HELPER
  fixture;
- `install.sh` on temporary projects.

Tested with Emacs 31.1 and Org 9.8.7.

## Known limits

- **Character widths:** 3,517 of 3,527 characters measured agree with Emacs's `string-width`.
  The rest are 3 symbols Emacs widens itself (U+2690 to U+2692) and emoji newer than Python's
  Unicode tables (6 of Unicode 17).
- **The "read as a list item" check** is a guess: a nested item under a parent line without final
  punctuation looks the same as a wrapping accident (2 reports over 8 sample files).
- `--quiet` hides the diff; warnings still go to the error output.
- Not handled: renumbering lists, `CLOSED:` and logbook entries, table formulas, table.el
  tables, editing heading text (the Edit tool does those).

## Decisions

Taken with the owner on 2026-12-17:

1. Width from `--width` or the file's `fill-column`; without either, no rewrapping.
2. On-screen widths everywhere, and an `align-table` command.
3. Always rewrap the whole item or paragraph; tidy each document once with `reflow --all`.
4. No plain line edits (the Edit tool does them).
5. `check` is part of the tool; `org_table_widths.py` is replaced by it.
6. `tracker_done.py` and `tracker_fix.py` are removed, with no replacement entries.
7. Commands and importable functions; the core never prints, exits or reads the environment,
   so a harness can use it directly.
8. Output: a diff plus warnings; `--json`, `--quiet`.
9. Drawers are never edited as text; `set-property` handles properties.
10. `add-item` continues numbered lists.
11. TODO keywords from `#+TODO:` lines, `--states` as fallback.
12. `todo` changes the keyword only.
13. `helper/model_test/` is out of scope.
14. Master copy here; projects get a copy in `agent-tools/`.
15. Agents may change their copy; reinstalling overwrites it, merging is the owner's job.
16. Reinstalling removes the old tools' README entries and touches no other file.
17. Python 3.9 or later.
18. Tables are aligned with emphasis markers hidden, as in the owner's Emacs.
