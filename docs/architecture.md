# Architecture

```mermaid
flowchart LR
    G[Google Drive<br>read-only] --> D[drive.py<br>list and fetch]
    O[Office files on<br>this computer] --> R
    D --> R[readers/<br>one per format]
    R --> F[FileFacts<br>counts and examples]
    F --> S[(store.py<br>scan and baseline)]
    S --> B[baseline.py<br>what is normal]
    U[Your rules] --> C
    B --> C[compare.py<br>findings]
    F --> C
    C --> A[audit.py<br>the record]
    A --> T[Text, CSV, JSON]
    A --> P[publish.py<br>new Google Sheet]
```

| Part | Job | Must not |
|---|---|---|
| `drive.py` | Sign in, list, fetch, try again | write to Google |
| `readers/` | Turn one file into counts | judge |
| `store.py` | Keep the scan and the baseline | hand out stale facts |
| `baseline.py` | Work out norms, with their numbers | say what is wrong |
| `rules.py`, `wishes.py` | Check and translate the person's rules | guess |
| `compare.py` | Turn facts, norms and rules into findings | read files |
| `audit.py` | Hold the one record that all reports show | |
| `publish.py` | The only module that writes to Google | touch a file it did not make |

There is no AI model in the program. The same input gives the same output.

## A file's status

```mermaid
stateDiagram-v2
    [*] --> unreadable: listed, not read yet
    unreadable --> complete: read
    unreadable --> partial: read up to a limit
    complete --> stale: changed, moved, or other settings
    partial --> stale: changed, moved, or other settings
    stale --> complete: read again
    stale --> partial: read again
```

**The facts are dropped the moment a file becomes stale**, in the same transaction that takes over the new file list. If reading it again then fails, the report says "not checked". It cannot show the old findings as if they were current.

Facts are reused only if all of these are the same: the file's modification time, its path, the extraction version, and for spreadsheets the row limit. The current code has extraction version 3.

## The baseline

- It is a copy, made when you record it. Later scans do not move it, so "normal" does not drift.
- It is replaced in one database transaction: all of it or, after a crash, none of it.
- Its ID is a hash of its contents. The same files give the same ID.
- It is recorded only from a scan that read every file. `--allow-incomplete` accepts the gaps, and every report then names them. It happens while other scans are locked out.
- A baseline from another extraction version is refused, because its counts mean something else.
- Rules and exemptions are applied when it is used. Changing them needs no new scan.
- Reports made by this tool are never part of it: each carries a mark, and the store remembers their IDs.

Each Google account has its own database, named by a hash of the account's ID, and the database checks who it belongs to. Your rules are shared by all accounts on the computer, because they are yours, not the Drive's.

## The record of an audit

Every output shows the same record. `--json` writes all of it:

| Field | Purpose |
|---|---|
| `report_id` | Hash of everything below except times. The same input gives the same ID. |
| `created`, `scope`, `complete` | When, what, and whether every file was read |
| `drivenorm_version`, `extraction_version`, `schema` | Which program, and how it reads |
| `baseline` | ID, time, number of files, files it misses |
| `ruleset` | Hash of the rules, their number, all settings, and paths in rules that fit no file |
| `coverage` | How many files are complete, partial, stale, unreadable, exempt, or of another type |
| `not_judged`, `too_common_to_report`, `limits` | What the findings do not cover, in all. Each file also has its own list |
| `files` | Per file: ID, status, reason, modification time, scan time |
| `findings` | Per finding: `finding_id`, file ID, level, basis, value, evidence, place, example |

A `finding_id` stays the same for as long as the file has the same deviation, even when the numbers around it change. Two reports can be compared by it.

## A report in Google Sheets

Making one takes several requests, and any reply can get lost.

1. **Look first.** The file carries the report ID as a property. If a finished report with this ID exists and its findings are unchanged, its link is returned. If someone edited it, it is left alone and a new one is made.
2. **Create once.** After an unclear error the Drive is searched for the ID before anything is made again.
3. **Unfinished until proven.** Its name starts with "INCOMPLETE" until every cell is written and read back.
4. **Finish later.** The same check finds an unfinished report and completes it.

What remains: if Google makes the file but does not list it within 12 seconds, a second one is made. The unfinished one keeps its name.

## Errors from Google

| Answer | What happens |
|---|---|
| Too many requests | Waits as long as Google asks, or longer each time, up to 10 tries. Then the run stops and can be continued. |
| Server error (500 to 504) | 5 tries. Then this file is "not checked". |
| Lost connection | 7 tries. Then the run stops and can be continued. |
| Sign-in refused, API off, storage full | Stops at once and says what to do. |
| No permission, not found | This file is "not checked". No second try. |

## Decisions

- **One vote per file, simple shares.** A person can check "39 of 40" by hand. A model that nobody can check would fit this job badly.
- **SQLite.** It comes with Python and has transactions. That is all this needs.
- **It reports and does not repair.** Google itself enforces this: the tool never asks for the permission to change your files.
- **Spreadsheets are read slowly.** Google allows 60 reads a minute, so they have a queue of their own. A Drive with 300 spreadsheets takes about a quarter of an hour the first time.
