# What is covered, and how well

One row for each kind of requirement a person can have about their files. "Rule" means that you write down what is right, "learned" that most of your files decide, and "heuristic" that the program recognizes something by its looks and can be wrong. Every correction needs your approval of that one change.

| | |
|---|---|
| **Detected: yes** | Google's interface or the file says it plainly |
| **Detected: in part** | Only some forms can be seen, or it takes a guess. The last column says which |
| **By hand** | It gets a row with the reason, and the tool never changes it |

## Colors

| Requirement | Check | Files | Detected | Corrected | Basis | Limits and wrong guesses |
|---|---|---|---|---|---|---|
| Colors that are not Google's become the nearest one | `text color`, `highlight color`, `cell color` | all | yes | in Google files | rule (`use` names the color) or learned | "Nearest" is by eye-based distance (CIELAB). Two colors with different meanings can have the same nearest one |
| Color of bullets | `bullet color` | Docs, Slides | yes | by hand | rule, learned | Google sets it only together with the text of the line |
| Colors that nobody defined, or that belong to a theme | `unresolved color` | Google files | in part | by hand | heuristic | Seen: a theme color that is none of Google's, a theme color without a definition, and a color that is set to nothing. A color that is simply inherited is not reported, because that is the normal state of text. Docs gives theme colors as plain colors, so there they count as `text color` |
| Link color | `link color` | all | yes | in Google files; the link stays | rule, learned | The blue of Google's menu is `#1155cc`. Without a rule, your most common color decides. In a cell only a link of the whole cell counts |
| Links that do not look like Google's | `link without underline` | Google Docs, Slides | yes | by hand | rule | Google's own link is blue `#1155cc` and underlined. The color has a check of its own |
| Conditional formatting | `conditional formatting color` | spreadsheets | yes | by hand | rule, learned | The rule is never removed or changed. What a color in it means is only known to you |

## Text

| Requirement | Check | Files | Detected | Corrected | Basis | Limits and wrong guesses |
|---|---|---|---|---|---|---|
| Hidden characters | `hidden character` | all | yes, 14 kinds | in Google files | rule, learned | Left alone: joiners in Persian, Hindi or emoji, direction marks in right-to-left text, zero-width spaces in Thai. So are no-break spaces before `:` or `%`, or in 10 000, as French and others write them. By hand: those that indent a line |
| Fonts | `font`, `font of empty cells` | all | yes | in Google files | rule, learned | A font you hardly use comes first in the report. Why a font is there, such as an old export, can't be known |
| Arrows | `arrow` | all | yes | in Google files | rule, learned | By hand: arrows in code and formulas, arrows to the left, and `=>`, unless your rule says what it stands for |
| Typed bullets | `typed bullet` | all | in part | by hand | heuristic | A bullet sign at the start of a line. Letters and signs that also mean something else (`-`, `+`, `o`, ✓) count only on two lines in a row, so a list of one is missed |
| Bullet symbols by level | `bullet` | documents, slides | yes | by hand | rule, learned | Google can only set whole sets of bullets, and would rebuild the list |
| Dividing lines that are not real ones | `separator` | Google Docs | in part | by hand | heuristic | Seen: paragraph borders, empty tables of one cell, typed lines such as `-----`. `____` counts as a place to write in. Not seen: drawings and pictures of a line. No program can insert Google's horizontal line |
| Headings that hold no words | `heading without text` | Google Docs | yes | yes, to Normal text | rule, learned | A line, a picture or nothing in a heading style. By hand if there are spaces too. Headings with words are never touched, and an outline is not reorganized |
| Long headings | `long heading` | documents | yes | by hand | learned, rule | Length proves nothing, so this is only a hint |
| Tab names | `tab name`, `several tab names` | Google Docs | yes | yes; with several tabs only the first | rule; for one tab also learned | Two tabs of one document never get the same name |
| Tags such as [TBD] in the text | `placeholder` | all | yes | by hand | rule, learned | |

## Spreadsheets

| Requirement | Check | Detected | Corrected | Basis | Limits and wrong guesses |
|---|---|---|---|---|---|
| X, yes/no, TRUE/FALSE, +/- that could be checkboxes | `yes/no text` | in part | yes, if one word means yes and at most one means no | heuristic | Only a column that holds nothing else. The cells keep their words, so formulas see no difference. By hand: two spellings, `+`, no heading above, words TRUE and FALSE, formulas, lists of choices, merged cells |
| Errors | `error cell` | yes | by hand | rule, learned | Results such as `#REF!`, and the same as typed text, and a cell that only says ERROR |
| Empty rows and columns after the data | `unused grid` | yes | yes, by deleting them | rule, learned | Gaps inside the data stay. A formula that shows nothing counts as used. By hand: if a color, note, rule for cells or colors, filter, table, pivot table, group, named or protected area, chart or formula reaches there, if a formula could give another result with fewer rows, or if the tab holds something the program does not know. Results and all these structures are compared afterwards. Not visible to a program: floating pictures, and other files that read this one |
| Row height | `row height` | yes | yes | rule, learned | Google does not say what the normal height of a tab is. With a rule that allows 20 and 21 px, the untouched rows of the tab decide, and if they don't, it is by hand |
| Columns narrower than their heading | `narrow column` | in part | yes, wider only | heuristic | The heading is the first row with two texts or more. Google does not tell how wide a text is, so the width is estimated. A heading that runs on over empty cells is not cut |
| Notes of the Excel import | `import note` | yes | yes, only that sentence | rule, learned | Your own words in the note stay. If the end of the sentence is not clear, it is by hand |
| The same as a real comment | `import comment` | yes | by hand | rule, learned | Only the author can edit a comment, and deleting it takes the replies along. Resolved comments are left out |

## Names

| Requirement | Check | Detected | Corrected | Basis | Limits and wrong guesses |
|---|---|---|---|---|---|
| Your way of naming | `name style`, `name separator`, `name numbering`, `dash in name` | yes | yes | rule, or learned from each folder | `learn_since` leaves old files out of what is learned. "Report 12" and "Boeing 737" are not taken for numbers of a series, unless your rule names that way of numbering. Known ways: `#1`, `- #1`, `- 1`, `(1)`, and `#1` without a space before it |
| Unusual marks: `*`, [TBD], (TBI), Copy of, draft | `name marker` | yes | signs and tags such as [TBD] yes. Words, and tags that can belong to a title such as (USA), by hand | learned, or a rule | No mark is wrong by itself. It is reported if few of your files have it |
| Extra spaces, Office extensions | `name spacing`, `name extension` | yes | yes | learned, rule | |
| Place and duplicates | `location`, `duplicate name` | yes | place yes, duplicates by hand | rule, learned | |

## Where it is, and how it is tested

| Part | Code | Tests |
|---|---|---|
| Characters, names, typed bullets | [text.py](../drivenorm/text.py) | `test_words`, `test_requirements` |
| Replacements | [words.py](../drivenorm/normalize/words.py) | `test_words`, `test_requirements` |
| Documents and slides | [gdoc.py](../drivenorm/readers/gdoc.py), [gslides.py](../drivenorm/readers/gslides.py), [models.py](../drivenorm/normalize/models.py) | `test_edits`, `test_requirements` |
| Spreadsheets | [cells.py](../drivenorm/readers/cells.py), [gsheet.py](../drivenorm/readers/gsheet.py), [book.py](../drivenorm/normalize/book.py) | `test_files`, `test_requirements` |
| Colors | [colors.py](../drivenorm/colors.py) | `test_requirements` |
| Rules and their contradictions | [rules.py](../drivenorm/rules.py), [conflicts.py](../drivenorm/conflicts.py) | `test_third_audit`, `test_requirements` |

Whose files are looked at, how instances are decided one by one, and what a formula may give afterwards is tested in `test_fifth_audit` and `test_normalize`.

In `test_requirements`, each correction goes through the same four tests: `test_what_keeps_to_the_rule_is_not_mentioned`, `test_what_breaks_it_is_found_with_this_proposal`, `test_approved_it_is_changed_and_checked` and `test_rejected_it_stays_and_is_not_proposed_again`. The tests after them hold the exceptions. All of it runs against a simulated Google. [What that can't show](testing.md#what-the-tests-cant-show)

## Not covered

- Reorganizing an outline, rewriting text, or judging whether content is right.
- Finding out where a file came from, such as a former Excel or Word file.
- Pictures, drawings, charts, equations and page layout.
