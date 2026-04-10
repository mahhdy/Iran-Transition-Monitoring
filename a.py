#!/usr/bin/env python3

# fix_persian_numbers.py — Persian Number Formatter for XePersian LaTeX Books
# ===========================================================================

# Fixes two classes of problems in RTL Persian documents:
#   1. Thousands-separator characters  (ASCII comma, Arabic comma, etc.)
#      between digits  →  replaced with  ٬  (U+066C, Persian thousands sep)
#   2. Complex numeric expressions (ranges, additions, currency, large
#      numbers with separators) that the bidi engine can reverse or split
#      →  wrapped in  \N{…}  so they stay as one RTL block.

# Safety:
#   • Never touches TikZ coordinates, \lr{…} blocks, LaTeX internal
#     assignments, file paths, label/ref keys, or comment lines.
#   • Idempotent — running the script twice produces no extra changes.
#   • Creates timestamped backups before modifying any file.

# Usage:
#     python fix_persian_numbers.py                     # process whole project
#     python fix_persian_numbers.py --dry-run            # preview only
#     python fix_persian_numbers.py --dir chapters       # one sub-folder
#     python fix_persian_numbers.py --file chapters/ch03-approaches.tex
# 

import argparse
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

# ════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ════════════════════════════════════════════════════════════════════

BACKUP_SUFFIX = ".bak"
LOG_FILE = "fix_persian_numbers.log"

# Unicode helpers
PERSIAN_SEP    = "\u066C"   # ٬  correct Persian thousands separator
ARABIC_COMMA   = "\u060C"   # ،
LATIN_COMMA    = ","
ZWNJ           = "\u200C"   # zero-width non-joiner (used in Persian)

# Digit character classes
FA_DIGIT   = "\u06F0-\u06F9"          # ۰–۹
AR_DIGIT   = "\u0660-\u0669"          # ٠–٩ (Arabic-Indic)
LA_DIGIT   = "0-9"                     # 0–9
ALL_DIGITS = f"{FA_DIGIT}{AR_DIGIT}{LA_DIGIT}"
D          = f"[{ALL_DIGITS}]"         # any single digit
FD         = f"[{FA_DIGIT}{AR_DIGIT}]" # any single Persian/Arabic digit

# Dashes used for ranges
EN_DASH    = "\u2013"                  # –
EM_DASH    = "\u2014"                  # —
HYPHEN     = "-"
DASHES     = f"[{EN_DASH}{EM_DASH}{HYPHEN}]"

# ════════════════════════════════════════════════════════════════════
# PROTECTED ZONE DETECTION
# ════════════════════════════════════════════════════════════════════

def find_matching_brace(text: str, open_pos: int) -> int:
    """Return index of the matching '}' for a '{' at open_pos, or -1."""
    depth = 0
    i = open_pos
    while i < len(text):
        if text[i] == '{' and (i == 0 or text[i-1] != '\\'):
            depth += 1
        elif text[i] == '}' and (i == 0 or text[i-1] != '\\'):
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def find_protected_zones(text: str) -> list[tuple[int, int]]:
    """
    Return a sorted, merged list of (start, end) index ranges that
    must NOT be modified.
    """
    zones: list[tuple[int, int]] = []

    # 1. Already-wrapped \N{…}
    for m in re.finditer(r'\\N\s*\{', text):
        end = find_matching_brace(text, m.end() - 1)
        if end != -1:
            zones.append((m.start(), end + 1))

    # 2. \lr{…} blocks  (LTR text — numbers inside are fine)
    for m in re.finditer(r'\\lr\s*\{', text):
        end = find_matching_brace(text, m.end() - 1)
        if end != -1:
            zones.append((m.start(), end + 1))

    # 3. \begin{tikzpicture} … \end{tikzpicture}
    #    (protect coordinates — but we will still process \rl{} inside
    #     via a second pass, so mark the WHOLE environment for now)
    for m in re.finditer(
        r'\\begin\s*\{tikzpicture\}.*?\\end\s*\{tikzpicture\}',
        text, re.DOTALL
    ):
        zones.append((m.start(), m.end()))

    # 4. \begin{LTR} … \end{LTR}
    for m in re.finditer(
        r'\\begin\s*\{LTR\}.*?\\end\s*\{LTR\}',
        text, re.DOTALL
    ):
        zones.append((m.start(), m.end()))

    # 5. LaTeX command-style assignments:  \something=1000  or {1000pt}
    for m in re.finditer(
        r'\$$a-zA-Z]+\s*=\s*[0-9]+(?:\.[0-9]+)?(?:pt|mm|cm|em|ex|bp|pc|dd|cc|sp|in)?',
        text
    ):
        zones.append((m.start(), m.end()))

    # 6. Dimension / length values:  {4.2cm}  [3mm]  etc.
    for m in re.finditer(
        r'[{(\[]\s*-?[0-9]+(?:\.[0-9]+)?'
        r'\s*(?:pt|mm|cm|em|ex|bp|pc|dd|cc|sp|in)\s*[})$$]',
        text
    ):
        zones.append((m.start(), m.end()))

    # 7. \label{…}, \ref{…}, \pageref{…}, \cite{…}, \input{…},
    #    \include{…}, \includegraphics[…]{…}
    for m in re.finditer(
        r'\\(?:label|ref|pageref|cite|input|include|includegraphics)'
        r'(?:\s*$$[^$$]*\])?\s*\{[^}]*\}',
        text
    ):
        zones.append((m.start(), m.end()))

    # 8. Comment lines  (from % to end of line)
    for m in re.finditer(r'(?<!\\)%[^\n]*', text):
        zones.append((m.start(), m.end()))

    # 9. \usepackage, \documentclass, and preamble commands with numbers
    for m in re.finditer(
        r'\\(?:usepackage|documentclass|RequirePackage)'
        r'(?:\s*$$[^$$]*\])?\s*\{[^}]*\}',
        text
    ):
        zones.append((m.start(), m.end()))

    # 10. Color definitions and other key=value options in []
    for m in re.finditer(r'$$[^$$]{0,500}\]', text):
        # Protect TikZ-style options blocks with coordinates
        content = m.group()
        if re.search(r'[0-9]+\s*[,]\s*[0-9]+', content):
            zones.append((m.start(), m.end()))

    # 11. at (x,y) coordinate syntax outside tikzpicture
    for m in re.finditer(r'at\s*\([^)]*\)', text):
        zones.append((m.start(), m.end()))

    # 12. node distance, xshift, yshift values
    for m in re.finditer(
        r'(?:xshift|yshift|node distance|scale)\s*=\s*[^,\]}\n]+',
        text
    ):
        zones.append((m.start(), m.end()))

    # Merge overlapping zones
    zones.sort()
    merged: list[tuple[int, int]] = []
    for start, end in zones:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    return merged


def is_protected(pos: int, length: int, zones: list[tuple[int, int]]) -> bool:
    """Check if the range [pos, pos+length) overlaps any protected zone."""
    end = pos + length
    for zs, ze in zones:
        if zs >= end:
            break
        if ze > pos:
            return True
    return False


# ════════════════════════════════════════════════════════════════════
# PHASE 1:  FIX THOUSANDS SEPARATORS
# ════════════════════════════════════════════════════════════════════

def fix_separators(text: str, zones: list[tuple[int, int]]) -> str:
    """
    Replace  ,  ،  between ANY digits with  ٬  (U+066C).
    Only in unprotected zones.
    """
    # Pattern: digit + optional space + comma-like + optional space + digit
    pattern = re.compile(
        f'({D})'
        f'(\\s*[{LATIN_COMMA}{ARABIC_COMMA}]\\s*)'
        f'({D}{{3}}(?!{D}))'   # exactly 3 digits (thousands group)
    )

    result = []
    last_end = 0

    for m in pattern.finditer(text):
        if is_protected(m.start(), len(m.group()), zones):
            continue
        result.append(text[last_end:m.start()])
        result.append(m.group(1) + PERSIAN_SEP + m.group(3))
        last_end = m.end()

    result.append(text[last_end:])
    return ''.join(result)


# ════════════════════════════════════════════════════════════════════
# PHASE 2:  WRAP COMPLEX NUMBERS WITH \N{…}
# ════════════════════════════════════════════════════════════════════

def wrap_numbers(text: str, zones: list[tuple[int, int]]) -> str:
    # """
    #     Wrap numeric expressions that need RTL protection with \N{…}.
        
    #     Targets (in order of priority):
    #     A.  Currency:      \$500M  or  \$۵۰۰M  etc.
    #     B.  Large numbers: ۵۰۰٬۰۰۰  (number with ٬ separator)
    #     C.  Ranges:        ۳٬۰۰۰–۵٬۰۰۰  or  ۵۰۰–۲٬۰۰۰
    #     D.  Plus/suffix:   ۱۰٬۰۰۰+  or  ۴۰۰+
    #     E.  Simple thousands with separator: ۲٬۰۰۰
    # """
    # Build comprehensive pattern
    # --- sub-patterns ---
    num_with_sep = f'{D}{{1,3}}(?:{PERSIAN_SEP}{D}{{3}})+'
    num_plain    = f'{D}{{1,10}}'
    num_any      = f'(?:{num_with_sep}|{num_plain})'
    suffix       = f'(?:[+]|[BMKT]|\\s*میلیون|\\s*میلیارد)?'
    curr_prefix  = r'(?:\\\$\s*)?'
    range_sep    = f'(?:\\s*{DASHES}\\s*)'

    # Full pattern: optional currency + number + optional (range + number) + suffix
    full = (
        f'({curr_prefix})'                          # group 1: currency
        f'({num_any})'                               # group 2: first number
        f'({range_sep}{num_any})?'                   # group 3: optional range
        f'({suffix})'                                # group 4: suffix
    )

    pattern = re.compile(full)

    # We only wrap if the match contains a separator, range dash,
    # currency prefix, or suffix — simple plain numbers don't need it
    def needs_wrapping(match_text: str) -> bool:
        if PERSIAN_SEP in match_text:
            return True
        if any(d in match_text for d in [EN_DASH, EM_DASH]):
            return True
        if '\\$' in match_text:
            return True
        if match_text.rstrip().endswith('+'):
            return True
        if re.search(r'[BMKT]$', match_text.rstrip()):
            return True
        if re.search(r'میلیون|میلیارد', match_text):
            return True
        # Range with hyphen between numbers with 3+ digits
        if re.search(f'{D}{{3,}}{HYPHEN}{D}{{3,}}', match_text):
            return True
        return False

    def already_wrapped(text_before: str) -> bool:
        """Check if immediately preceded by \\N{ """
        stripped = text_before.rstrip()
        return stripped.endswith('\\N{')

    result = []
    last_end = 0

    for m in pattern.finditer(text):
        full_match = m.group(0).strip()
        if not full_match or len(full_match) < 2:
            continue
        if not needs_wrapping(full_match):
            continue
        if is_protected(m.start(), len(m.group(0)), zones):
            continue
        if already_wrapped(text[:m.start()]):
            continue

        result.append(text[last_end:m.start()])
        result.append('\\N{' + full_match + '}')
        last_end = m.end()

    result.append(text[last_end:])
    return ''.join(result)


# ════════════════════════════════════════════════════════════════════
# PHASE 3:  FIX NUMBERS INSIDE TIKZ \rl{…} BLOCKS
# ════════════════════════════════════════════════════════════════════

def fix_tikz_rl_blocks(text: str) -> str:
    """
    Inside tikzpicture environments, find \rl{…} blocks and apply
    separator fixes and wrapping to their contents only.
    """
    tikz_pattern = re.compile(
        r'(\\begin\s*\{tikzpicture\})(.*?)(\\end\s*\{tikzpicture\})',
        re.DOTALL
    )

    def process_tikz(m: re.Match) -> str:
        before = m.group(1)
        body   = m.group(2)
        after  = m.group(3)

        # Find \rl{…} inside the tikz body
        rl_pattern = re.compile(r'(\\rl\s*\{)')

        parts = []
        last = 0
        for rm in rl_pattern.finditer(body):
            parts.append(body[last:rm.start()])
            brace_start = rm.end() - 1
            brace_end = find_matching_brace(body, brace_start)
            if brace_end == -1:
                parts.append(body[rm.start():])
                last = len(body)
                break

            rl_content = body[brace_start + 1:brace_end]

            # Apply fixes to the \rl content
            inner_zones = find_protected_zones(rl_content)
            rl_content = fix_separators(rl_content, inner_zones)
            inner_zones = find_protected_zones(rl_content)
            rl_content = wrap_numbers(rl_content, inner_zones)

            parts.append(rm.group(1) + rl_content + '}')
            last = brace_end + 1

        parts.append(body[last:])
        return before + ''.join(parts) + after

    return tikz_pattern.sub(process_tikz, text)


# ════════════════════════════════════════════════════════════════════
# MAIN PROCESSING PIPELINE
# ════════════════════════════════════════════════════════════════════

def process_text(text: str) -> tuple[str, int]:
    """
    Apply all fixes to the given text. Returns (new_text, change_count).
    """
    original = text
    
    # Phase 0: Normalize existing wrong separators that are already
    #          inside \N{…} — fix them too
    text = re.sub(
        f'(\\\\N\\{{[^}}]*?){D}[{LATIN_COMMA}{ARABIC_COMMA}]({D}{{3}})',
        lambda m: m.group(0).replace(LATIN_COMMA, PERSIAN_SEP)
                             .replace(ARABIC_COMMA, PERSIAN_SEP),
        text
    )

    # Phase 1: Fix separators in unprotected zones
    zones = find_protected_zones(text)
    text = fix_separators(text, zones)

    # Phase 2: Wrap complex numbers
    zones = find_protected_zones(text)  # recompute after phase 1
    text = wrap_numbers(text, zones)

    # Phase 3: Fix inside TikZ \rl{…} blocks
    text = fix_tikz_rl_blocks(text)

    # Phase 4: Clean up any double-wrapping  \N{\N{…}} → \N{…}
    while re.search(r'\\N\{\\N\{', text):
        text = re.sub(
            r'\\N\{\\N\{([^}]*)\}\}',
            r'\\N{\1}',
            text
        )

    # Count changes
    changes = sum(
        1 for a, b in zip(original, text) if a != b
    ) + abs(len(original) - len(text))

    return text, changes


def process_file(
    filepath: Path,
    dry_run: bool = False,
    backup: bool = True
) -> tuple[int, list[str]]:
    """
    Process a single .tex file. Returns (change_count, list_of_messages).
    """
    messages = []

    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            original_text = f.read()
    except Exception as e:
        messages.append(f"  ❌ ERROR reading {filepath}: {e}")
        return 0, messages

    new_text, changes = process_text(original_text)

    if changes == 0:
        messages.append(f"  ✓ {filepath}  — no changes needed")
        return 0, messages

    messages.append(f"  ✏️  {filepath}  — {changes} character(s) changed")

    if dry_run:
        messages.append(f"     (dry-run: file not modified)")
        # Show first few changes as preview
        old_lines = original_text.splitlines()
        new_lines = new_text.splitlines()
        diff_count = 0
        for i, (ol, nl) in enumerate(zip(old_lines, new_lines), 1):
            if ol != nl and diff_count < 10:
                messages.append(f"     Line {i}:")
                messages.append(f"       - {ol.strip()[:100]}")
                messages.append(f"       + {nl.strip()[:100]}")
                diff_count += 1
        if diff_count >= 10:
            messages.append(f"     ... and more changes")
        return changes, messages

    # Create backup
    if backup:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = filepath.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"{filepath.stem}_{timestamp}{BACKUP_SUFFIX}"
        shutil.copy2(filepath, backup_path)
        messages.append(f"     Backup: {backup_path}")

    # Write fixed file
    try:
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(new_text)
        messages.append(f"     ✅ File updated successfully")
    except Exception as e:
        messages.append(f"     ❌ ERROR writing: {e}")

    return changes, messages


def find_tex_files(root: Path) -> list[Path]:
    """Recursively find all .tex files, excluding backup directories."""
    files = []
    for p in sorted(root.rglob("*.tex")):
        if "backups" in p.parts or ".git" in p.parts:
            continue
        files.append(p)
    return files


# ════════════════════════════════════════════════════════════════════
# PREAMBLE CHECKER
# ════════════════════════════════════════════════════════════════════

def check_preamble_command(root: Path) -> list[str]:
    """
    Check if \\N command is defined correctly in the preamble files.
    Must use \\LRE (not \\rl) to prevent digit reversal.
    """
    messages = []
    found = False
    uses_rl = False
    found_file = None
    preamble_dir = root / "preamble"

    search_dirs = [preamble_dir, root]
    for d in search_dirs:
        if not d.exists():
            continue
        for f in d.glob("*.tex"):
            try:
                content = f.read_text(encoding='utf-8')

                # Check for ANY definition of \N
                has_newcommand = r'\newcommand{\N}' in content
                has_providecommand = r'\providecommand{\N}' in content
                has_renewcommand = r'\renewcommand{\N}' in content

                if has_newcommand or has_providecommand or has_renewcommand:
                    found = True
                    found_file = f

                    # Check if it uses the CORRECT definition (\LRE)
                    if r'\LRE' in content and r'\N' in content:
                        messages.append(f"  ✅ \\N command found in {f}")
                        messages.append(f"     Definition uses \\LRE — correct!")

                    # Check if it uses the OLD broken definition (\rl)
                    elif r'\rl' in content and r'\mbox' in content:
                        uses_rl = True
                        messages.append(f"  ⚠️  \\N command found in {f}")
                        messages.append(f"     BUT uses \\rl — THIS REVERSES DIGITS!")

                    # Check for \beginL primitive fallback
                    elif r'\beginL' in content and r'\N' in content:
                        messages.append(f"  ✅ \\N command found in {f}")
                        messages.append(f"     Definition uses \\beginL primitive — correct!")

                    # Unknown definition
                    else:
                        messages.append(f"  ⚠️  \\N command found in {f}")
                        messages.append(f"     Could not verify definition — please check manually")

                    break
            except Exception as e:
                messages.append(f"  ❌ Error reading {f}: {e}")
        if found:
            break

    # ── Case 1: Found but uses broken \rl definition ──
    if found and uses_rl:
        messages.append("")
        messages.append("  " + "─" * 55)
        messages.append("  🔧 ACTION REQUIRED: Fix \\N definition in")
        messages.append(f"     {found_file}")
        messages.append("")
        messages.append("     Replace this BROKEN definition:")
        messages.append("")
        messages.append("       % ❌ BROKEN — \\rl reverses digit order")
        messages.append("       \\newcommand{\\N}[1]{\\mbox{\\rl{#1}}}")
        messages.append("")
        messages.append("     With this CORRECT definition:")
        messages.append("")
        messages.append("       % ✅ FIXED — \\LRE keeps digits LTR, font stays Persian")
        messages.append("       \\renewcommand{\\N}[1]{\\mbox{\\LRE{#1}}}")
        messages.append("")
        messages.append("     Or if \\LRE gives errors, use the XeTeX primitive:")
        messages.append("")
        messages.append("       \\renewcommand{\\N}[1]{\\mbox{\\beginL #1\\endL}}")
        messages.append("  " + "─" * 55)
        messages.append("")

    # ── Case 2: Not found at all ──
    if not found:
        messages.append("")
        messages.append("  " + "─" * 55)
        messages.append("  ❌ \\N command NOT FOUND in preamble!")
        messages.append("")
        messages.append("     Add this to your preamble/commands.tex:")
        messages.append("")
        messages.append("     % ── Persian Number Formatter ──────────────────────")
        messages.append("     % Prevents bidi engine from reversing digit order")
        messages.append("     % in complex numbers (ranges, thousands, currency)")
        messages.append("     %")
        messages.append("     %  Usage:  \\N{۳٬۰۰۰–۵٬۰۰۰}   \\N{۱۵۰٬۰۰۰+}")
        messages.append("     %")
        messages.append("     \\newcommand{\\N}[1]{\\mbox{\\LRE{#1}}}")
        messages.append("     % ─────────────────────────────────────────────────")
        messages.append("")
        messages.append("     Fallback (if \\LRE is unavailable):")
        messages.append("     \\newcommand{\\N}[1]{\\mbox{\\beginL #1\\endL}}")
        messages.append("  " + "─" * 55)
        messages.append("")

    return messages

# ════════════════════════════════════════════════════════════════════
# CLI ENTRY POINT
# ════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="Fix Persian number formatting in XePersian LaTeX files",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
        Examples:
        python fix_persian_numbers.py                  # process entire project
        python fix_persian_numbers.py --dry-run        # preview changes only
        python fix_persian_numbers.py --dir chapters   # one directory
        python fix_persian_numbers.py --file ch03.tex  # one file
        python fix_persian_numbers.py --no-backup      # skip backups
        """
    )
    parser.add_argument(
        '--dir', type=str, default=None,
        help='Process only .tex files in this directory (recursive)'
    )
    parser.add_argument(
        '--file', type=str, default=None,
        help='Process a single .tex file'
    )
    parser.add_argument(
        '--dry-run', action='store_true',
        help='Preview changes without modifying files'
    )
    parser.add_argument(
        '--no-backup', action='store_true',
        help='Skip creating backup files'
    )
    parser.add_argument(
        '--root', type=str, default='.',
        help='Project root directory (default: current directory)'
    )

    args = parser.parse_args()
    root = Path(args.root).resolve()

    print("=" * 65)
    print("  Persian Number Formatter for XePersian LaTeX")
    print("  " + "=" * 61)
    print(f"  Project root: {root}")
    print(f"  Mode: {'DRY RUN (no files modified)' if args.dry_run else 'LIVE'}")
    print("=" * 65)
    print()

    # Check preamble
    print("📋 Checking preamble for \\N command...")
    for msg in check_preamble_command(root):
        print(msg)
    print()

    # Find files to process
    if args.file:
        files = [Path(args.file).resolve()]
        if not files[0].exists():
            print(f"❌ File not found: {files[0]}")
            sys.exit(1)
    elif args.dir:
        target = Path(args.dir)
        if not target.is_absolute():
            target = root / target
        if not target.exists():
            print(f"❌ Directory not found: {target}")
            sys.exit(1)
        files = find_tex_files(target)
    else:
        files = find_tex_files(root)

    if not files:
        print("⚠️  No .tex files found!")
        sys.exit(0)

    print(f"📁 Found {len(files)} .tex file(s) to process")
    print()

    # Process files
    total_changes = 0
    files_changed = 0
    all_messages: list[str] = []

    for filepath in files:
        changes, messages = process_file(
            filepath,
            dry_run=args.dry_run,
            backup=not args.no_backup
        )
        total_changes += changes
        if changes > 0:
            files_changed += 1
        all_messages.extend(messages)

    # Print results
    for msg in all_messages:
        print(msg)

    print()
    print("=" * 65)
    print(f"  📊 Summary")
    print(f"     Files scanned:  {len(files)}")
    print(f"     Files changed:  {files_changed}")
    print(f"     Total changes:  {total_changes} character(s)")
    if args.dry_run:
        print(f"     ⚠️  DRY RUN — no files were modified")
    print("=" * 65)

    # Write log
    log_path = root / LOG_FILE
    try:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"\n{'='*60}\n")
            f.write(f"Run: {datetime.now().isoformat()}\n")
            f.write(f"Mode: {'dry-run' if args.dry_run else 'live'}\n")
            f.write(f"Files: {len(files)} scanned, "
                    f"{files_changed} changed\n")
            f.write(f"Changes: {total_changes}\n")
            for msg in all_messages:
                f.write(msg + "\n")
        print(f"\n  📝 Log written to {log_path}")
    except Exception:
        pass


if __name__ == '__main__':
    main()