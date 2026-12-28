# Changelog

Versions follow [Semantic Versioning](https://semver.org/). Before 1.0, a new middle number can change behaviour.

## 0.6.1 - 2026-12-28

Fixes one defect of 0.6.0: files that moved after `learn` still spoke for their old folder.

### Fixed
- **A file is compared with those that are in its folder now.** 0.6.0 went by the folder in which they were learned. If five documents moved from A to B, a document in A was still compared with them, "in this folder", and one in B was not. The same goes for name styles, the usual folder of a category and the files at the top of the Drive.
- What was learned from a file, such as its font, stays as it was. Only where it counts follows the file. You don't need `learn` again.
- After a folder got another name, findings and `drivenorm baseline` say the new one.
- `check` with a link, `baseline`, `preview` and `apply` use the places of the file list that they ask for anyway, not those of the last scan.
- **Every approval is judged again before it is carried out,** by where the files are then. Until now that was only done if some had left your own My Drive. If it no longer follows, for example because its evidence moved or the file is now in a place that your rules exempt, it is out of date and nothing is changed. `review --renew` proposes it anew.
- If a file cannot be read at that moment, its approval waits and is not called out of date.
- A change that an interrupted run had sent, and that never arrived, is not sent again if its rule or habit is gone by then. In a conversion that was not finished, the Office file stays.
- `preview` shows the path that a file has now.

### Good to know
- Your baseline, your rules and an open review stay as they are.
- The benchmarks have the same results as with 0.6.0. No file moves in them, so they could not show this.
- `apply` has still never changed a real Google file. [What is open](docs/acceptance.md#open)

## 0.6.0 - 2026-12-28

Finds more departures from your habits. What counts as unusual stays the same: no more than a tenth of the files.

### Changed
- **A file is compared with its own folder first,** if the folder has a clear habit. Until now only names and places were. If a folder does something else than the rest of the Drive, its files are not reported for it.
- **Small groups are judged more often:** five files of a type are enough if all of them do the same, and fewer than ten can lean on the habit of the whole Drive if they share it.
- Something that half of a folder does is no longer reported.
- The evidence of a finding says whether it is about the folder, the type or the whole Drive.
- Expect more findings "to review" than before, also in the next `review`. Each still needs your approval.

### Added
- `drivenorm check --hints` also lists weaker signs, apart from the findings. They are never proposed as a change.

### Measured
- On 120 new made-up Drives that were locked before, against 0.5.3 on the same files: precision for habits 74.0% and now 76.6%, recall 51.8% and now 63.9%. Rules are found as before. [Plan, result and limits](docs/validation.md#folder-habits-the-plan-written-before-the-held-out-run)
- The results of 0.5.3 stay published. The older sets have new results next to them, and were used for development this time.
- A benchmark for rules about the nine newer checks.

### Good to know
- Your baseline, your rules and an open review stay as they are. No default setting has changed.
- `apply` has still never changed a real Google file. [What is open](docs/acceptance.md#open)

## 0.5.3 - 2026-12-27

Closes two gaps in `review` and `apply` that were found after 0.5.2. There are no new functions.

### Fixed
- **`review` looks a file up before each request that reads it**, and before each new attempt, as `learn` and `check` already did. Until now it looked once, before the first. A file that leaves your own My Drive in between is not read any further, and nothing is proposed for it.
- **`apply` does the same**, before and after it changes a file, and when it looks whether something was done by hand. If a file leaves after a change was sent, the change is reported as not verified.

### Good to know
- Your baseline, your rules and an open review stay as they are.
- `apply` has still never changed a real Google file. [What is open](docs/acceptance.md#open)

### Tests
- The search for private data reads all files through one Git process. On a slow Windows computer its test had been cut off.

## 0.5.2 - 2026-12-27

Closes the two findings of the independent audit of 0.5.1.

### Fixed
- **Review and report Sheets are looked up before each request that reads them too**, and before each new attempt. Until now that was only done right before a change. If such a Sheet leaves your own My Drive while the program works with it, nothing more is read from it or written to it.
- **The location in a report of `check --sheet` opens the place itself:** the document tab or heading, the cell or tab of a spreadsheet, or the slide. Where Google has no such link, it opens the file. Office files always open as a whole.

### Good to know
- The first `check` after the update reads every file once more, to learn where things are. Your baseline stays as it is.

## 0.5.1 - 2026-12-27

Closes what the independent audit of 0.5.0 left open. There are no new functions.

### Fixed
- **A file is looked up again right before it is read.** Between the listing and its turn a file could wait for minutes. If it left your My Drive in that time, it was still read once, and could count for what is normal. Now its owner and all folders around it are asked for before each request, also before a new attempt.
- Whether a file may be read or changed is never decided any more with folders that were looked up earlier in the same run.
- **A review Sheet or report Sheet outside your own My Drive is left alone.** The review Sheet was moved to the trash wherever it was. Now it is not read, not changed and not removed there. `preview` and `apply` stop and say how to go on.

### Releases
- `scripts/release.py` publishes only a commit on which every required CI job has passed. 0.5.0 was published five minutes before the last of these jobs had finished. All of them passed. [What happened](docs/acceptance.md#the-early-release-of-050)

## 0.5.0 - 2026-12-27

An independent audit of 0.4.0 found that some results could be called verified when they were not, and that the review Sheet was hard to use. This version repairs both. [Each defect with its test](docs/testing.md#defects-found-by-the-audit-of-040)

### Changed
- **The review Sheet has two tabs.** FINDINGS has one row for each instance, with six columns: File, Issue, Location, Why flagged, Proposed fix, Decision. FILES has one row for each file, where you can approve or reject what remains of it. The tab for groups is gone.
- Two dashes in one sentence are two rows. Before, a paragraph was approved as a whole.
- The choices are now Pending, Approve, Reject, Manual review and Done manually.
- **Only files that belong to you and are in your own My Drive are read or changed.** Files in folders of other people, in shared drives or without a folder are left out. The option `--shared` is gone.
- A plain number in a name, such as "Report 12", no longer counts as the number of a series, unless your rules name that way of numbering.
- **A file that leaves your My Drive stops counting for what is normal,** in every command. Only a certain answer from Google counts as leaving. A list with holes or an error stops the run and changes nothing.
- **`check --sheet` shows two short tabs** like the review Sheet, with nothing to decide. The full record is in hidden tabs.
- Reports, rules, scans and sign-ins are no longer saved inside a git repository.
- While you are signed in, checking a file on your computer needs the network.
- The package is called `google-drive-document-quality-auditor`, like the repository. The command is still `drivenorm`.

### Added
- "Series - #1" and "Series#1" are ways of numbering that a rule can name.
- `link without underline`: links that do not look like Google's own. By hand.
- The Location opens the tab, cell, slide or heading, where Google has a link for that.
- An [acceptance report](docs/acceptance.md): what was checked for this version, how to repeat it, and what is open.
- The search for private data knows links to folders, IDs, and reports under any name, and can use a list of real names that stays on your computer.
- A [plan](docs/live-test.md) and a script for a test against real Google, in an account of its own. The test has not been carried out.

### Fixed
- Formula results are compared exactly. A result may differ only if the approved change has to cause just that.
- Rows and columns that a color rule or a filter still uses are not deleted, and all structures of a spreadsheet are compared afterwards.
- A converted file is checked again in every case, also when an interrupted run goes on.
- Owner, folder and state of a file are looked up again right before every single request that changes it, also for the folder a file is moved to, each step of a conversion, and what goes to or comes back from the trash.
- The baseline ID, number of files and contents in a report always belong together, also after files were taken out.
- An Office file that was saved while it was being converted is never put into the trash. If it disappears in the meantime, the converted file stays.
- A line such as `Replace "#1" with "- 1" in names` no longer asks for plain numbers.
- "Failed" now means that the file is certain to be as it was. If nobody can say, the row says "NOT VERIFIED".
- A rule and a habit that asked for the same new name blocked each other.

### You need to do something
- Finish or give up an open review with 0.4.0 before you update (`drivenorm review --give-up`).
- Run `drivenorm learn --refresh` once. The old baseline can hold files that are no longer looked at.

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
