# Validation

How often is the tool right, and what does it miss? A real Drive can't answer that, because nobody knows all the mistakes in it. So this benchmark makes up Drives whose mistakes are known.

```bash
python -m benchmark.run                 # development set
python -m benchmark.run --set holdout   # held-out set
```

Both run offline, in a few seconds each. CI runs them on every change and fails if any number differs from the published ones.

**The tables up to "Are your rules carried out?" are the published results of version 0.5.3.** They stay as they are ([saved](../benchmark/results/holdout-0-5-3.json)). What the version after it does is in [folder habits](#folder-habits-the-plan-written-before-the-held-out-run).

## Result

| | Development | Held-out |
|---|---|---|
| Drives, files | 15, 656 | 16, 773 |
| Judgements (one property of one file) | 5,629 | 6,721 |
| Planted mistakes | 383 | 485 |
| Precision: flags that were right | 91.5% (83.1% to 95.3%) | **87.0%** (80.8% to 92.3%) |
| Recall: mistakes that were flagged | 53.5% (32.7% to 71.6%) | **44.3%** (19.7% to 67.7%) |
| F1 | 67.5% | 58.7% |
| False positive rate: correct properties that were flagged | 0.36% | 0.51% |
| False negative rate: mistakes that were missed | 46.5% | 55.7% |
| Missed mistakes listed as "not judged" for that very file | 168 of 178 | 265 of 270 |
| Correct properties listed as "not judged", for comparison | 1,496 of 5,246 (29%) | 2,185 of 6,236 (35%) |
| Basis (rule or baseline) stated correctly | 205 of 205 | 215 of 215 |
| Same findings with the files in another order | 5 of 5 Drives | 6 of 6 Drives |
| Unread files that the report disclosed | 4 of 4 | 8 of 8 |

In brackets: 95% intervals, by drawing whole Drives with replacement. The files of one Drive are judged against each other, so they are not independent.

The held-out set scored lower than the development set, as sets that nobody looked at tend to. It has more small Drives (5 of 16 have fewer than 30 files, against 3 of 15), and slightly more mistakes and deliberate exceptions per file. Those are likely reasons, not proven ones. Of its 32 wrong flags, 29 are deliberate exceptions, which nobody can tell from mistakes without asking the owner. Three are wrong for another reason.

So: when the tool flags something, it is right about seven times in eight. More than half of the mistakes are missed. For nearly all of those the report says that it could not judge them, but it also says so for about a third of the correct ones, so that note is a gap in coverage and not a warning.

Three of the 34 long spreadsheets in the held-out set are not marked as read in part. Their owner had exempted them, and the report says "exempt" instead.

## Held-out set in detail

"Units" are judgements, "tp" mistakes that were flagged, "fp" flags that were wrong, "fn" mistakes that were missed.

### By property

| Property | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| bullets | 322 | 4 | 0 | 10 | 100.0% | 28.6% | 44.4% |
| color | 326 | 7 | 0 | 14 | 100.0% | 33.3% | 50.0% |
| dash | 627 | 18 | 0 | 29 | 100.0% | 38.3% | 55.4% |
| error | 243 | 6 | 0 | 4 | 100.0% | 60.0% | 75.0% |
| font | 765 | 22 | 15 | 19 | 59.5% | 53.7% | 56.4% |
| hidden | 765 | 16 | 0 | 41 | 100.0% | 28.1% | 43.8% |
| location | 269 | 8 | 0 | 21 | 100.0% | 27.6% | 43.2% |
| name | 765 | 19 | 3 | 19 | 86.4% | 50.0% | 63.3% |
| placeholder | 765 | 20 | 8 | 46 | 71.4% | 30.3% | 42.5% |
| quotes | 612 | 70 | 6 | 30 | 92.1% | 70.0% | 79.5% |
| size | 631 | 11 | 0 | 18 | 100.0% | 37.9% | 55.0% |
| spacing | 631 | 14 | 0 | 19 | 100.0% | 42.4% | 59.6% |

### By format

| Format | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| Excel | 345 | 11 | 3 | 12 | 78.6% | 47.8% | 59.5% |
| Google Doc | 2,918 | 111 | 18 | 97 | 86.1% | 53.4% | 65.9% |
| Google Sheet | 1,914 | 56 | 6 | 79 | 90.3% | 41.5% | 56.9% |
| Google Slides | 812 | 19 | 2 | 52 | 90.5% | 26.8% | 41.3% |
| PowerPoint | 139 | 3 | 1 | 11 | 75.0% | 21.4% | 33.3% |
| Word | 593 | 15 | 2 | 19 | 88.2% | 44.1% | 58.8% |

Office files are judged against the Google files of the same Drive. Google Slides are scarce in most Drives here, and a sheet has fewer kinds of content.

### By size of the Drive and by basis

| Files in the Drive | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| 1. under 12 | 151 | 0 | 0 | 15 | - | 0.0% | 0.0% |
| 2. 12 to 29 | 488 | 11 | 0 | 33 | 100.0% | 25.0% | 40.0% |
| 3. 30 or more | 6,082 | 204 | 32 | 222 | 86.4% | 47.9% | 61.6% |

| Judged by | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| baseline | 6,618 | 152 | 32 | 270 | 82.6% | 36.0% | 50.2% |
| your rule | 103 | 63 | 0 | 0 | 100.0% | 100.0% | 100.0% |

### Mistakes, by how they look

| The mistake | Flagged | Cases |
|---|---|---|
| against a rule | 63 | 63 |
| all through the file | 95 | 275 |
| another numbering | 19 | 38 |
| beyond the row limit | 0 | 14 |
| in another folder | 8 | 29 |
| in one paragraph | 18 | 44 |
| one among several right ones | 12 | 22 |

### Correct on purpose, but unusual

These can't be told from mistakes by looking at the files. A person decides, and can exempt them.

| Why it is on purpose | Flagged | Cases |
|---|---|---|
| a folder with its own font | 4 | 9 |
| a letter in its own font | 11 | 17 |
| a template that is meant to have it | 8 | 17 |
| exempted by the owner | 0 | 7 |
| straight quotes in code | 6 | 15 |

## Development set in detail

| Property | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| bullets | 277 | 11 | 0 | 5 | 100.0% | 68.8% | 81.5% |
| color | 234 | 7 | 0 | 10 | 100.0% | 41.2% | 58.3% |
| dash | 523 | 18 | 0 | 10 | 100.0% | 64.3% | 78.3% |
| error | 180 | 1 | 0 | 5 | 100.0% | 16.7% | 28.6% |
| font | 652 | 28 | 7 | 12 | 80.0% | 70.0% | 74.7% |
| hidden | 652 | 12 | 0 | 38 | 100.0% | 24.0% | 38.7% |
| location | 213 | 9 | 0 | 5 | 100.0% | 64.3% | 78.3% |
| name | 652 | 26 | 1 | 12 | 96.3% | 68.4% | 80.0% |
| placeholder | 652 | 16 | 9 | 29 | 64.0% | 35.6% | 45.7% |
| quotes | 522 | 41 | 2 | 22 | 95.3% | 65.1% | 77.4% |
| size | 536 | 21 | 0 | 9 | 100.0% | 70.0% | 82.3% |
| spacing | 536 | 15 | 0 | 21 | 100.0% | 41.7% | 58.8% |

| Format | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| Excel | 237 | 0 | 0 | 7 | - | 0.0% | 0.0% |
| Google Doc | 2,715 | 133 | 9 | 61 | 93.7% | 68.6% | 79.2% |
| Google Sheet | 1,449 | 30 | 5 | 72 | 85.7% | 29.4% | 43.8% |
| Google Slides | 635 | 17 | 2 | 25 | 89.5% | 40.5% | 55.7% |
| PowerPoint | 139 | 4 | 1 | 2 | 80.0% | 66.7% | 72.7% |
| Word | 454 | 21 | 2 | 11 | 91.3% | 65.6% | 76.4% |

| Files in the Drive | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| 1. under 12 | 67 | 0 | 0 | 1 | - | 0.0% | 0.0% |
| 2. 12 to 29 | 241 | 0 | 0 | 16 | - | 0.0% | 0.0% |
| 3. 30 or more | 5,321 | 205 | 19 | 161 | 91.5% | 56.0% | 69.5% |

| Judged by | Units | tp | fp | fn | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| baseline | 5,568 | 175 | 19 | 178 | 90.2% | 49.6% | 64.0% |
| your rule | 61 | 30 | 0 | 0 | 100.0% | 100.0% | 100.0% |

## Are your rules carried out?

The result above has only one kind of rule in it, for quotation marks. A second benchmark has 32 kinds, in all six formats. It asks another question. There is nothing to guess about a rule: it is broken or it is not. So anything below 100% here is a defect in the program, or a point on which the program and the key disagree, as with numbers in names below. **It says nothing about how well habits are recognized,** and it does not raise the numbers above.

```bash
python -m benchmark.rules_run                       # development set
python -m benchmark.rules_run --set rules-holdout   # held-out set
```

| | Development | Held-out |
|---|---|---|
| Drives, files | 61, 1,830 | 122, 3,660 |
| Values judged | 5,991 | 11,906 |
| Values that break a rule | 2,590 | 5,059 |
| Reported, with the right value and file | 2,544 (98.2%) | **4,954 (97.9%)** |
| Not reported: plain numbers in names, see below | 46 | 105 |
| Reported, though allowed | 0 | 0 |
| Reported with another value than the key has | 0 | 13 |
| Level as the rule has it | 2,544 of 2,544 | 4,954 of 4,954 |
| Remedy, where one value is left | 1,240 of 1,240 | 2,371 of 2,371 |
| Remedy, where none is allowed | 281 of 281 | 529 of 529 |
| Left to the person, where several values are allowed | 613 of 613 | 1,237 of 1,237 |
| One color named, where all of Google's are allowed | 46 of 46 | 113 of 113 |
| Left to the person, where the rule only forbids | 364 of 364 | 704 of 704 |
| Exempt values left alone | 291 of 291 | 605 of 605 |
| Values beyond the row limit, in sheets marked as read in part | 8 of 8 | 22 of 22 |

The first run on the development set found 97.3% of the values. Two of the causes were defects in the program (Word shading, double spaces in names), and the rest were mistakes in the benchmark itself. The held-out set has other words, fonts, sizes, colors, bullets and folders, and mixes the rules differently. Its fingerprint was committed in [rules-holdout.lock.json](../benchmark/rules-holdout.lock.json) before the program was run on it, and it was run once for version 0.2.1.

**What changed since.** Version 0.4.0 names the nearest color where all of Google's are allowed. Before, that was left to the person. So the expected answer for these 113 values was changed along with the program, and the same held-out files were run again. All other numbers stayed the same. Whether the named color is the nearest is not judged here.

**Version 0.5.0 scores lower, on purpose.** It no longer takes a plain number, as in "Report 12", for the number of a series, because most such numbers are something else. The locked key was made before that and counts them. All 46 and 105 values that are missed are of this kind (`name numbering` and `name style`), and 13 of the files are reported with the name style "Title" where the key has "Title 1". Up to 0.4.0 every value was reported (2,590 and 5,059). The key was not changed, and no case was taken out. All other numbers of both sets, and all numbers of the first benchmark, stayed the same.

**Not in this benchmark:** the checks that came with 0.4.0 and 0.5.0, because the held-out set was locked before. `several tab names`, `heading without text`, `separator`, `typed bullet`, `unresolved color`, `narrow column`, `import comment`, `bullet color` and `link without underline` are only tested in `test_requirements` and `test_fifth_audit`, on cases made by the author of the checks. They have [a benchmark of their own](#rules-about-the-newer-checks) since. [What each can't see](requirements.md)

What each rule meets, in the held-out set:

| Situation | Values | tp | fp | fn |
|---|---|---|---|---|
| a folder allows another | 1,224 | 594 | 0 | 11 |
| a folder forbids one | 1,219 | 541 | 0 | 6 |
| exempt check | 1,392 | 308 | 0 | 4 |
| exempt folder | 1,361 | 328 | 0 | 10 |
| forbidden | 1,310 | 704 | 0 | 0 |
| none allowed | 567 | 560 | 0 | 7 |
| one allowed | 1,188 | 583 | 0 | 10 |
| one type only | 1,386 | 284 | 0 | 3 |
| picker colors | 228 | 113 | 0 | 0 |
| several allowed | 1,033 | 512 | 0 | 35 |
| two parts meet | 998 | 427 | 0 | 19 |

| Check | Values | tp | fp | fn |
|---|---|---|---|---|
| arrow | 682 | 294 | 0 | 0 |
| body text size | 221 | 89 | 0 | 0 |
| box symbol | 538 | 218 | 0 | 0 |
| bullet | 451 | 195 | 0 | 0 |
| cell color | 260 | 124 | 0 | 0 |
| conditional formatting color | 264 | 118 | 0 | 0 |
| dash | 700 | 281 | 0 | 0 |
| dash in name | 523 | 251 | 0 | 0 |
| error cell | 233 | 89 | 0 | 0 |
| font | 651 | 251 | 0 | 0 |
| font of empty cells | 232 | 107 | 0 | 0 |
| hidden character | 668 | 265 | 0 | 0 |
| highlight color | 507 | 224 | 0 | 0 |
| import note | 76 | 19 | 0 | 0 |
| line spacing | 222 | 94 | 0 | 0 |
| link color | 509 | 233 | 0 | 0 |
| location | 40 | 14 | 0 | 0 |
| long heading | 83 | 26 | 0 | 0 |
| name extension | 272 | 128 | 0 | 0 |
| name marker | 233 | 59 | 0 | 0 |
| name numbering | 554 | 188 | 0 | 89 |
| name separator | 434 | 191 | 0 | 0 |
| name spacing | 244 | 66 | 0 | 0 |
| name style | 519 | 246 | 0 | 16 |
| placeholder | 674 | 269 | 0 | 0 |
| quotes | 531 | 208 | 0 | 0 |
| row height | 228 | 97 | 0 | 0 |
| tab name | 77 | 44 | 0 | 0 |
| text color | 782 | 337 | 0 | 0 |
| text size | 224 | 101 | 0 | 0 |
| unused grid | 88 | 40 | 0 | 0 |
| yes/no text | 186 | 88 | 0 | 0 |

## Folder habits: the plan, written before the held-out run

Version 0.5.3 found 36% of the departures from a habit. The change that follows it compares a file with its folder, its type or the whole Drive, whichever has a clear habit. The two older sets were used to find out why mistakes were missed, so **neither of them is unseen for this change.** New sets were made, and this was written down and committed together with the program, the generator of the files and the scoring, before the held-out files existed:

- **The held-out sets** are drawn by [mixed_corpus.py](../benchmark/mixed_corpus.py) (120 Drives) and [new_rules.py](../benchmark/new_rules.py) (24 Drives). Their seed is the hash of the commit that has this plan in it, so nobody could choose it. Their fingerprints are committed before the first run.
- **Both versions are run on them once:** 0.5.3 and the new one. The program is not changed because of the result.
- **Everything that is flagged counts,** also a check that has nothing to do with what was planted. Deliberate exceptions that are flagged are false positives. What was "not judged" and is a mistake counts as missed. Weaker signs (`--hints`) count as nothing.

| | The new version is accepted if, on the same held-out files, |
|---|---|
| 1 | it finds at least 50% of the departures from a habit |
| 2 | its precision for habits is not lower than that of 0.5.3 |
| 3 | it finds no fewer broken rules than 0.5.3, and reports none that is not broken, here and in the older benchmark of rules |
| 4 | for both together, its precision is not lower and its recall is higher |

If 2, 3 or 4 fails, the old behaviour stays the default. If only 1 fails, that is said. The differences are given with 95% intervals, for which whole Drives are drawn.

### Why mistakes were missed

Every mistake that 0.5.3 missed without a rule, in the two older sets:

| Cause | Development | Held-out | What it is |
|---|---|---|---|
| Too few comparable files | 67 | 113 | A limit that can be moved: a folder or the whole Drive may have enough |
| More than 10% of the files do the same | 81 | 72 | Mostly the nature of the method: common is not the same as wrong |
| No baseline, because files could not be read at the first scan | 17 | 61 | A safeguard, kept. `learn --allow-incomplete` is the way around it |
| Rows beyond the row limit | 3 | 13 | Not read, and the report says so |
| No clear habit | 0 | 4 | The nature of the method |
| A flaw of the benchmark | 10 | 7 | Row heights that the stand-in for Google left out, and one mistake that was pushed beyond the row limit |
| **All** | **178** | **270** | |

No defect of the program was among them. Deliberate exceptions do not cause misses, but nearly all wrong flags.

### Result on the held-out Drives

120 Drives with 4,940 files, run once with each version.

| | 0.5.3 | New version |
|---|---|---|
| **Learned conventions:** precision | 74.0% (69.5% to 78.4%) | 76.6% (72.9% to 80.1%) |
| recall | 51.8% (45.6% to 57.3%) | 63.9% (57.9% to 69.3%) |
| F1 | 60.9% | 69.7% |
| right, wrong, missed | 1,228, 431, 1,144 | 1,516, 462, 856 |
| not judged, of 39,831 properties | 12,320 | 9,153 |
| missed ones that are "not judged" | 1,140 | 849 |
| **Explicit rules:** precision | 100.0% (100.0% to 100.0%) | 100.0% (100.0% to 100.0%) |
| recall | 99.6% (98.8% to 100.0%) | 99.6% (98.8% to 100.0%) |
| F1 | 99.8% | 99.8% |
| right, wrong, missed | 440, 0, 2 | 440, 0, 2 |
| not judged, of 2,081 properties | 50 | 50 |
| missed ones that are "not judged" | 2 | 2 |
| **Combined:** precision | 79.5% (75.2% to 83.5%) | 80.9% (77.5% to 84.1%) |
| recall | 59.3% (53.3% to 64.9%) | 69.5% (63.8% to 74.7%) |
| F1 | 67.9% | 74.8% |
| right, wrong, missed | 1,668, 431, 1,146 | 1,956, 462, 858 |
| not judged, of 41,912 properties | 12,370 | 9,203 |
| missed ones that are "not judged" | 1,142 | 851 |

The difference, new version against 0.5.3 on the same Drives, with 95% intervals:

| | Precision | Recall |
|---|---|---|
| Learned conventions | +2.6 points (+1.2 to +4.2) | +12.1 points (+10.0 to +14.7) |
| Combined | +1.4 points (+0.3 to +2.8) | +10.2 points (+8.5 to +12.3) |

| Criterion | Result |
|---|---|
| 1. At least 50% of the departures from a habit | Met: 63.9%. **0.5.3 also passes it here, with 51.8%** |
| 2. Precision for habits not lower | Met: 76.6% against 74.0% |
| 3. Rules: no fewer found, none wrongly reported | Met: 440 of 442 in both, no false positives. The older benchmark of rules gives the same numbers as before |
| 4. Combined: precision not lower, recall higher | Met: 80.9% against 79.5%, and 69.5% against 59.3% |

**What to make of it:**

- **The gain is about 12 points, not "36% to 64%".** 0.5.3 also does better on these Drives. A likely reason: in the older set 61 mistakes are in Drives that got no baseline because of unread files, and unread files are rarer here. The 36.0% was measured on other files and stays the published result of 0.5.3.
- **On the older held-out set the new version stays below 50%:** 36.0% became 48.1%, with precision 82.6% and then 83.9%. That set is not unseen any more.
- **There are more wrong flags in absolute numbers,** 462 instead of 431, for 288 more mistakes found. 434 of the 462 are deliberate exceptions. The other 28 are about the names of files that are not in their usual folder, 25 of them by mistake.
- **On the development sets precision did not always rise.** Habits: 74.2% to 75.4% in the mixed set, 90.2% to 89.8% in the older one. Combined: 82.8% to 82.6%, and 91.5% to 90.8%.
- **More than a third of the mistakes are still missed,** nearly all of them "not judged". That is a gap and no detection. In Drives with fewer than 12 files, 57 of 62 are missed.
- The two broken rules that were missed are in rows beyond the row limit. Both files are marked as read in part.

**Weaker signs** (`--hints`) are in none of these numbers. 225 of 283 were mistakes (80%), about as many as among the findings. They stay apart all the same: `rare_share` promises that nothing more common is reported, and this was no criterion of the plan. Nobody should take one benchmark with made-up mistakes as a reason to raise it for everybody.

**What was tried on the development sets and left out:** a higher `rare_share` for everybody, which alone gave less precise findings, a minimum of 4 files that agree instead of 5, and one file of a type as enough to lean on the whole Drive. Files that you name as a model were not built: a rule says the same, exactly.

| Format | Units | 0.5.3: tp, fp, fn | Precision, recall, F1 | New: tp, fp, fn | Precision, recall, F1 |
|---|---|---|---|---|---|
| Excel | 2,296 | 62, 26, 85 | 70.5%, 42.2%, 52.8% | 85, 32, 62 | 72.7%, 57.8%, 64.4% |
| Google Doc | 17,425 | 587, 217, 422 | 73.0%, 58.2%, 64.8% | 659, 209, 350 | 75.9%, 65.3%, 70.2% |
| Google Sheet | 10,815 | 337, 103, 348 | 76.6%, 49.2%, 59.9% | 438, 125, 247 | 77.8%, 63.9%, 70.2% |
| Google Slides | 5,321 | 129, 44, 188 | 74.6%, 40.7%, 52.6% | 199, 53, 118 | 79.0%, 62.8%, 70.0% |
| PowerPoint | 1,144 | 22, 8, 35 | 73.3%, 38.6%, 50.6% | 35, 10, 22 | 77.8%, 61.4%, 68.6% |
| Word | 2,830 | 91, 33, 66 | 73.4%, 58.0%, 64.8% | 100, 33, 57 | 75.2%, 63.7%, 69.0% |

| Files in the Drive | Units | 0.5.3: tp, fp, fn | Precision, recall, F1 | New: tp, fp, fn | Precision, recall, F1 |
|---|---|---|---|---|---|
| 1. under 12 | 1,447 | 0, 0, 62 | -, 0.0%, 0.0% | 5, 0, 57 | 100.0%, 8.1%, 14.9% |
| 2. 12 to 29 | 5,158 | 72, 17, 261 | 80.9%, 21.6%, 34.1% | 156, 34, 177 | 82.1%, 46.9%, 59.7% |
| 3. 30 or more | 33,226 | 1156, 414, 821 | 73.6%, 58.5%, 65.2% | 1355, 428, 622 | 76.0%, 68.5%, 72.1% |

| Property | Units | 0.5.3: tp, fp, fn | Precision, recall, F1 | New: tp, fp, fn | Precision, recall, F1 |
|---|---|---|---|---|---|
| bullets | 2,060 | 64, 30, 53 | 68.1%, 54.7%, 60.7% | 82, 31, 35 | 72.6%, 70.1%, 71.3% |
| color | 1,964 | 71, 13, 50 | 84.5%, 58.7%, 69.3% | 94, 15, 27 | 86.2%, 77.7%, 81.7% |
| dash | 3,209 | 96, 40, 105 | 70.6%, 47.8%, 57.0% | 126, 53, 75 | 70.4%, 62.7%, 66.3% |
| error | 1,507 | 38, 11, 50 | 77.5%, 43.2%, 55.5% | 50, 12, 38 | 80.7%, 56.8%, 66.7% |
| font | 4,511 | 177, 57, 85 | 75.6%, 67.6%, 71.4% | 206, 58, 56 | 78.0%, 78.6%, 78.3% |
| hidden | 4,590 | 120, 38, 183 | 75.9%, 39.6%, 52.1% | 162, 41, 141 | 79.8%, 53.5%, 64.0% |
| location | 1,483 | 31, 16, 49 | 66.0%, 38.8%, 48.8% | 31, 16, 49 | 66.0%, 38.8%, 48.8% |
| name | 4,922 | 175, 56, 95 | 75.8%, 64.8%, 69.9% | 198, 56, 72 | 78.0%, 73.3%, 75.6% |
| placeholder | 4,484 | 96, 58, 177 | 62.3%, 35.2%, 45.0% | 139, 58, 134 | 70.6%, 50.9%, 59.2% |
| quotes | 3,273 | 82, 26, 107 | 75.9%, 43.4%, 55.2% | 111, 27, 78 | 80.4%, 58.7%, 67.9% |
| size | 3,914 | 146, 37, 81 | 79.8%, 64.3%, 71.2% | 165, 45, 62 | 78.6%, 72.7%, 75.5% |
| spacing | 3,914 | 132, 49, 109 | 72.9%, 54.8%, 62.6% | 152, 50, 89 | 75.2%, 63.1%, 68.6% |

These three tables are about habits only.

| The mistake | Cases | Flagged by 0.5.3 | By the new version |
|---|---|---|---|
| a common mistake | 118 | 18 | 30 |
| all through | 1551 | 805 | 1019 |
| another numbering | 270 | 175 | 198 |
| beyond the row limit | 13 | 0 | 0 |
| in another folder | 80 | 31 | 31 |
| in one paragraph | 239 | 152 | 175 |
| one among several right ones | 101 | 47 | 63 |

| Right on purpose | Cases | Flagged by 0.5.3 | By the new version |
|---|---|---|---|
| a brand color | 20 | 13 | 15 |
| a checklist with its own marks | 23 | 16 | 18 |
| a folder with its own style | 380 | 54 | 50 |
| a folder with names of all sorts | 135 | 7 | 7 |
| a form with its own spacing | 59 | 40 | 41 |
| a letter in its own font | 61 | 47 | 52 |
| a name that others gave it | 52 | 21 | 21 |
| a no-break space before a unit | 57 | 38 | 41 |
| a poster in large type | 51 | 34 | 41 |
| a quotation with its own dash | 53 | 32 | 43 |
| a template that is meant to have it | 44 | 20 | 27 |
| an error that is explained | 24 | 11 | 12 |
| exempted by the owner | 37 | 0 | 0 |
| filed with its project | 14 | 5 | 5 |
| in the folder of templates | 133 | 49 | 42 |
| straight quotes in code | 35 | 16 | 19 |

### Rules about the newer checks

Nine checks came after the benchmark of rules was locked. [new_rules.py](../benchmark/new_rules.py) has files that break a rule about them, and files that only look like it. The program was not changed for this, so both versions give the same numbers. Held-out set: 24 Drives, 720 files, 1,811 of 1,864 found (97.2%), no false positives.

| Check | Values | tp | fp | fn |
|---|---|---|---|---|
| bullet color | 528 | 266 | 0 | 0 |
| heading without text | 343 | 162 | 0 | 0 |
| import comment | 192 | 101 | 0 | 0 |
| link without underline | 528 | 290 | 0 | 0 |
| narrow column | 192 | 89 | 0 | 0 |
| separator | 343 | 190 | 0 | 0 |
| several tab names | 343 | 158 | 0 | 0 |
| typed bullet | 528 | 202 | 0 | 53 |
| unresolved color | 720 | 353 | 0 | 0 |

All 53 misses are a single line that starts with a typed dash. That is [a known limit](requirements.md): one such line can be anything, so it takes two. The first run on the development set also missed every narrow column, because the stand-in for Google left out the widths. That was repaired before the held-out set was made. The cases come from the author of the checks, and each is clear-cut, so this shows that the checks work, and not how they do on the odd cases of real files. The sets are not added to the 97.9% above.

## How it was made

- **The answer key is independent of the tool.** [corpus.py](../benchmark/corpus.py) decides which files get a mistake, writes that down, and knows none of the tool's limits. It does not import the tool, and a test enforces that. [render.py](../benchmark/render.py) then makes real Office files and answers in Google's format.
- **The tool runs as a user would run it:** its command line, against an in-memory Google Drive, and its JSON report is compared with the key.
- **A mistake is a departure from the owner's house style,** however small the Drive is and however many files share it. That is stricter than what the tool promises: it stays silent if there are too few files, and about anything that more than 10% of the files do.
- **Hard cases are in it:** small Drives, mistakes shared by many files, folders with their own style, code with straight quotes, templates, letters, exemptions, rules against the majority, unread files, sheets beyond the row limit, one wrong place in a file that is otherwise right.
- **Two sets.** The development set was used while the tool was repaired. The held-out set has other words, fonts, sizes, bullets, seeds and mixes of mistakes. Its fingerprint was committed in [holdout.lock.json](../benchmark/holdout.lock.json). It was first run when the program was finished, and nothing was changed because of its result. One crash was repaired later, after [a scan of a real Drive](testing.md#found-by-the-first-scan-of-a-real-drive-with-this-version). The results stayed the same.

### What was changed because of the development set

- The first version measured 89.2% precision and 57.1% recall. The made-up files lacked a color that Google always sends, and the program had defects that are listed in [testing](testing.md#defects-found-while-repairing).
- Later the word lists were shortened, and a first scan with unread files stopped becoming the baseline. The second change *lowers* recall, because one Drive with unread files is no longer judged by its baseline at all. It stays, because a baseline with unknown gaps is worse.

### Not scored

- "File format" findings. Every Office file here is the odd one out, so they would prove nothing.
- Properties the tool doesn't check in a format, such as text size in slides.
- Files the made-up Google refuses to give. They are counted apart: 8 of 8 were disclosed in the held-out set.

### A flaw that was kept

The stand-in for Google left out the row heights of Google Sheets, so in the first two sets a wrong row height there counts as missed. Repairing it would have changed the published results of a set that was meant to be measured once. It was repaired for the benchmark of rules only.

## What this does not show

- **These files are synthetic,** and simpler than real ones. Real Drives mix languages, templates and old habits.
- **The same author (and AI co-author) made the tool and the benchmark.** The key is independent of the code, but not of the author's idea of what matters.
- **How common mistakes are is made up.** Precision depends on it: in a Drive with fewer mistakes, more of the flags are wrong.
- **The first held-out set has 16 Drives.** Rows with few cases say little.
- **The limits (10 files, 60%, 10%) are conventions.** They were not optimized on either set.
- **How often a correction is right on real Google files.** That has not been measured. The two benchmarks are about finding, not about changing. [The plan for a real test](live-test.md)
- **It is not a validation in the regulatory sense.**

## Speed

On an Apple silicon Mac, the held-out set took 3.5 seconds for 773 files, with the files listed in a second order for some Drives, and at most 152 MB of memory. That leaves out Google, which sets the pace in practice: the first scan of about 1,100 real files, 325 of them spreadsheets, took about 20 minutes. Later scans read only what changed.
