# Security and privacy

## Google permissions

| Permission | Allows | Used for |
|---|---|---|
| `drive.readonly` | seeing all your files | reading them |
| `drive.file` | managing files *made by this tool* | the report |

Neither lets the program change, move, share or delete any other file. Google enforces that, whatever the code does. A saved sign-in with other permissions is refused.

**Changing files needs a second sign-in**, which you give only if you want `apply`:

| Permission | Allows | Used for |
|---|---|---|
| `drive` | seeing, changing and deleting all your files | the changes you approved |

Google has no smaller permission that can edit a file this tool did not make. So the limits are in the program: this sign-in is kept in a file of its own, only `apply` opens it, and only once an approved change has to be made. It must belong to the same account. All requests that change your files are in one module, `google.py`, and none of them deletes: files go to the trash at most. Tests check each of these. `drivenorm logout-write` removes it.

The permission would also reach files that others share with you. The program leaves those alone: a file has to belong to you and be in your own My Drive, and that is looked up again right before a file is read, and before each change.

"Seeing all your files" is a lot. `drive.file` alone would not do, because it hides every file that this tool did not make.

## What leaves your computer

Nothing, except the requests to Google that read your files, the report if you ask for `--sheet`, and the review Sheet and the changes you approve. There is no AI service, no telemetry and no update check.

## What is kept on your computer

In `~/.config/drivenorm` (or `DRIVENORM_HOME`):

| File | Holds |
|---|---|
| `token.json` | your sign-in, and a hash of your account's ID |
| `write-token.json` | the second sign-in, if you gave it |
| `rules.toml` and dated copies | your rules |
| `accounts/<hash>/drive.sqlite` | file names, paths, counts, and snippets of up to 80 characters |
| `accounts/<hash>/changes.sqlite` | proposals and decisions with the text they are about, until the review is finished. After that, file names, kinds of change, outcomes and your rejections |

These, and saved CSV and JSON reports, are readable only by your user on macOS and Linux. On Windows they get the permissions of the folder they are in. **They are not encrypted.** Reports contain file names and snippets too: treat them like the documents.

Files are replaced in one step, so a crash leaves the old one or the new one.

## Untrusted files

A document from someone else can be hostile. What is done about it, each with a test:

| Risk | Measure |
|---|---|
| A small file that unpacks to a huge one | Refused above 300 MB, 40 MB of XML or 20,000 parts, before unpacking. At the limit, a spreadsheet takes about 1.4 GB of memory |
| XML that multiplies itself or reads other files | Such entities are not expanded |
| One cell at the far corner of a sheet | Only cells that exist are visited |
| A huge answer from Google | Cut off at 200 MB; the file is "not checked" |
| Someone edits the review Sheet | Only decisions are taken from it, and only from rows that are otherwise as they were written. What a change does comes from your computer |
| Text that a spreadsheet program would run as a formula | Marked as text in CSV, written as plain values in Sheets |
| File names with codes that control the terminal or reverse the text | Shown as codes |
| Office macros, links and pictures | Never run or loaded from the network |

An Office file is still opened by python-docx, openpyxl or python-pptx, in the same process as your sign-in. This is not a sandbox.

## Dependencies

CI checks them against the public vulnerability list, and `constraints.txt` fixes the exact versions it uses. There is one exception: CVE-2026-137940 in Pillow, a picture library that python-pptx and openpyxl bring along. It is in `ImageMath`, which neither they nor this tool use, and no fixed Pillow has been released (checked on 27 December 2026). The exception ends by itself: CI fails as soon as a fixed version exists.

## This repository

It holds made-up data only. Three things keep it so:

1. **The program saves outside.** Sign-ins, rules, scans and the baseline go to `~/.config/drivenorm`, and saving anything inside a git repository is refused.
2. **Git leaves data files out.** `.gitignore` leaves out every JSON, CSV, text, TOML, Office and database file, whatever its name, except the made-up ones.
3. **`scripts/leak_guard.py` checks the rest.** It lets through only the kinds of file that belong here, each in its place. In them it looks for sign-ins, email addresses, home folders, links to Google files and folders, their IDs, and data that only a report or a scan has. It also opens the made-up Office files and looks at who made them. It checks what git would commit and what is on the disk. CI runs it over every version of every file, also deleted ones, and over commits, branches and tags.

On the owner's computer it can also look for the names of real files and folders:

```bash
python scripts/leak_guard.py --words-from-scan  # writes ~/.config/drivenorm/private-words.txt
python scripts/leak_guard.py --history
```

That list never leaves the computer, so CI runs without it. The guard says in which line a problem is and of what kind, but not what it found.

**What it can't find:** private text that is not on the list, names of fewer than 8 characters or of one word, a name that was reworded, and text inside pictures. It is a net under careful work, not a proof.

## Not for

This is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11, clinical or diagnostic work), and nothing here claims that it has. Its reports are aids for a person who decides, not a release criterion.

## Reporting a problem

Please use [GitHub's private vulnerability report](https://github.com/JonathanFerry/google-drive-document-quality-auditor/security/advisories/new), and do not include real documents.
