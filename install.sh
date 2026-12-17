#!/bin/sh
# install.sh: installs org_edit.py in projects' agent-tools/ folders. Copies the master copy
#   over the project's copy, deletes the Org tools it replaces (orgedit.py, reflow_org_items.py,
#   tracker_done.py, tracker_fix.py, org_table_widths.py) and their entries in
#   agent-tools/README.md, and adds or updates org_edit.py's entry. Touches nothing else.
# Usage: sh install.sh [--dry-run] PROJECT_DIR...
#   --dry-run prints what would change, README diff included, and changes nothing.
# Example: sh install.sh --dry-run /path/to/helper
#   prints "helper: would install agent-tools/org_edit.py", the tools it would delete and the
#   README.md diff.
# Requires: POSIX sh, awk, cmp, diff.
set -eu

OLD_TOOLS="orgedit.py reflow_org_items.py tracker_done.py tracker_fix.py org_table_widths.py"
MASTER=$(cd "$(dirname "$0")" && pwd)
DRY=0

usage() {
    echo "usage: sh install.sh [--dry-run] PROJECT_DIR..." >&2
    exit 2
}

say() {
    if [ "$DRY" = 1 ]; then
        echo "$LABEL: would $1"
    else
        echo "$LABEL: $2"
    fi
}

entry() {
    echo "- org_edit.py: edits Org files safely: replaces text in one item or paragraph and"
    echo "  rewraps it, adds list items, sets TODO keywords and properties, aligns tables as Emacs"
    echo "  does, checks a file; reflow --all tidies a whole document once. Master: $MASTER/."
    echo "  Usage: python3 agent-tools/org_edit.py COMMAND FILE ... (commands, options: its header)"
}

new_readme() {
    cat <<'EOF'
# Agent tools

Helper tools kept by agents for this project. Read this file before writing a script.
Each tool's header gives its full usage.

## Tools
EOF
}

without_entries() {
    awk -v names="$OLD_TOOLS org_edit.py" '
        BEGIN { count = split(names, list, " "); for (i = 1; i <= count; i++) drop[list[i]] = 1 }
        skipping && /^  / { next }
        { skipping = 0 }
        /^- [^ :]+:/ {
            name = substr($0, 3)
            sub(/:.*/, "", name)
            if (name in drop) { skipping = 1; next }
        }
        { print }
    ' "$1"
}

with_entry() {
    awk -v entry_file="$2" '
        function put_entry(   line) {
            while ((getline line < entry_file) > 0) print line
            close(entry_file)
            done = 1
        }
        waiting { waiting = 0; if ($0 == "") { print; put_entry(); next } put_entry() }
        { print }
        $0 == "## Tools" && !done { waiting = 1 }
        END {
            if (waiting) { print ""; put_entry() }
            if (!done) { print ""; print "## Tools"; print ""; put_entry() }
        }
    ' "$1"
}

update_readme() {
    readme=$1
    work=$(mktemp -d)
    entry > "$work/entry"
    if [ -f "$readme" ]; then cp "$readme" "$work/old"; else new_readme > "$work/old"; fi
    without_entries "$work/old" > "$work/cleaned"
    with_entry "$work/cleaned" "$work/entry" > "$work/new"
    if [ -f "$readme" ] && cmp -s "$readme" "$work/new"; then
        echo "$LABEL: README.md already up to date"
    elif [ "$DRY" = 1 ]; then
        echo "$LABEL: would change README.md:"
        if [ -f "$readme" ]; then
            diff -u "$readme" "$work/new" || true
        else
            diff -u /dev/null "$work/new" || true
        fi
    elif [ -f "$readme" ]; then
        cp "$work/new" "$readme"
        echo "$LABEL: README.md updated (old tools' entries removed, org_edit.py entry written)"
    else
        cp "$work/new" "$readme"
        echo "$LABEL: README.md created"
    fi
    rm -rf "$work"
}

delete_old_tools() {
    tools=$1
    deleted=""
    for name in $OLD_TOOLS; do
        if [ -e "$tools/$name" ]; then
            deleted="$deleted $name"
            [ "$DRY" = 1 ] || rm -f "$tools/$name"
        fi
        for cache in "$tools/__pycache__/${name%.py}".*.pyc; do
            if [ -e "$cache" ] && [ "$DRY" = 0 ]; then rm -f "$cache"; fi
        done
    done
    if [ "$DRY" = 0 ] && [ -d "$tools/__pycache__" ]; then
        rmdir "$tools/__pycache__" 2>/dev/null || true
    fi
    if [ -n "$deleted" ]; then say "delete$deleted" "deleted$deleted"; fi
}

install_copy() {
    tools=$1
    if [ -f "$tools/org_edit.py" ] && ! cmp -s "$MASTER/org_edit.py" "$tools/org_edit.py"; then
        say "replace an org_edit.py that differs from the master copy (compare them with:
  diff $MASTER/org_edit.py $tools/org_edit.py)" \
            "replaced an org_edit.py that differed from the master copy"
    fi
    if [ "$DRY" = 0 ]; then
        mkdir -p "$tools"
        cp "$MASTER/org_edit.py" "$tools/org_edit.py"
    fi
    say "install agent-tools/org_edit.py" "installed agent-tools/org_edit.py"
}

install_into() {
    if [ ! -d "$1" ]; then
        echo "$1: no such folder" >&2
        return 1
    fi
    project=$(cd "$1" && pwd)
    LABEL=$(basename "$project")
    if [ "$project" = "$MASTER" ]; then
        echo "$1: this is the master folder, not a project" >&2
        return 1
    fi
    install_copy "$project/agent-tools"
    delete_old_tools "$project/agent-tools"
    update_readme "$project/agent-tools/README.md"
}

main() {
    if [ "${1:-}" = "--dry-run" ]; then
        DRY=1
        shift
    fi
    [ "$#" -gt 0 ] || usage
    status=0
    for project in "$@"; do
        install_into "$project" || status=1
    done
    exit "$status"
}

main "$@"
