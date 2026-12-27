# Security and privacy

## Google permissions

| Permission | Allows | Used for |
|---|---|---|
| `drive.readonly` | seeing all your files | reading them |
| `drive.file` | managing files *made by this tool* | the report |

Neither lets the program change, move, share or delete any other file. Google enforces that, whatever the code does. A saved sign-in with other permissions is refused, and a test checks that only `publish.py` contains requests that write.

"Seeing all your files" is a lot. `drive.file` alone would not do, because it hides every file that this tool did not make.

## What leaves your computer

Nothing, except the requests to Google that read your files, and the report if you ask for `--sheet`. There is no AI service, no telemetry and no update check.

## What is kept on your computer

In `~/.config/drivenorm` (or `DRIVENORM_HOME`):

| File | Holds |
|---|---|
| `token.json` | your sign-in, and a hash of your account's ID |
| `rules.toml` and dated copies | your rules |
| `accounts/<hash>/drive.sqlite` | file names, paths, counts, and snippets of up to 80 characters |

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
| Text that a spreadsheet program would run as a formula | Marked as text in CSV, written as plain values in Sheets |
| File names with codes that control the terminal or reverse the text | Shown as codes |
| Office macros, links and pictures | Never run or loaded from the network |

An Office file is still opened by python-docx, openpyxl or python-pptx, in the same process as your sign-in. This is not a sandbox.

## Dependencies

CI checks them against the public vulnerability list, and `constraints.txt` fixes the exact versions it uses. There is one exception: CVE-2026-137940 in Pillow, a picture library that python-pptx and openpyxl bring along. It is in `ImageMath`, which neither they nor this tool use, and no fixed Pillow has been released (checked on 27 December 2026). The exception ends by itself: CI fails as soon as a fixed version exists.

## This repository

It holds made-up data only. `scripts/leak_guard.py` refuses sign-ins, email addresses, links to Google files, scans and documents. CI runs it over every version of every file.

## Not for

This is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11, clinical or diagnostic work), and nothing here claims that it has. Its reports are aids for a person who decides, not a release criterion.

## Reporting a problem

Please use [GitHub's private vulnerability report](https://github.com/JonathanFerry/google-drive-document-quality-auditor/security/advisories/new), and do not include real documents.
