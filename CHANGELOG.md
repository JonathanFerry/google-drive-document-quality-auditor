# Changelog

Versions follow [Semantic Versioning](https://semver.org/). Before 1.0, a new middle number can change behaviour.

## 0.2.0 - 2026-12-27

An audit of version 0.1 found results that could be out of date, wrongly counted or overstated. This version fixes them. [Each defect and its test](docs/testing.md#defects-found-by-the-audit-of-01)

### You need to do something
- Run `drivenorm learn` once. Each Google account now has a scan and baseline of its own, and files are read differently. The old `~/.config/drivenorm/drive.sqlite` is no longer used, and you can delete it.

### Changed: what a finding means
- Only your rules can say "to fix". The baseline says "to review" and never presents a habit as a requirement.
- Every share comes with its numbers and counts only comparable files.
- Bullets are compared level by level.
- What could not be judged is listed per file, with the reason.
- A mistake that is too common to be called unusual is listed as such.

### Changed: behaviour
- A file that changed and could not be read again is "not checked". Its old result is no longer shown.
- A scan with unread files does not become the baseline, unless you add `--allow-incomplete`.
- A list of rules with lines that were not understood does not replace your rules, unless you add `--accept-partial`.
- A plain-words line is used only if it gives one instruction and every word in it is known. Lines with a limit, such as "except in Sheets", are listed as not understood. Some were turned into the opposite before.
- A link to someone else's file needs `--shared`.
- An exemption without features covers every check. Paths can be written as `Handouts`, `Handouts/` or `Handouts/*`, and only `*` is a wildcard.
- For one file, "only these values" for a smaller part of the Drive replaces the rule for a larger part.
- `--csv` and `--json` do not replace an existing file.

### Added
- `--json`, `--version`, and documented exit codes.
- IDs for findings, reports, baselines and rules. The tabs Files and About in a Google Sheet report.
- Reports in Google Sheets are marked INCOMPLETE until they are read back, and an interrupted one is finished by the next run.
- Limits against damaged or hostile files.
- Text in Word's text boxes, footnotes, content controls and insertions.
- A benchmark with known answers and a locked held-out set. Tests on macOS and Windows.

## 0.1.0 - 2026-12-26

First version: baseline, rules in plain words, and reports for Google Docs, Sheets and Slides, Word, Excel and PowerPoint.
