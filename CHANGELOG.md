# Changelog

Versions follow [Semantic Versioning](https://semver.org/). Before 1.0, a new middle number can change behaviour.

## 0.4.0 - 2026-12-27

More of what a person can want from their files, found and where it is safe corrected. [What is covered, and how well](docs/requirements.md)

### Added
- Checks for tab names in documents with several tabs, headings without words, dividing lines that are not real ones, bullets typed by hand, the color of bullets, theme colors that are not Google's, columns narrower than their heading, and comments of an Excel import.
- `review` can turn a column of X or yes and no into checkboxes, delete empty rows and columns after the data, widen a column to its heading, set a heading without words to Normal text, and rename a tab. Each says what it can't see, and leaves unclear cases to you.
- `use` in a rule says what to propose instead. A color without it gets the nearest color your rules allow.
- `learn_since` leaves old files out of what is learned.
- `==>`, `-->`, `<-` and `<->` are arrows too. More hidden characters are known. Marks in file names can be any sign, a tag in brackets, or words such as "Copy of".
- Fonts you hardly use come first.

### Changed
- An import note loses only the sentence of the import. A note that is not clear is left to you. Before, a short note went as a whole.
- Joiners in Persian, Hindi or emoji, and no-break spaces as French uses them, are no longer replaced.
- A checkbox, a formula that shows nothing and a note count as used cells.

### You need to do something
- Run `drivenorm learn --refresh` once, because more is read from each file.

## 0.3.0 - 2026-12-27

Until now this tool reported. Now it can also correct, one approved change at a time. [The whole way](docs/normalization.md)

### Added
- `review` proposes changes in a temporary Google Sheet: the exact text or look now and afterwards, the place, the evidence, and whether your rule or the baseline asks for it. You approve, reject or put off single changes or groups.
- `preview` shows what would happen, and `apply --confirm CODE` does exactly that. Every file is read again before and after. A file that changed since is not touched.
- Google Docs, Sheets and Slides are changed in place. Names and folders too.
- Word, Excel and PowerPoint files can become Google files, if nothing in them could get lost. The old file goes to the trash only after the new one is checked.
- `rejections` lists what you rejected. It is not proposed again while nothing about it changes.
- `history` lists what was changed, and how to take it back.
- `login --write` and `logout-write`: changing files needs a sign-in of its own. All other commands go on with the one that can only read.

### Not tried yet
- No real Google file has been changed with this version. All tests of `apply` use a simulated Google.

### You need to do something
- Nothing. Your sign-in, baseline, rules and reports stay valid.

## 0.2.1 - 2026-12-27

An independent audit of version 0.2.0 found eight weak points. This version fixes them. [Each one and its test](docs/testing.md#defects-found-by-the-audit-of-020)

### You need to do something
- Run `drivenorm learn --refresh` once. Folders are now told apart by their IDs, so every file has to be read again. Your sign-in and the list of reports are taken over.
- Programs that read `--json` or `--csv`: the JSON is `drivenorm-report/2`, and the CSV has rows of three kinds, told apart by the column Level.

### Fixed
- Rules that together leave nothing allowed somewhere are refused, also when they only meet through wildcards. The message names a place where it goes wrong, and why.
- A report is compared character by character with what was sent. Spaces and hidden characters used to be ignored. Control characters are written as visible codes.
- Checking unchanged files again finds the report that exists, even if a file was read again in the meantime. The search looks at every page, and one computer saves one report at a time.
- Two folders with the same name no longer count as one, for duplicate names, naming habits and the usual place of a file.
- A CSV without findings says what was checked, with which result.
- A database that cannot be opened, a full disk or damaged contents give a plain message.
- The advice of a rule takes the other rules into account: with two fonts allowed and one of them forbidden here, it names the other.
- Word shading, which is how Google Docs exports a highlight, is read as a highlight.
- A double space in a file name no longer hides its separator.

### Added
- Coverage per file and per check, in every kind of report: complies, differs, not enough evidence, read in part, nothing to check, exempt, not for this type, not checked.
- `path = "id:..."` in a rule or exemption means one folder or file, whatever it is called. If a path fits two folders of one name, the report says so.
- A benchmark for every kind of rule in all six formats. [Results](docs/validation.md#are-your-rules-carried-out)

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
