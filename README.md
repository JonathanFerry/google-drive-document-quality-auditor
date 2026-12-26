# drive-normalizer

A command-line tool that learns what is normal in *your* Google Drive, then
reports the files that differ. It changes nothing.

It answers questions like these:

- A friend sent a Word file. What would make it look out of place in my Drive?
- I cleaned up hundreds of documents by hand. Which ones did I miss?

```text
Packing List: Trip Fjord.docx
  [review] file format: Word
      why: Your Drive has no other Word files and 40 Google Docs
      do: Convert it to a Google Doc
  [review] dash: em dash (once)
      why: 98% of your other 40 Google Docs mainly use hyphen; 2% use em dash
      where: paragraph 1  “The trail is closed—take the bridge instead.”
      do: Use hyphen, unless this is deliberate
  [review] location: not in your Drive yet
      why: 8 of your 9 other 'Packing List: …' files are in Trips/Packing
      do: Put it in Trips/Packing
```

That is part of `drivenorm demo`, which runs offline on made-up files.

Jonathan Ferry designed, directed and verified this project.
[Claude Code](https://claude.com/claude-code) (Anthropic's Claude) wrote most
of the code as his co-author.

## Two ways to say what is normal

**1. Your Drive says it.** The first run records a baseline: the fonts, dashes,
quotes, bullets, colors, row heights and spacing you use, how you name files,
and which folders they live in. No style is built in. In a Drive full of em
dashes, the odd one out is the hyphen.

**2. You say it.** Write your rules in plain words, one per line:

```text
Use Georgia in Docs
Replace em dash with -
Files named "Invoice: *" belong in "Records/Invoices"
```

`drivenorm rules my-rules.txt` shows what each line became and lists any it did
not understand. `--save` starts using them. This is pattern matching on your
own computer, not an AI model. For full control, write the
[rules file](examples/rules.toml) yourself.

Your rules outrank the baseline, so a mistake that most of your files share can
still be reported.

## Use

Needs Python 3.11+.

```bash
pip install .
drivenorm demo                      # no account needed
```

For your own Drive, make an OAuth client of the type "Desktop app" in a
[Google Cloud project](https://console.cloud.google.com/apis/credentials) with
the Drive, Docs, Sheets and Slides APIs turned on, and download its file. Then:

```bash
drivenorm login client_secret.json
drivenorm learn                     # record the baseline
drivenorm check --all --sheet       # check everything; report in a new Google Sheet
drivenorm check LINK                # check one file in Drive
drivenorm check ~/Downloads/a.docx  # check a file before you upload it
```

| Command | What it does |
|---|---|
| `learn` | Records the baseline. `--refresh` replaces it after a cleanup. |
| `baseline` | Shows what counts as normal, in plain words. |
| `rules FILE` | Turns your list into rules. `--save` uses them. |
| `check` | Reports differences for a link, a file, `--folder PATH` or `--all`. |
| `features` | Lists everything that is checked. |

## How it decides

- **It counts files, not characters,** so one long document cannot set the norm.
- **A file is never its own evidence.** It is left out while it is judged.
- **A difference needs a clear norm:** at least 10 files to compare with, one
  habit in 60% of them, and the odd value in no more than 10%. Otherwise it
  says "not enough to judge" or nothing. You can change these numbers.
- **The baseline stays put** until you refresh it, so new files do not slowly
  shift what counts as normal.
- **Office files never set the norm.** They are what gets compared.

## Safety and privacy

- It asks Google for two permissions: to read your files, and to manage files
  *it made* (the report). Google does not let it change any other file.
- The sign-in, baseline and rules stay in `~/.config/drivenorm`, readable only
  by you. They hold file names and short snippets, so do not share them.
- Nothing is sent anywhere except to Google.

## Limits

- It reads Google Docs, Sheets and Slides, and `.docx`, `.xlsx` and `.pptx`.
- In slides it does not check text size or line spacing, which differ from slide
  to slide on purpose, or text inside pictures.
- It reports; it does not fix. Fixing is the next step.
- It reads the first 5,000 rows of each tab (`--max-rows`) and says when it
  stopped early.
- "Different" is not "wrong". Handouts and forms often differ on purpose, and
  you can [exempt](examples/rules.toml) them.
- Only files you own are read, not ones shared with you.

## Develop

```bash
pip install -e ".[dev]"
pytest && ruff check .
```

Licensed under [Apache-2.0](LICENSE).
