# Putting files right

`check` reports. `review` and `apply` can also repair, one approved change at a time. Nothing in your files changes before you have said yes to that exact change and started `apply` yourself.

```mermaid
flowchart TD
    A[review<br>reads the files] --> B[Proposals, saved<br>on your computer]
    B --> C[Temporary Google Sheet]
    C --> D{{You decide<br>each change or group}}
    D --> E[preview<br>shows what would happen]
    E --> F{{You run apply<br>with the preview's code}}
    F --> G{File still as<br>it was proposed?}
    G -->|no| H[out of date:<br>proposed anew]
    H --> C
    G -->|yes| I[Change it in place]
    I --> J{Read again:<br>exactly as expected?}
    J -->|yes| K[applied and verified]
    J -->|no| L[failed: said in the Sheet]
    K --> M{Everything<br>settled?}
    M -->|yes| N[Sheet goes to the trash]
    M -->|no| C
```

The six-sided boxes are yours. No other step can stand in for them.

## Step by step

```bash
drivenorm learn                                  # once: what is normal in your Drive
drivenorm review --all                           # or a link, or --folder PATH
#   decide in the Sheet it links to
drivenorm preview                                # changes nothing, and gives a code
drivenorm login client_secret.json --write       # once, before the first apply
drivenorm apply --confirm CODE
```

- `review --rules-only` leaves out what is merely unusual and proposes only what your own rules ask.
- `review --renew` proposes anew what is out of date, failed or in conflict. New rows start undecided.
- `review --give-up` drops the review and its Sheet. Your files stay as they are.
- `history` lists what was done to which file, and the new ID of each converted file.

## Deciding

The tab Changes has one row for each change: the file, the value now, the proposed value, the place, how many places, the evidence, and whether your rule or the baseline asks for it.

| Choice | Meaning |
|---|---|
| Approved | Make exactly this change. |
| Rejected | Leave it, and don't propose it again. |
| Later | Not now. It stays open, even when its group is approved. |
| Done by hand | You did it yourself. The file is read to check that this very place is no longer as it was. If you also reworded another place that you had rejected, it can be taken for this one. Then choose Rejected. |
| *(empty)* | Not decided. This is never an approval. |

The tab Groups decides all changes of one kind, or of one file, at once. A decision about a single change comes first. If two groups say different things about a change, it stays undecided.

**The Sheet is only a form.** What a change is and does is read from your computer, never from the Sheet. A row in which anything but the decision was edited, or that is missing or there twice with different answers, counts as undecided, and `preview` says so. You can sort and filter.

**An approval is for one change.** Its ID is made from the file, the file's content at that time, the places, the old value and the new one. If any of these differs, it is another change with another ID.

**The code** from `preview` stands for your decisions at that moment. If one of them changes afterwards, `apply` stops and asks for a new preview. If your rules or your baseline change, the review has to be started again. Only what an interrupted run had begun is still finished.

## What it can change

| | Google Docs | Google Sheets | Google Slides |
|---|---|---|---|
| Dashes, quotes, arrows, box symbols, hidden characters | yes | yes, in cells with typed text | yes |
| Font | yes | yes, also of empty cells | yes |
| Text size | body text | yes | |
| Text, highlight, cell and link color | yes | yes, if set on the cell itself | yes |
| Line spacing, tab names | yes | | |
| Headings that hold only a line, a picture or nothing | to Normal text | | |
| Row height, columns narrower than their heading | | yes | |
| Excel import notes | | yes, only that sentence | |
| Columns of X or yes and no | | to checkboxes; the cells keep their words | |
| Empty rows and columns after the data | | deleted | |
| File name, folder | yes | yes | yes |

File name and folder are also changed for Word, Excel and PowerPoint files. Their content is not, unless you approve a conversion.

## What it leaves to you

These get a row too, with the reason. Choose "Done by hand" or "Rejected".

- Placeholders, error cells, long headings, duplicate files, bullets, dividing lines, theme colors, comments of an Excel import, colors in conditional formatting. What belongs there is yours to know, or Google's interface has no safe way to set it.
- Columns of answers that mix spellings or hold formulas, and empty rows that a formula, filter, chart or named area still uses. [Each check and its limits](requirements.md)
- A rule that allows several values, or only says what not to use.
- Text where the right replacement is not certain. "closed—shut" becomes "closed - shut". A dash with a space on one side only, a minus sign in a formula, or an apostrophe at the start of a word is not guessed at.
- Text made by a formula, text that a list of choices uses, a link or a smart chip.
- Characters inside a web address, e-mail address, file path or code, and a hyphen between two numbers: 10 - 5 may be a sum.
- Text that is too long to be shown whole in the Sheet.
- Text that an open comment is about, files with open suggestions, and boxes in Slides that fit their text to its size.
- Rows whose text would no longer fit.
- A new name that another file in the folder has.
- A move from or to a shared folder, because a file takes over who can open it.
- Files that are locked or belong to someone else.

A file that you share can be changed, and its row says that others will see it.

## How a change is made safe

1. The file is read again. If anything in it differs from what was proposed, the change is **out of date** and is not made.
2. The tool works out what the whole file has to look like afterwards, and saves that first.
3. Everything approved in one file goes to Google in one request, which Google carries out as a whole or not at all. For Docs and Slides the request names the version it is meant for, and Google refuses it if someone has edited the file since.
4. The file is read once more and compared with step 2: its text, formatting, structure, formulas and open comments. Only then is a change **applied and verified**.
5. If the answer gets lost, or the computer stops, the next run looks at the file first. It never makes a change twice.

In Sheets, a formula that looks up or compares a changed text can give another result. Then the text is put back, unless someone has typed there in the meantime, and the change has failed.

Two changes in one place are a **conflict**, and neither is made. Only one `review` or `apply` runs at a time.

## Office files

Your Drive's habit can be Google files. Then each Word, Excel or PowerPoint file gets a proposal to convert it, and changes to its content wait for that.

1. The file is checked for anything a conversion might lose. **It is converted only if it consists of parts on a short list.** Pictures, charts, comments, tracked changes, text boxes, equations, macros, speaker notes, page numbers and other fields, hidden text, rows, tabs or slides, landscape pages, merged table cells, links in cells, conditional formatting, filters and much else are not on it. Then the row says what was found, and the file is left to you.
2. Google makes a Google file from it, next to it. Its name starts with "CONVERTING - " until it is finished.
3. The two are compared. Word: text, headings, lists, tables, links, fonts, sizes, colors, bold and the like, and alignment. Excel: tabs, values, formulas, number formats, merged cells, frozen rows, fonts and colors. PowerPoint: text, links, fonts and highlights. A color that comes from the theme of an Office file only has to arrive as some color, because Google has no such themes.
4. Your approved changes are made in the new file and checked. Fonts, sizes and highlights are then changed everywhere in the file, and the row says so. For other looks, review the new file again.
5. The Office file is read once more. If it is still the same, it goes to the trash, and the new file gets its name.

If anything fails before step 5, the new file goes to the trash and the Office file stays. If the run is cut off, the next one goes on or starts over, and never leaves two finished files. If someone has worked in the unfinished file, or it can't be compared, both are kept and you are told. The one you keep needs a name without "CONVERTING": until then the tool passes over it.

**What changes for you:** the Google file has a new link and a new creation date. Links to the old file lead to the trash. Shared files and files with comments, open or resolved, are not converted.

**What is not compared:** page breaks and layout, borders, column widths, tab colors, colors of rows or columns without cells, and in slides positions, sizes and colors. Look at a converted file while the old one is still in the trash.

## Rejections

A rejection is kept on your computer, for this Google account. The same change is not proposed again as long as the text there, the replacement and your rule stay the same. If the same text is in the file several times, the rejection is for that one of them, and it is asked again if their number changes. Everything else in that file is still proposed.

```bash
drivenorm rejections                 # all of them, with their IDs
drivenorm rejections --allow ID      # propose this again
drivenorm rejections --allow-all     # forget them all
```

For a file that is meant to look different, an [exemption](../examples/rules.toml) in your rules is simpler.

## When the Sheet goes away

It is moved to the trash when all of this is true:

- Every row is applied and verified, rejected, done by hand and checked, or replaced by a newer row.
- All of that is saved on your computer.
- The decisions, read once more, are still the same.
- The file with that ID is yours, carries this review's mark and has the three tabs it was made with.

If one row is undecided, put off, failed or out of date, the Sheet stays. If you added a tab, it stays too.

The baseline is not learned again by any of this. A file that you left as it is does not become normal.

## Taking something back

| What | How |
|---|---|
| A change in a Google file | Open the file and choose File > Version history |
| A new name or folder | `history` lists the file. Rename or move it back in Drive |
| A converted Office file | Restore it from Google's trash within 30 days, and delete the Google file |
| The permission to change files | `drivenorm logout-write`, and myaccount.google.com/connections |

While a review is open, the old and new values are in the Sheet and on your computer. When it is finished, the texts are deleted there, and what remains is which file, which kind of change, when, and the outcome.

## Limits

- **It has not changed a real Google file yet.** Everything here was tested against a simulated Google that follows Google's documentation. Try it on a few unimportant files first. [What the tests can't show](testing.md#what-the-tests-cant-show)
- Google Sheets has no way to refuse an edit because the file changed a moment ago. The cells that get another text are read once more right before. If someone types into such a cell in the split second after that, what they typed is lost, and only the version history has it. If they type in any other cell, it is kept, and the change is called failed although it may have been made.
- The whole file is compared, but not everything in it is visible to a program: page layout and the look of line ends are not.
- The trash is Google's. If you empty it, or after 30 days, an Office file is gone.
- It is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11, clinical or diagnostic work).
