# google-drive-document-quality-auditor

[![tests](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml/badge.svg)](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml)
[![python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue)](.github/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/JonathanFerry/google-drive-document-quality-auditor)](https://github.com/JonathanFerry/google-drive-document-quality-auditor/releases/latest)
[![license](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

A Python command-line tool that checks the documents in your Google Drive for consistency. It learns the conventions that your files already follow, takes any written rules you have, and reports each file that deviates, with the numbers behind the claim. Checking never changes a file. If you want, it also proposes corrections, makes exactly those you approve, and reads each file again to verify them.

It works like statistical quality control, applied to documents: measure the population, set limits, flag what falls outside, and keep "unusual" apart from "breaks a requirement". There is no AI model in it.

## At a glance

- **Two separate capabilities:** a deterministic check against rules you wrote, and a statistical check against conventions learned from your files. Every finding says which one it rests on.
- **Rule compliance:** 32 types of rules in six file formats. In a held-out benchmark with synthetic files, 4,954 of 5,059 violations were reported (97.9%), with no false positives.
- **Learned conventions:** 76.6% precision and 63.9% recall on 120 held-out synthetic Drives. Version 0.5.3 had 74.0% and 51.8% on the same Drives. With the explicit rules in that set included, precision went from 79.5% to 80.9% and recall from 59.3% to 69.5%. Version 0.6.1 keeps these results.
- **This is still the weaker part:** more than a third of the deviations from learned conventions are missed. Nearly all of those are marked "not judged". [All benchmarks and their limits](#how-good-is-it)
- **Controlled changes:** each finding shows its evidence, a person approves each change, and the file is read again afterwards to verify it. A record of every change is kept. The tests for this use a simulated Google. Corrections of live Google files have not been validated.
- **Tests:** 2,440, covering 96% of the code, branches included, on Linux, macOS and Windows.

Jonathan Ferry designed, directed and verified this project. [Claude Code](https://claude.com/claude-code) (Anthropic's Claude) wrote most of the code as co-author.

![The review Sheet: one row for each finding with the file, the issue, the location, why it was flagged, the proposed fix and a decision, and a second tab with one row for each file](docs/images/review-sheet.svg)

This is the review Sheet for two made-up files, [drawn from what the program writes](scripts/draw_review.py) in the simulated Google of the tests. One dash is approved and corrected. The other one in the same sentence is rejected and stays. The error and the tag are left to a person.

## Try it offline

No Google account needed. Python 3.11 or newer:

```bash
git clone https://github.com/JonathanFerry/google-drive-document-quality-auditor.git
cd google-drive-document-quality-auditor
python3 -m venv .venv && source .venv/bin/activate
pip install -e . -c constraints.txt
drivenorm demo
```

The demo runs the real checks on made-up files. A piece of [its output](docs/demo.txt):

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

## How it works

```mermaid
flowchart TD
    D[Your files in your own My Drive<br>read-only] --> F[Facts per file:<br>fonts, dashes, names ...]
    X[Files of others, shared drives,<br>shortcuts, trash] -.->|left out| D
    F --> B[Baseline:<br>what most files do]
    B --> C{Compare}
    F --> C
    R[Your rules] --> C
    C --> A[Report: to fix, to review,<br>could not be judged]
    C --> S[Review Sheet:<br>FINDINGS and FILES]
    S --> H{{You approve or reject<br>each instance, or a whole file}}
    H --> P[Preview, with a code]
    P --> Y{{You confirm<br>with that code}}
    Y --> W[Change in place,<br>or convert an approved Office file]
    W --> V{Read again:<br>exactly what was approved?}
    V -->|yes| K[Applied and verified]
    V -->|no| N[Said in the Sheet,<br>and stays open]
    K --> T[Sheet goes to the trash<br>when nothing is open]
```

## What it does

- **Learns the conventions.** Fonts, sizes, dashes, quotes, bullets, colors, spacing, names and folders. No style is built in. [How it decides](docs/method.md)
- **Takes your rules in plain words**, such as `Replace em dash with -`. They outrank the baseline. Lines it does not understand are listed and never guessed at.
- **Shows its evidence.** Every finding has the counts, the place in the file, a stable ID and whether it rests on your rule or on the baseline.
- **Admits what it didn't check.** For every file and every check, the report says whether it complies, differs, could not be judged or was not read. An incomplete report says INCOMPLETE.
- **Stays with your own files.** A file has to belong to you and be in your My Drive. That is looked up again right before a file is read or changed, and no option turns it off. A file that leaves your My Drive also stops counting for what is normal.
- **Asks about each instance.** Two dashes in one sentence are two decisions. You can also approve or reject what remains of a whole file.
- **Verifies what it changed.** The whole file is compared with what the approved change had to give, formula results included. If they differ, it says so and does not call it done. [The whole way](docs/normalization.md)
- **Keeps a record.** A report has the baseline's ID, a hash of the rules, versions and settings, and the same input gives the same report ID. What was changed stays listed after the Sheet is gone.

## How good is it?

The tool does two different jobs, and each has its own benchmark:

| | Rule compliance | Anomaly detection |
|---|---|---|
| Question | Does a file break a rule that you wrote? | Does a file differ from what your other files do? |
| Method | Deterministic comparison with an explicit rule | Statistical comparison with conventions learned from your files |
| Latest held-out result | 97.9% of violations reported, no false positives | 76.6% precision, 63.9% recall |

The files and the tasks differ, so don't average or compare the two results. In both, the answer key is made without the tool, and the held-out set was locked before the tool was first run on it.

### Rule compliance

32 types of rules, tried in six file formats: Google Docs, Sheets and Slides, Word, Excel and PowerPoint.

| Held-out set: 122 made-up Drives, 3,660 files | Result |
|---|---|
| Violations correctly reported (recall) | **4,954 of 5,059 (97.9%)** |
| Allowed values reported by mistake (false positives) | **0 of 6,847** |

- **The 105 misses are a deliberate disagreement with the key.** All are plain numbers in names, such as "Report 12". Since version 0.5 the tool no longer takes them for the number of a series. The locked key still does, so they count as misses.
- **In 13 of those 105, the tool reported another value than the key has:** the name style "Title" instead of "Title 1". They count neither as correct nor as false positives.
- **Limits:** nine checks were added after the set was locked and are not in it. They have [a small benchmark of their own](docs/validation.md#rules-about-the-newer-checks). The result says nothing about how well learned conventions are recognized. [Details, and what changed since the first run](docs/validation.md#are-your-rules-carried-out)

### Anomaly detection

This benchmark plants mistakes in made-up Drives. Most can only be found by learning what is normal there. The others break an explicit rule, so the combined result is better than the one for learned conventions alone.

**Latest comparison.** Both versions were run once on the same 120 Drives (4,940 files), which were locked before. Version 0.6.0 compares a file with its own folder first, and small groups with the whole Drive. Version 0.6.1 gives exactly the same results. No file moves in this set, so it does not show the one defect that 0.6.1 repaired.

| 120 held-out Drives | 0.5.3 | 0.6.0 and 0.6.1 | Difference |
|---|---|---|---|
| **Learned conventions only:** precision | 74.0% (69.5% to 78.4%) | **76.6%** (72.9% to 80.1%) | +2.6 points (+1.2 to +4.2) |
| **Learned conventions only:** recall | 51.8% (45.6% to 57.3%) | **63.9%** (57.9% to 69.3%) | +12.1 points (+10.0 to +14.7) |
| Combined: precision | 79.5% (75.2% to 83.5%) | 80.9% (77.5% to 84.1%) | +1.4 points (+0.3 to +2.8) |
| Combined: recall | 59.3% (53.3% to 64.9%) | 69.5% (63.8% to 74.7%) | +10.2 points (+8.5 to +12.3) |

Precision is the share of flags that were right, recall the share of mistakes that were flagged. In brackets: 95% intervals.

- **856 of 2,372 deviations from learned conventions were missed (36.1%).** 849 of them are marked "not judged". That is a gap and not a detection: 23% of all properties that were checked against learned conventions (9,153 of 39,831) were not judged.
- **About one in four flags for learned conventions was wrong:** 462, against 431 in 0.5.3. Most of them (434) are deliberate exceptions.
- **Small collections do badly.** In Drives with fewer than 12 files, 57 of 62 deviations were missed.

[Everything about this run](docs/validation.md#folder-habits-the-plan-written-before-the-held-out-run)

**Older benchmark, version 0.5.3.** These are the results that were published for 0.5.3, on another and smaller set of Drives:

| | Development set | Held-out set |
|---|---|---|
| Made-up Drives, files | 15, 656 | 16, 773 |
| Planted mistakes | 383 | 485 |
| **Learned conventions only:** precision | 90.2% | **82.6%** |
| **Learned conventions only:** recall | 49.6% | **36.0%** |
| Combined: precision | 91.5% (83.1% to 95.3%) | 87.0% (80.8% to 92.3%) |
| Combined: recall | 53.5% (32.7% to 71.6%) | 44.3% (19.7% to 67.7%) |
| Combined: misses listed as "not judged" | 168 of 178 | 265 of 270 |

**36.0% and 63.9% can't be compared:** they were measured on different Drives. Version 0.5.3 also does better on the 120 new ones. On this older held-out set, which is no longer unseen, recall went from 36.0% to 48.1% and precision from 82.6% to 83.9%.

What became of the 485 mistakes in this held-out set with 0.5.3. 63 of them break an explicit rule for quotation marks, and all 63 were found:

| Outcome | Mistakes |
|---|---|
| Correctly flagged | 215 (44.3%); 63 of them broke the explicit rule |
| Missed, and marked as "not judged" (or as not read in full) | 265 (54.6%) |
| Missed, and not marked | 5 (1.0%) |

**More than half of the mistakes in this set were missed.** A mistake that many files share looks normal. If the evidence is too thin, the tool says "not judged" instead of guessing. That is a deliberate, conservative choice, but it is no warning either: about 35% of the correct properties (2,185 of 6,236) were also not judged.

### What neither benchmark shows

- **Results on real files.** All files are synthetic, simpler than real ones, and come from the same author as the tool. Expect other numbers on a real Drive.
- **Whether corrections succeed.** Both measure finding, not changing. The tests for corrections use a simulated Google. Corrections of live Google files have not been validated ([test plan](docs/live-test.md)).

[Method, every number and the limits](docs/validation.md)

## Use it on your own Drive

You need a free Google Cloud project of your own ([setup](docs/usage.md#set-up-google-access-once-about-10-minutes), about 10 minutes).

```bash
drivenorm login client_secret.json
drivenorm learn                           # record the baseline
drivenorm check --all --csv ~/report.csv  # check everything
drivenorm check ~/Downloads/a.docx        # check a file before you upload it
```

To put files right as well:

```bash
drivenorm review --folder "My Folder"  # propose changes in a temporary Sheet, and decide there
drivenorm preview                      # see what would happen, and get a code
drivenorm login client_secret.json --write  # once: allow changes
drivenorm apply --confirm CODE         # make the approved changes and check them
```

A cell in the Sheet never changes a file by itself, "Pending" is never an approval, and what you reject is not proposed again. [What it can change, what it leaves to you, and how to take things back](docs/normalization.md)

[All commands, rules, exit codes and what to do when something goes wrong](docs/usage.md)

## Privacy and limits

- For checking, it asks Google for permission to read your files and to manage files it made itself, such as a report. Google does not let it change anything else. `apply` needs a second sign-in that may change files, and no other command uses it. Nothing is sent anywhere but to Google. [Details](docs/security.md)
- **Corrections of live Google files have not been validated.** The tests for them use a simulated Google. There is a [plan for a test in a separate account](docs/live-test.md). Start with a few unimportant files.
- "Unusual" is not "wrong". Handouts and forms often differ on purpose, and you can exempt them.
- A mistake that most of your files share looks normal. Only a rule can catch it.
- Charts, pictures and drawings are not read. [What is read in which format](docs/method.md#formats-and-limits)
- It is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11).

## Tests

2,440 tests cover 96% of the code, branches included. They need no account and no network. CI runs them on Linux (Python 3.11 to 3.14), macOS and Windows, along with lint, type, dependency, package, benchmark and private-data checks. [Strategy, and every defect found with its test](docs/testing.md)

## More

[Usage](docs/usage.md) · [Putting files right](docs/normalization.md) · [What is covered](docs/requirements.md) · [Method](docs/method.md) · [Architecture](docs/architecture.md) · [Validation](docs/validation.md) · [Live test plan](docs/live-test.md) · [Security](docs/security.md) · [Testing](docs/testing.md) · [Acceptance report](docs/acceptance.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [How to cite](CITATION.cff)

Licensed under [Apache-2.0](LICENSE).
