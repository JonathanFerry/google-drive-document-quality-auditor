# How it decides

## Two sources, kept apart

| Judged by | Level | Means |
|---|---|---|
| your rule | to fix, or to review if the rule says so | It breaks a requirement that you wrote down. |
| baseline | to review, always | Few of the files it is compared with do this. That is a fact about your files, not a mistake. |
| note | for information | Something about the check itself, such as a file that could not be read. |

A common practice is never presented as a requirement. That is why the baseline cannot say "to fix", and why its advice ends with "unless this is deliberate".

**Which one wins:** a rule outranks the baseline for the same feature.

- "Only these values" (`allowed`) settles a feature. The baseline stays silent.
- "Only these values" for a smaller part of the Drive replaces the rules for a larger part. For `Reports/*`, a rule with that path counts, not the general one. If two parts of equal size overlap, the rule written last counts.
- **Rules that leave nothing are refused.** "Arial or Calibri" for all files, "no Arial" in `Finance` and "no Calibri" in `*/2026` leave no font for `Finance/2026`. When the rules are read, every kind of place where they meet is looked at, and such a place is named. A rule or exemption for that part settles it.
- "Never these values" (`forbidden`) leaves the other values to the baseline, unless the most common value is itself forbidden. Then it is no measure for the rest.

## What is counted

The unit is one file, never one character, so a long document has one vote. For habits, such as the dash, each file votes for the value it uses most.

A share is always *files that show it* out of *files that could have shown it*:

| | In the count (the denominator) | Left out |
|---|---|---|
| Habits: dash, font, bullet | files of the same kind that have the feature at all | exempt files, files that were not read, the file being judged, Office files |
| Things a file should not have: placeholder, hidden character | all files of the same kind that were read in full | the same, and files read only in part, because "none found" proves nothing there |
| Names in a folder, homes of a category | files in that folder, or with that category | exempt files and the file being judged |

Each bullet level has its own habit, so a correct ○ on level 2 is not compared with the ● of level 1.

**Which files a file is compared with:**

1. **Its folder,** if the other files of its type there have a clear habit (`min_folder_files`, `folder_share`). If the folder has another habit than the rest of the Drive, a file that follows either of them is not reported.
2. **All files of its type,** if there are `min_files` of them, or `min_folder_files` that all do the same.
3. **All Google files,** if there are fewer than `min_files` of its type. That takes a clear habit of the whole Drive (`folder_share`), and at least two files of its own type, most of which share it. Documents say nothing about what only a spreadsheet can have.

Something that at least two and half of the other files in its folder also do is never reported. The file itself is in none of these counts, so it can't be the evidence for its own habit.

**"Its folder" is where the files are now.** The baseline keeps what was seen in each file, and its name, as they were when you recorded it. Files move and folders get other names after that, so the places come from the file list that each run asks Google for. A file on your computer, checked without a sign-in, is compared by the places of the last scan.

Every finding shows both numbers, and says which files they are about: "39 of 40 comparable Google Docs (98%) mainly use hyphen; 1 uses em dash".

## When it speaks

| Setting | Default | Meaning |
|---|---|---|
| `min_files` | 10 | Fewer comparable files are "not enough to judge". |
| `norm_share` | 0.6 | A norm needs at least this share of the files. |
| `rare_share` | 0.1 | A value is unusual if no more than this share of the files uses it. |
| `min_folder_files` | 5 | The minimum for one folder or one category of names, and for all files of a type if every one does the same. |
| `folder_share` | 0.8 | The habit of a folder, the home of a category, or a habit of the whole Drive needs this share. |
| `learn_since` |  | A date such as 2024-01-01. Files last changed before it are checked but not learned from, so an old habit does not outvote the present one. |

These are conventions, chosen to be cautious. They are not significance tests, and there is no error rate behind them. [The benchmark](validation.md) shows what they catch and miss.

**Weaker signs.** `drivenorm check --hints` also lists what a few more files do than `rare_share` allows: as many more as chance could add to a tenth (one standard deviation), and always less than a third. They are in a list of their own. They are no findings, count as none, leave the check at "too common to report", and `review` never proposes them.

## What it stays silent about, and how it tells you

- **Too few files, or no clear habit:** listed as "not judged", for all files together in every kind of report, and for each file in `--json`.
- **Different, but too common to be unusual:** a mistake in 15% of your files is a habit by this method. It is in no finding, so these are listed as "too common to report". To make it count, write a rule.
- **Your rule forbids what most files do:** then the baseline is no measure for the other values, and they are "not judged".
- **Not read, or read in part:** listed per file, and the report is marked INCOMPLETE if a file was not read at all.

So "no findings" means that nothing unusual was found among the checked features. It does not mean that the file is correct.

## What is checked

| Kind | Checks |
|---|---|
| Characters | `dash`, `quotes`, `arrow`, `box symbol`, `hidden character`, `placeholder` |
| Look | `font`, `font of empty cells`, `body text size`, `text size`, `line spacing`, `row height`, `narrow column`, `bullet`, `typed bullet`, `separator`, `heading without text`, `long heading` (over 200 characters) |
| Color | `text color`, `highlight color`, `cell color`, `conditional formatting color`, `link color`, `link without underline`, `bullet color`, `unresolved color` |
| Spreadsheets | `error cell`, `yes/no text`, `unused grid`, `import note`, `import comment` |
| Names and places | `name style`, `name separator`, `name numbering`, `dash in name`, `name extension`, `name marker`, `name spacing`, `tab name`, `several tab names`, `location`, `duplicate name`, `file format` |

`drivenorm features` explains each one, and [the overview of what is covered](requirements.md) says what each can't see. `several tab names` is only judged by a rule, because the tabs of a document differ on purpose. Colors are compared as "in Google's color picker" or "custom", because each file may use another color on purpose.

A hyphen counts as a dash only where it does a dash's work: between spaces, or in a range such as 3-5. "Well-known", 2026-01-31, 555-0100 and -5 do not count.

## What became of each check

"No finding" can mean several things, so every report says for each file and each check which one it is:

| | Means |
|---|---|
| complies | It was looked at, and it is fine by your rule or like most of your files |
| differs | It has a finding |
| differs, but too common to report | Not like most files, but more than 10% do it |
| not enough evidence | There is something to judge, but too few files or no clear habit to judge it by |
| read in part | Nothing was found in what was read, and there was more |
| nothing to check | The file has none, such as no bullets |
| not for this type | Such as bullets in a spreadsheet |
| exempt, not checked | By your rules, or because the file could not be read |

Each file has a summary of these. Only "fully checked, no differences" means that nothing was left open.

## Exemptions

A path is text, and two folders can have the same one. `path = "id:1AbC..."`, with the ID from the folder's link, means one folder or file, whatever it is called and wherever it is. It comes before every rule with a path in words. If a path in your rules fits several folders of one name, the report says so and gives their IDs.

A name with a `/` in it looks like a folder in a path. Use the ID there too.

```toml
[[exempt]]
path = "Handouts/*"                       # off for every check, and left out of the baseline

[[exempt]]
path = "Letters/*"
features = ["font", "location"]           # only these are off
```

`*` matches anything, subfolders included, and `Handouts` alone means the whole folder. If a path or name in your rules fits no file, the report says so. A file that is exempt from everything has no findings of any kind, not even about its name, place or duplicates. It is listed as "exempt", so it does not vanish. Any check in the table above can be exempted by name.

## Formats and limits

| | Read | Not read |
|---|---|---|
| Google Docs, Word | text, tables, headers and footers in use, footnotes, all tabs; in Word also text boxes, content controls and tracked insertions | comments, pictures, drawings, charts, equations, suggested changes in Google Docs |
| Google Sheets, Excel | values as shown, looks, notes, conditional colors; the first 5,000 rows per tab and 2,000,000 cells per Google file | charts, pivot settings, rows beyond the limit (this is reported) |
| Google Slides, PowerPoint | text, tables, groups, speaker notes (characters only) | pictures, charts, SmartArt and equations (reported in PowerPoint). Text size and spacing are not judged: they differ per slide on purpose |

- The old formats `.doc`, `.xls` and `.ppt`, PDFs and photos are counted as "other types", not checked.
- An Excel file keeps the last calculated values. A formula that was never calculated has none, so an error in it is not seen. The report counts such formulas.
- Office colors that come from a theme are skipped. In Google files they are looked up in the file's theme.
- Office files over 50 MB, or that unpack to more than 300 MB, 40 MB of XML or 20,000 parts, are refused, and reported as unreadable.
- **Only files that belong to you and are in your own My Drive are looked at.** Left out are files of other people, also if they are shared with you, shared drives, your files in a folder of someone else, files whose folder cannot be found, the trash, and shortcuts to any of these. A scan says how many of yours were left out. Your own files that you share with others are looked at. There is no option to change this.
- A plain number in a name ("Report 12", "Boeing 737") is not taken for the number of a series, unless a rule for that file names this way of numbering.
