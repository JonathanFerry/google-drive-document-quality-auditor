# Putting files right

`check` reports. `review` and `apply` can also repair, one approved change at a time. Nothing in your files changes before you have said yes to that exact change and started `apply` yourself.

```mermaid
flowchart TD
    A[review<br>reads the files] --> B[Proposals, saved<br>on your computer]
    B --> C[Temporary Google Sheet]
    C --> D{{You decide each instance,<br>or a whole file}}
    D --> E[preview<br>shows what would happen]
    E --> F{{You run apply<br>with the preview's code}}
    F --> G{File still as<br>it was proposed?}
    G -->|no| H[out of date:<br>proposed anew]
    H --> C
    G -->|yes| I[Change it in place]
    I --> J{Read again:<br>exactly as expected?}
    J -->|yes| K[applied and verified]
    J -->|no| L[not verified:<br>said in the Sheet]
    K --> M{Everything<br>settled?}
    M -->|yes| N[Sheet goes to the trash]
    M -->|no| C
```

The six-sided boxes are yours. No other step can stand in for them.

## Step by step

```bash
drivenorm learn                                  # once: what is normal in your Drive
drivenorm review --folder "My Folder"            # or a link, or --all
#   decide in the Sheet it links to
drivenorm preview                                # changes nothing, and gives a code
drivenorm login client_secret.json --write       # once, before the first apply
drivenorm apply --confirm CODE
```

- `review --rules-only` leaves out what is merely unusual and proposes only what your own rules ask.
- `review --renew` proposes anew what is out of date, failed, not verified or in conflict. New rows start undecided.
- `review --give-up` drops the review and its Sheet. Your files stay as they are.
- `history` lists what was done to which file, and the new ID of each converted file.

## Deciding

![The review Sheet for two made-up files](images/review-sheet.svg)

**Take one folder at a time.** One row for each instance adds up: a colorful spreadsheet can have thousands of colored areas, and each is a row. FILES decides all rows of a file at once.

The tab **FINDINGS** has one row for each instance. Two dashes in one sentence are two rows. A stretch of text in another font is one row, also if it runs over several paragraphs.

| Column | Says |
|---|---|
| File | The name, as a link. If two files have the same name, also the folder |
| Issue | What it is, and which one of how many in this file |
| Location | Where, with the first words. The link opens the tab, cell, slide or heading. Google Docs has no link to a paragraph, and the tool does not put bookmarks into your files to get one |
| Why flagged | Your rule, or what your other files do, with the numbers |
| Proposed fix | Exactly what is there and what would be, with anything you should know. After `apply` it starts with the outcome, such as [Applied and verified] |
| Decision | Your choice |

| Choice | Meaning |
|---|---|
| Pending | Not decided. This is never an approval. |
| Approve | Make exactly this change. It is missing where a program can't make it. |
| Reject | Leave it, and don't propose it again. |
| Manual review | Not now. It stays open, whatever is decided for the file. |
| Done manually | You did it yourself. The file is read to check that this very place is no longer as it was. If you also reworded another place that you had rejected, it can be taken for this one. Then choose Reject. |

The tab **FILES** has one row for each file: how many findings, how many of them are unresolved, and a decision for all that are still Pending. **Approve remaining** and **Reject remaining** never change a decision that you made in FINDINGS. Approve remaining leaves out what needs a look of its own: converting an Office file, deleting empty rows and columns, making checkboxes, and what only you can do. If the file gets new proposals, its decision goes back to Pending.

A row that says Approve without [Applied and verified] has not been applied. The program writes in front of the fix and never in the column Decision, so a row that was decided in FILES still says Pending there. What was rejected through FILES stays rejected until you choose something else in its own row.

**The Sheet is only a form.** What a change is and does is read from your computer, never from the Sheet. A row in which anything but the decision was edited, or that is missing or there twice with different answers, counts as undecided, and `preview` says so. You can sort and filter. Hidden are a column with the ID of each row, and a tab with help and the ID of the review.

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

These get a row too, with the reason. Choose "Done manually" or "Reject".

- Placeholders, error cells, long headings, duplicate files, bullets, links without an underline, dividing lines, theme colors, comments of an Excel import, colors in conditional formatting. What belongs there is yours to know, or Google's interface has no safe way to set it.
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
- Files that are locked. Files that belong to someone else, or that are not in your own My Drive, are not even proposed.

A file that you share can be changed, and its row says that others will see it.

## How a change is made safe

1. The file is read again. If anything in it differs from what was proposed, the change is **out of date** and is not made.
2. The tool works out what the whole file has to look like afterwards, and saves that first.
3. Everything approved in one file goes to Google in one request, which Google carries out as a whole or not at all. For Docs and Slides the request names the version it is meant for, and Google refuses it if someone has edited the file since.
4. The file is read once more and compared with step 2: its text, formatting, structure, formulas and open comments. Only then is a change **applied and verified**.
5. If the answer gets lost, or the computer stops, the next run looks at the file first. It never makes a change twice.

**Failed** means that nothing was changed. If a change may have been made and the file is not what it should be, the row says **NOT VERIFIED** and what to look at. Neither counts as settled.

In Sheets, the result of every formula is compared exactly, spaces, upper case, type and errors included. One may only differ if the approved change has to cause just that, such as `=A1` where A1 was changed. If any other result is different, the text is put back, unless someone has typed there in the meantime, and the change is not called done.

Two changes in one place are a **conflict**, and neither is made. Only one `review` or `apply` runs at a time.

## Office files

Your Drive's habit can be Google files. Then each Word, Excel or PowerPoint file gets a proposal to convert it, and changes to its content wait for that.

1. The file is checked for anything a conversion might lose. **It is converted only if it consists of parts on a short list.** Pictures, charts, comments, tracked changes, text boxes, equations, macros, speaker notes, page numbers and other fields, hidden text, rows, tabs or slides, landscape pages, merged table cells, links in cells, conditional formatting, filters and much else are not on it. Then the row says what was found, and the file is left to you.
2. Google makes a Google file from it, next to it. Its name starts with "CONVERTING - " until it is finished.
3. The two are compared. Word: text, headings, lists, tables, links, fonts, sizes, colors, bold and the like, and alignment. Excel: tabs, values, formulas, number formats, merged cells, frozen rows, fonts and colors. PowerPoint: text, links, fonts and highlights. A color that comes from the theme of an Office file only has to arrive as some color, because Google has no such themes.
4. Your approved changes are made in the new file and checked. Fonts, sizes and highlights are then changed everywhere in the file, and the row says so. For other looks, review the new file again.
5. Both files are read once more, also when an interrupted run goes on: is the new one still yours, in the same folder, of the right type and exactly as checked, and is the Office file unchanged? Only then does the Office file go to the trash, and the new one gets its name.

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

- Every row is applied and verified, rejected, done manually and checked, or replaced by a newer row.
- All of that is saved on your computer.
- The decisions, read once more, are still the same.
- The file with that ID is yours, is in your own My Drive, carries this review's mark and has the tabs it was made with.

If one row is undecided, put off, failed or out of date, the Sheet stays. If you added a tab, it stays too.

If you moved the Sheet out of your own My Drive, or gave it to someone else, it is not read and not touched. Others may be able to decide in it there. `preview` and `apply` stop and say so. Move it back to go on, or give the review up: then the Sheet stays where it is.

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

- **It has not changed a real Google file yet.** Everything here was tested against a simulated Google that follows Google's documentation. Try it on a few unimportant files first. [What the tests can't show](testing.md#what-the-tests-cant-show), and [the plan for a real test](live-test.md)
- **Google cannot tie a change to the owner or the folder of a file.** The program looks both up right before each attempt and stops if anything is different or unclear. Between that look and the change there is still a moment, usually well under a second. If someone gives the file away, moves it or moves its folder in just that moment, the change can still arrive. A folder that has another name or place than the one you approved gets nothing. After a move, the folder is looked at once more. If it is no longer yours, the row says NOT VERIFIED and where to look, and the program does not move the file again. For the text of Docs and Slides, Google itself refuses a change to another version.
- If a file that a conversion made has left your My Drive, the program leaves it where it is and tells you. The same goes for an Office file in the trash that is no longer yours: restore it yourself.
- Google Sheets has no way to refuse an edit because the file changed a moment ago. The cells that get another text are read once more right before. If someone types into such a cell in the split second after that, what they typed is lost, and only the version history has it. If they type in any other cell, it is kept, and the change is called not verified. Putting a text back has the same gap of a split second. A formula in a tab that was not read to its end can't be compared, so texts in such a file are by hand until you raise `--max-rows`. Don't work in a spreadsheet while `apply` runs.
- The whole file is compared, but not everything in it is visible to a program: page layout and the look of line ends are not.
- If an interrupted change still has to be checked and the review Sheet has left your My Drive, the review can neither go on nor be given up until the Sheet is back.
- The trash is Google's. If you empty it, or after 30 days, an Office file is gone.
- It is a personal tool. It has not been validated for regulated use (GxP, 21 CFR Part 11, clinical or diagnostic work).
