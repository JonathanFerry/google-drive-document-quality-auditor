# drive-normalizer

[![tests](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml/badge.svg)](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml)

Hundreds of documents, one house style, and a few files that don't follow it. Which ones, and how do you know?

This command-line tool audits a collection of Google and Office files. It learns the conventions the files already follow, takes any written rules you have, and reports each file that deviates, with the numbers behind the claim. Checking never changes a file. If you want, it also proposes corrections, and makes exactly those you approve.

```text
Packing List: Trip Fjord.docx
  [review] file format: Word
      why: Your baseline has no other Word files and 40 Google Docs
      do: Consider converting it to a Google Doc
  [review] dash: em dash (once)
      why: 39 of 40 comparable Google Docs (98%) mainly use hyphen; 1 uses em dash
      where: paragraph 1  “The trail is closed—take the bridge instead.”
      do: Use hyphen, unless this is deliberate
```

It works like statistical quality control, applied to documents: measure the population, set limits, flag what falls outside, and keep "unusual" apart from "breaks a requirement". There is no AI model in it.

```mermaid
flowchart LR
    D[Google Drive<br>read-only] --> F[Facts per file:<br>fonts, dashes, names ...]
    O[Office files] --> F
    F --> B[Baseline:<br>what most files do]
    B --> C{Compare}
    F --> C
    R[Your rules] --> C
    C -->|breaks a rule| X[to fix]
    C -->|unusual| Y[to review]
    C -->|could not be judged| Z[listed as such]
    X --> P[Proposed changes<br>in a temporary Sheet]
    Y --> P
    P --> H{{You approve<br>or reject}}
    H -->|approved, and you<br>run apply| W[Changed in place,<br>read again, compared]
```

Jonathan Ferry designed, directed and verified this project. [Claude Code](https://claude.com/claude-code) (Anthropic's Claude) wrote most of the code as co-author.

## Try it offline

No Google account needed. Python 3.11 or newer:

```bash
git clone https://github.com/JonathanFerry/google-drive-document-quality-auditor.git && cd google-drive-document-quality-auditor
python3 -m venv .venv && source .venv/bin/activate
pip install -e . -c constraints.txt
drivenorm demo
```

The demo runs the real program on made-up files. [Its full output](docs/demo.txt)

## What it does

- **Learns the conventions.** Fonts, sizes, dashes, quotes, bullets, colors, spacing, names and folders. No style is built in. [How it decides](docs/method.md)
- **Takes your rules in plain words**, such as `Replace em dash with -`. They outrank the baseline. Lines it does not understand are listed and never guessed at.
- **Shows its evidence.** Every finding has the counts, the place in the file, a stable ID and whether it rests on your rule or on the baseline.
- **Admits what it didn't check.** For every file and every check, the report says whether it complies, differs, could not be judged or was not read. An incomplete report says INCOMPLETE.
- **Corrects what you approve.** Text, fonts, colors, names, folders, empty rows, and Office files that become Google files. Each change is one row that you approve or reject. After writing, the file is read again and compared with what was approved. [The whole way](docs/normalization.md)
- **Can be traced.** A report records the baseline's ID, a hash of the rules, versions and settings. The same input gives the same report ID.
- **Survives trouble.** Interrupted scans go on where they stopped. A baseline is replaced as a whole or not at all, and a lost reply does not lead to a second report. [Design](docs/architecture.md)

## How good is it?

Measured on made-up Drives whose mistakes are known. The answer key is made without the tool, and the held-out set was locked before the tool was run on it:

| | Development set | Held-out set |
|---|---|---|
| Made-up Drives, files | 15, 656 | 16, 773 |
| Precision: flags that were right | 91.5% | **87.0%** (95% interval 81% to 92%) |
| Recall: mistakes that were flagged | 53.5% | **44.3%** (20% to 68%) |
| Missed mistakes the report lists as "not judged" | 168 of 178 | 265 of 270 |

Your own rules are another matter, because nothing about them has to be guessed. 32 kinds were tried in all six formats: 5,059 of 5,059 broken values in a held-out set were reported, and nothing else.

In words: a flag is right about seven times in eight, but more than half of the mistakes are missed, mostly in small collections and where a mistake is common. That is the price of not guessing. The report lists nearly all of those gaps, and also about a third of the correct properties, so "not judged" is not a warning. These files are synthetic and come from the same author as the tool, so expect other numbers on a real Drive. [Method, every number and the limits](docs/validation.md)

## Use it on your own Drive

You need a free Google Cloud project of your own ([setup](docs/usage.md#set-up-google-access-once-about-10-minutes), about 10 minutes).

```bash
drivenorm login client_secret.json
drivenorm learn                     # record the baseline
drivenorm check --all --csv out.csv # check everything
drivenorm check ~/Downloads/a.docx  # check a file before you upload it
```

To put files right as well:

```bash
drivenorm review --all              # propose changes in a temporary Sheet, and decide there
drivenorm preview                   # see what would happen, and get a code
drivenorm login client_secret.json --write   # once: allow changes
drivenorm apply --confirm CODE      # make the approved changes and check them
```

A cell in the Sheet never changes a file by itself, an empty one is never an approval, and what you reject is not proposed again. When everything is settled, the Sheet goes to the trash. [What it can change, what it leaves to you, and how to take things back](docs/normalization.md)

[All commands, rules, exit codes and what to do when something goes wrong](docs/usage.md)

## Privacy and limits

- For checking, it asks Google for permission to read your files and to manage files it made itself, such as a report. Google does not let it change anything else. `apply` needs a second sign-in that may change files, and no other command uses it. Nothing is sent anywhere but to Google. [Details](docs/security.md)
- **Changing files was tested against a simulated Google only.** No real file has been changed with it yet. Start with a few unimportant ones.
- "Unusual" is not "wrong". Handouts and forms often differ on purpose, and you can exempt them.
- A mistake that most of your files share looks normal. Only a rule can catch it.
- Charts, pictures and drawings are not read. [What is read in which format](docs/method.md#formats-and-limits)
- It is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11).

## Tests

1,234 tests cover 96% of the code, branches included. They need no account and no network. CI runs them on Linux (Python 3.11 to 3.14), macOS and Windows, along with lint, type, dependency, package, benchmark and private-data checks. [Strategy, and every defect found with its test](docs/testing.md)

## More

[Usage](docs/usage.md) · [Putting files right](docs/normalization.md) · [What is covered](docs/requirements.md) · [Method](docs/method.md) · [Architecture](docs/architecture.md) · [Validation](docs/validation.md) · [Security](docs/security.md) · [Testing](docs/testing.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [How to cite](CITATION.cff)

Licensed under [Apache-2.0](LICENSE).
