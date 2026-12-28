# Usage

## Set up Google access (once, about 10 minutes)

1. In a [Google Cloud project](https://console.cloud.google.com/apis/credentials) of your own, turn on the Drive, Docs, Sheets and Slides APIs.
2. Make an OAuth client of the type "Desktop app" and download its file.
3. Run `drivenorm login CLIENT_FILE`, and tick both boxes on Google's page.

[What the two permissions allow](security.md#google-permissions). They are enough for everything except `apply`.

## Commands

| Command | What it does |
|---|---|
| `login CLIENT_FILE` | Signs in to Google. |
| `learn` | Reads your Drive and records the baseline. If a file could not be read, nothing is recorded, unless you add `--allow-incomplete`. |
| `learn --refresh` | Replaces the baseline, for example after a cleanup. With unread files the old one stays, in the same way. |
| `baseline` | Shows what counts as normal, in plain words. Asks Google first which of its files are still in your own My Drive. |
| `rules FILE` | Shows what your list, or a `.toml` rules file, means. |
| `rules FILE --save` | Uses those rules from now on. The earlier ones are kept as a dated copy, and their settings and exemptions stay in force. If a line was not understood, nothing is saved unless you add `--accept-partial`. |
| `features` | Lists everything that is checked. |
| `check TARGET...` | Checks Drive links, or `.docx`, `.xlsx` and `.pptx` files on this computer. |
| `check --folder PATH` | Checks one folder and its subfolders. |
| `check --all` | Checks every file that belongs to you and is in your own My Drive. |
| `review TARGET...` | Proposes changes in a temporary Google Sheet. Also `--folder PATH`, `--all` and `--rules-only`. [The whole way](normalization.md) |
| `review --renew` | Proposes anew what is out of date, failed or in conflict. |
| `review --give-up` | Drops the open review and its Sheet. |
| `preview` | Shows what `apply` would do with your decisions. Changes nothing. |
| `login CLIENT_FILE --write` | Allows `apply` to change files. A sign-in of its own, needed once. |
| `apply --confirm CODE` | Makes the changes you approved. The code comes from `preview`. |
| `logout-write` | Removes that permission from this computer. |
| `rejections` | Lists what you rejected. `--allow ID` or `--allow-all` lets it be proposed again. |
| `history` | Lists what was changed, and how to take it back. |
| `demo` | Shows a report on made-up files. Needs no account. |

`--csv` and `--json` never replace an existing file, so your notes in an earlier report are safe. They are not saved inside a git repository, where they could be committed by mistake. The same goes for `DRIVENORM_HOME`.

While you are signed in, checking a file on your computer also needs the network: the baseline may only hold files that are still yours.

Options of `check`:

| Option | What it does |
|---|---|
| `--csv FILE` | For a spreadsheet program. The first column tells the rows apart: "run" (what was checked, with which result), findings, and "coverage" (how far each file was checked). |
| `--json FILE` | The full record, for another program. [What is in it](architecture.md#the-record-of-an-audit) |
| `--hints` | Also lists weaker signs, apart from the findings: things that a few more files do than `rare_share` allows. They appear only here and in `--json` under `hints`, count as no finding, and are never proposed by `review`. [When it speaks](method.md#when-it-speaks) |
| `--sheet` | A new Google Sheet to read: FINDINGS (file, issue, location, why flagged, suggested fix) and FILES (file, findings, checked). Nothing is decided in it; for that there is `review`. The full record is in the hidden tabs Findings details, Files details, Coverage and About. |
| `--max-rows N` | Reads the first N rows of each spreadsheet tab (default 5000). Also for `learn`, `review`, `preview` and `apply`: use the same number for one review. |

The first `check` without a baseline records one.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done, and every file was read. Findings do not change the code. |
| 1 | Done, but incomplete: a file could not be read, a line was not understood, or something in a review is still open. |
| 2 | Something for you to put right. The message says what. |
| 3 | An unexpected answer from Google. |
| 130 | Stopped with Ctrl-C. |

## Rules in your own words

One rule per line, in a text file ([example](../examples/my-rules.txt)):

```text
Use Georgia in Docs
Replace em dash with -
Files named "Invoice: *" belong in "Records/Invoices"
```

This is pattern matching on your own computer, not an AI model. A line has to start with a word such as Use, Replace, Remove or Change, give one instruction, and hold only words the program knows. Anything else, such as a limit ("unless", "except", "in headings"), is listed as not understood and never used. Always run it without `--save` first and read what each line became.

If you say what to use instead, that is what `review` proposes: `Replace -> with →`. In a rules file it is the line `use = "→"`. A color without one gets the nearest color that your rules allow.

For settings, exemptions and rules for one folder, write the [rules file](../examples/rules.toml) yourself. `drivenorm rules FILE.toml` checks it.

## When something goes wrong

- **Interrupted, offline or over Google's limits:** run the same command again. Files that were read are not read again.
- **A report in Drive is called "INCOMPLETE - ...":** it was cut off. Run the same check again; if your files did not change in between, it finishes that report, and otherwise it makes a new one. You can delete the unfinished one.
- **`apply` was cut off:** run `preview` and `apply` again. What was sent is looked at first, and nothing is done twice.
- **A file is called "CONVERTING - ...":** a conversion was cut off. Run `preview` and `apply` again. The Office file is still there.
- **"Your baseline was recorded by another version":** run `drivenorm learn --refresh`.
- **"... is approved, but it rested on files or rules that have changed ...":** the habit or the rule behind the approval does not hold there any more. Nothing is changed. `drivenorm review --renew` proposes what follows now. The reasons in the review Sheet are those of the day it was made.
- **"... files of your baseline are no longer in your own My Drive":** they were moved out, given away, trashed or deleted, and stopped counting. Nothing else in the baseline changed. `drivenorm learn --refresh` records a new one, if you want the files that came since to count.
- **"... is inside the git repository":** choose a place outside it, or set `DRIVENORM_HOME` to one.
- **"The file is damaged or in use":** the message names the file. Move it away and run `drivenorm learn`. Only the scan is lost, and your rules are in another file. But `changes.sqlite` holds your decisions and rejections: put back a copy from a backup if you can.
- **To start over or to remove everything:** delete `~/.config/drivenorm`, and remove the access under "Third-party apps" in your Google account.
