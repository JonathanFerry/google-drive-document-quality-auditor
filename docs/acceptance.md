# Acceptance report for 0.6.1

What was checked before this version, how to repeat it, and what is still open. It covers scope, safety and release checks. It is not a validation for regulated use (GxP, 21 CFR Part 11, clinical or diagnostic work).

**In short:** everything that can be checked without changing a real Google file was checked on the author's computer, and passed. Two things are open: [changing real Google files](#open), and the finished run of all CI jobs on the released commit, which GitHub shows [on this page](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml). [A script](../scripts/release.py) refuses to publish anything else. For 0.5.0 that [went wrong](#the-early-release-of-050).

## Repeat it

No account and no network are needed, except for the last two lines.

```bash
pip install -e '.[dev]' -c constraints.txt
ruff check . && ruff format --check . && mypy
pytest -n auto --cov --cov-fail-under=95
python -m benchmark.run --check
python -m benchmark.run --set holdout --check
python -m benchmark.rules_run --check
python -m benchmark.rules_run --set rules-holdout --check
python -m benchmark.mixed_run --check
python -m benchmark.mixed_run --set mixed-holdout --check
python -m benchmark.new_rules --check
python -m benchmark.new_rules --set new-holdout --check
python scripts/leak_guard.py --history
python -m build
pip-audit --skip-editable --ignore-vuln CVE-2026-137940
```

## Result

| What was required | Evidence | Result |
|---|---|---|
| **Scope.** Only files that belong to the account and are in its own My Drive are read, count or are changed | `test_scope`, `test_fifth_audit`, `test_sixth_writes` | passed, simulated Google |
| A file that leaves the scope stops counting: given away, moved out, moved to a shared drive, trashed, deleted, no longer accessible | `test_scope`: each way, with a check of everything, of a folder, a link and a local file, and with an open review | passed, simulated Google |
| An error or a list with holes is never taken for a loss, and other files keep counting | `test_scope` | passed, simulated Google |
| ID, number and contents of the baseline in every kind of report are those that were used | `test_scope` | passed |
| **The review Sheet** shows two tabs with six and four columns. The report Sheet shows two tabs and has nothing to decide | `test_normalize`, `test_fifth_audit`, `test_report_sheet` | passed, simulated Google |
| **No change without approval.** Checking has no permission to change files. An approval is for one exact change | `test_normalize`, `test_drivenorm`, `test_fifth_audit` | passed, simulated Google. Google enforces the first part |
| A file is looked up again right before it is read, with all its folders | `test_queue_scope` | passed, simulated Google |
| The Sheets of this tool are left alone outside My Drive. That is looked up before every request, also to read | `test_queue_scope`, `test_own_sheets` | passed, simulated Google |
| **Links in a report** open the tab, heading, cell or slide, or else the file | `test_own_sheets` | passed, simulated Google. In a report on a real Drive, all 643 such links in 217 files drawn at random led to a tab, heading, cell or slide that exists, and for cells to the words in the report |
| **Comparing with the folder, the type or the whole Drive:** a file is never evidence for itself, rules come first, and weaker signs are no findings | `test_folder_habits`, `test_statistics` | passed |
| **Files that moved since `learn`** count in the folder where they are now. Approvals that rested on them are judged again | `test_moved_files` | passed, simulated Google |
| **Releases** need every required CI job on the exact commit | `test_release` | passed |
| Owner, folder and destination are looked up right before every attempt | `test_scope`, `test_scope_review`, `test_sixth_writes` | passed, simulated Google. [A moment remains](normalization.md#limits) that Google gives no means to close |
| **Recovery.** After an interruption at any step nothing is changed twice, and no file is lost | `test_normalize`, `test_reliability`, `test_sixth_writes`, `test_scope_review` | passed, simulated Google |
| **Benchmarks** are the published ones, and the locked sets were not changed | the eight commands above | passed |
| **Privacy** | [below](#the-search-for-private-data) | passed, with one remark |
| **CI** on Linux (Python 3.11 to 3.14), macOS and Windows, package, oldest dependencies, known vulnerabilities | [the runs](https://github.com/JonathanFerry/google-drive-document-quality-auditor/actions/workflows/tests.yml) | see there |

**Tests:** 2,432, all passed, on macOS with Python 3.12. They also passed with Python 3.14, with 3.11 and the oldest allowed versions of the dependencies, and from the source package. In these three runs two tests were skipped, because they need a Git checkout. They cover 96.1% of the code, branches included. CI asks for 95%.

**Interruptions:** a conversion with other changes was cut off at every single request (125 for Word, 143 for Excel): before and after Google acted, and with a server error or a refusal that stays. After that the decisions were kept, or changed. In 3,216 such runs with 0.5.3 every review could be finished, no file was lost, nothing was changed twice, nothing that had been rejected was in a finished file, and the baseline was whole. That was a check by hand and is not part of the test suite. PowerPoint was not in it. It was not repeated for 0.6.0, which does not change the code that writes to Google.

**Reviews:** three reviewers (AI agents that did not write the code) looked at the changes since the last audit, and one of them at the repairs. That was for 0.5.0, and not repeated since. [What they found](testing.md#defects-found-by-the-audit-of-050)

## The early release of 0.5.0

The rule was to publish only after CI had finished on `main`. That was not kept. All times are on 2026-12-27, in UTC:

| Time | What |
|---|---|
| 15:39 | All nine jobs had passed on the pull request, commit `d2e8e3d` |
| 15:40:15 | Merged as `89752b3`. Its files are the same, and CI began anew on `main` |
| **15:45:33** | **0.5.0 was published.** Six of the nine jobs had passed. Three were still running: Linux with Python 3.11 and 3.13, and Windows |
| 15:45:37 | Linux with Python 3.11 passed |
| 15:47:09 | Linux with Python 3.13 passed |
| 15:50:39 | Windows passed. From here on the commit had what a release needs |

**Why:** the program that waited for CI ended early, and the shell script that published went on although its check had not been met. An AI agent ran both, saw it in the output and reported it.

**Effect:** none on what was published. The release has the commit that passed. It was not withdrawn.

**Repair:** `scripts/release.py` asks GitHub itself, job by job, and publishes nothing unless all required jobs are finished and successful on exactly that commit. It does not rely on waiting, and any error stops it. GitHub does not enforce this: someone who may write to the repository can still make a release by hand.

## The benchmark numbers

0.6.0 changes how habits are recognized, so the numbers for habits changed. On 120 new made-up Drives, locked before either version was run on them:

| | 0.5.3 | 0.6.0 |
|---|---|---|
| Habits: precision, recall | 74.0%, 51.8% | 76.6%, 63.9% |
| Rules: reported, wrongly reported | 440 of 442, 0 | 440 of 442, 0 |
| Both: precision, recall | 79.5%, 59.3% | 80.9%, 69.5% |

More than a third of the departures from a habit are still missed. The first benchmark stays published with the results of 0.5.3. [Plan, all results and limits](validation.md#folder-habits-the-plan-written-before-the-held-out-run)

In the older benchmark of rules nothing changed. Since 0.5.0 the program reports 4,954 of the 5,059 values in the held-out set. 0.4.0 reported all of them. That is on purpose: a plain number in a name, such as "Report 12", no longer counts as the number of a series. The locked key was made before and was not changed, so the 105 values count as missed. [More](validation.md#are-your-rules-carried-out)

## The search for private data

| Where | How |
|---|---|
| Every version of every file on all branches, on all pull requests, and in deleted files | `leak_guard.py --history` in a full copy of the repository on GitHub |
| Commit messages, names and addresses, tags | the same |
| Text of pull requests, issues, comments and the repository page | `leak_guard.py --folder` on a download |
| Logs of all CI runs that GitHub still has | `leak_guard.py --folder` on a download |
| The made-up Office files, with their data about author and company | opened by the guard |
| Files attached to releases, and saved by CI | there are none |

This was done with a list of the real file and folder names, which is not in the repository. One remark: an example title in older versions of a few tests was a common phrase that a real file also has. It says nothing about the file, and current versions have another one. History was not rewritten.

**What this can't show:** [the limits of the guard](security.md#this-repository). GitHub may also keep commits that no branch or pull request leads to any more, and these can't be listed.

## Open

- **No real Google file has been changed with this program yet.** Its writing side was tested against a simulated Google only. The [test in a separate account](live-test.md) is planned and prepared, and has not been carried out.
- Reading was tried on a real Drive of about 1,100 files. The report Sheet was made there with 0.5.2 and read back: two visible tabs with five and three columns, four hidden ones, and in every row a link to the right file and one for the location. With 0.5.1, in 40 findings about dashes and quotation marks, drawn at random, the number of characters was counted again in Google's own data, and was the same in all 40. No other file in that Drive had changed afterwards. None of this was repeated for 0.6.0. **How the new comparison does on real files has not been measured.**
- If a file leaves in the moment between the look and the reading, it is still read once. The next command takes out what was learned from it.
- Google offers no way to tie a change to the owner or folder of a file. The check comes right before, not in the same step.
- The benchmarks are synthetic, and come from the same author as the program.
