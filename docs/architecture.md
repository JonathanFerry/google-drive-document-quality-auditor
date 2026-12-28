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
| `publish.py` | Write the report | touch a file it did not make |
| `normalize/` | Propose, review and apply changes | change anything that was not approved |

[Inside `normalize/`](#changing-files)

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

Facts are reused only if all of these are the same: the file's modification time, its path, the folders it is in, the extraction version, and for spreadsheets the row limit. The current code has extraction version 7.

## The baseline

- It is a copy, made when you record it. Later scans add nothing to it and change nothing in it, so "normal" does not drift.
- **A file that leaves your own My Drive is taken out**, with everything that was counted in it. Before each use the program lists your files. A baseline file that is not in the list is asked for by its ID, and goes only if the answer is certain: Google does not know it, you may not open it, it is in the trash, it has another owner, or its folders lead elsewhere. A list that Google calls incomplete, an error or a missing answer stops the run and changes nothing. The other files stay as they are, and nothing is learned again.
- **A file that moves counts where it is now.** Its facts stay as they were learned, and so does the ID of the baseline. Which folder it speaks for, and which exemptions hold for it, comes from the same file list. That a file of the baseline was ever seen in another place is noted for good. From then on approvals are always judged again before they are carried out, also if the file is back by then.
- It is replaced in one database transaction: all of it or, after a crash, none of it.
- Its ID is a hash of its contents. The same files give the same ID. When files are taken out, the ID is worked out again, and reports also name the ID it was recorded with and how many files went.
- A report reads the ID, the number of files and the contents in one step, after the scope was looked up, and checks that they fit together. If the database was changed in another way, it stops.
- It is recorded only from a scan that read every file. `--allow-incomplete` accepts the gaps, and every report then names them. It happens while other scans are locked out.
- A baseline from another extraction version is refused, because its counts mean something else.
- Rules and exemptions are applied when it is used. Changing them needs no new scan.
- A Word, Excel or PowerPoint file that `apply` converted keeps counting, under the ID of its Google file.
- Reports made by this tool are never part of it: each carries a mark, and the store remembers their IDs.

Each Google account has its own database, named by a hash of the account's ID, and the database checks who it belongs to. A database that version 0.2.0 made is taken over. Your rules are shared by all accounts on the computer, because they are yours, not the Drive's.

## The record of an audit

Every output shows the same record. `--json` writes all of it:

| Field | Purpose |
|---|---|
| `report_id` | Hash of everything below except times. The same input gives the same ID. |
| `created`, `scope`, `result` | When, what, and the outcome in one line |
| `run_finished`, `every_file_checked`, `all_files_read_in_full` | Three different things. A run can finish without checking every file, and check every file without reading all of each |
| `drivenorm_version`, `extraction_version`, `schema` | Which program, and how it reads |
| `baseline` | ID, time, number of files, files it misses, files taken out since and the ID before that |
| `ruleset` | Hash of the rules, their number, all settings, and paths in rules that fit no file, or several folders of one name |
| `coverage` | How many files have which status, how many are of which other type, and for each file what became of each check |
| `not_judged`, `too_common_to_report`, `limits` | What the findings do not cover, in all. Each file also has its own list |
| `files` | Per file: ID, status, reason, modification time, scan time |
| `findings` | Per finding: `finding_id`, file ID, level, basis, value, evidence, place, example |
| `hints` | Only with `--hints`: weaker signs, which are no findings |

A `finding_id` stays the same for as long as the file has the same deviation, even when the numbers around it change. Two reports can be compared by it.

## A report in Google Sheets

Two tabs can be seen, FINDINGS and FILES, in the words of the review Sheet. The name of a file opens the file, and the location opens the place in it, with the same links as in the review Sheet. The readers note these links next to the first example of each value. They are no part of a baseline. The hidden tabs hold the same rows with every ID, count and time.

Making one takes several requests, and any reply can get lost.

1. **Look first.** The file carries the report ID as a property. If a finished report with this ID exists and every cell is as it was written, its link is returned. The times in it stay those of the first run, and are the only cells left out of the comparison. If someone edited it, it is left alone and a new one is made.
2. **Create once.** After an unclear error the Drive is searched for the ID before anything is made again.
3. **Unfinished until proven.** Its name starts with "INCOMPLETE" until every cell is written and read back. The comparison is exact. Google's answer differs from what was sent in one way only: it leaves out empty cells at the end of a row and empty rows at the end of a tab. That was checked on a real report of 26,717 cells.
4. **Finish later.** The same check finds an unfinished report and completes it.

**What cannot be promised:** that there is never a second report. Google has no way to say "make this file only once". One computer saves one report at a time. But if Google makes the file and does not list it within 12 seconds, or if two computers save the same report at the same moment, there can be two. An unfinished one keeps its name.

## Changing files

[What it does, seen from outside](normalization.md)

| Part of `normalize/` | Job | Must not |
|---|---|---|
| `words.py` | What a text or a name becomes | guess: no single right answer means none |
| `models.py`, `book.py` | One file: where a value is, what the file will hold after an edit, which requests make it | contact Google |
| `proposal.py` | One change with its ID | |
| `plan.py` | From findings to proposals | change anything |
| `ledger.py` | Proposals, decisions, outcomes and rejections on this computer | |
| `review.py` | The Sheet: write it, read decisions, remove it | take anything but a decision from it |
| `google.py` | All requests that change a person's files | decide |
| `office.py` | May this Office file be converted, and did it work? | |
| `apply.py` | The order of steps, and what to do when one fails | refresh the baseline |

**Three fingerprints hold it together.** A model gives a file's content as a hash: text, looks, structure, formulas. Expiring picture links and positions are left out. A proposal carries the fingerprint of the file it was made for. Before writing, the model works out the fingerprint the file will have after exactly these edits, and that is saved. After writing, the file is read and has to match it.

So after a crash there are three cases. The file has the first fingerprint: nothing happened, do it. It has the second: it was done, note it. It has another one: someone else was there, stop.

**Own changes move the others along.** If two of five changes in a file are approved today, the other three stay valid. Their positions are shifted, and their fingerprint becomes that of the new state. Only the tool's own verified edits do that.

**Which files may be touched** is decided in one place, `Drive.why_outside`: the file belongs to the account, and its folders lead to the top of that account's My Drive. The scan, links, the review and `apply` all ask it. The listing of the whole Drive uses the folders that came with it. Everything after that looks up each folder anew, because it can have moved since. A file waits in a queue until it is read, so it is asked for once more right before each request for its contents, and also before a new attempt. If it left, it is not read, and what was learned from it goes. If Google gives no clear answer, it is not read either, but not forgotten. `apply` asks again right before every attempt of every request: an edit, a new name, a move (also for the folder it goes to), each step of a conversion, the trash, and bringing an Office file back. That a file carries this program's mark is not enough. The review Sheet and reports are recognized by their mark and their ID, but they are only read, written to or moved to the trash while they are in your own My Drive. `Drive.own_sheet` looks that up right before every request for one of them, and before every new attempt. [What a check right before cannot rule out](normalization.md#limits)

**If files leave the baseline while a review is open,** the approvals that rested on them are looked at again. If a change no longer follows from the files that are left, its approval is withdrawn and the row says why. The others stay valid.

**What a formula may give** is worked out before writing. If the approved text is all that a formula passes on, its new result is known, and it has to be exactly that. Every other result has to stay exactly as it was. A formula whose result cannot be foretold and changes means "not verified".

**Conversion** has these saved states: staged (discard and start over), verified (go on), trashing, finished. The Office file is trashed only after the second, and the new file is compared once more right before. The IDs of both files are recorded from the start. If a conversion is dropped, they stay in the history.

**Failed or not verified.** An error before anything was sent, or a refusal by Google, is "failed": the file is as it was. If a request may have arrived, the file is read. If it matches neither the state before nor the one that was foretold, the outcome is "not verified", and nothing is tried again by itself.

**The review Sheet** shows FINDINGS and FILES. A hidden column holds the ID of each row, and a hidden tab the ID of the review. Everything else (revisions, fingerprints, edits, history) is only in the ledger on the computer. When decisions are read, each row has to say what the ledger says, apart from the status in front of a fix.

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
- **Checking cannot change files.** Google itself enforces this. The permission to change them is a second sign-in that only `apply` uses.
- **Decide in a Sheet, act from the command line.** A Sheet is a good place to go through many rows. But a slip of the hand in a cell must not change a file, so a second, separate step does that.
- **Convert only what is known to be harmless.** Google does not document what a conversion drops. A list of dangers would always miss one, so there is a list of what is allowed.
- **Spreadsheets are read slowly.** Google allows 60 reads a minute, so they have a queue of their own. A Drive with 300 spreadsheets takes about a quarter of an hour the first time.
