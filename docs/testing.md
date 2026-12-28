# Testing

```bash
pip install -e '.[dev]' -c constraints.txt
pytest -n auto                  # everything, less than a minute
pytest --cov                    # with branch coverage
python -m benchmark.run --check # the development benchmark
python -m benchmark.rules_run --check
```

No test needs an account, a sign-in or the network. Google is replaced at the edge by an in-memory Drive that can be told to fail ([support.py](../tests/support.py)). Everything between it and the printed report is the real program.

## Strategy

| What | How | Files |
|---|---|---|
| The counting | Small collections on both sides of every limit: 9 and 10 files, 59% and 60%, 10% and 11% | `test_statistics` |
| Failures | Errors at every step: lost replies, limits, crashes, a full disk, damaged databases, two runs at once | `test_reliability` |
| The formats | Office files written by LibreOffice, not by the library that reads them, and the same content in both formats, which must give the same facts | `test_readers` |
| Hostile input | Zip bombs, XML entities, stray cells, formulas, codes for the terminal | `test_readers`, `test_wording` |
| The words | What findings and summaries claim, letter by letter | `test_wording` |
| Changing files | A second stand-in keeps documents as letters with a look each, carries out Google's requests by its own rules, and refuses wrong positions and versions ([workspace.py](../tests/workspace.py)). On 180 made-up files, what the tool expects and what that stand-in makes of its requests have to be the same, letter by letter | `test_edits` |
| The way from review to apply | Every step cut off, lost replies, files changed at the worst moment, edited Sheets, two runs at once, wrong permissions | `test_normalize`, `test_files` |
| Every defect found | A test that failed before the repair | `test_scope_review`, `test_audit_regressions`, `test_review`, `test_second_review`, `test_third_audit`, `test_fourth_review`, `test_fifth_audit`, `test_sixth_review`, `test_sixth_writes` |
| Which files count | Every way of leaving My Drive, unclear answers, and every request that changes a file | `test_scope` |
| Waiting files, and this tool's own Sheets | A file leaves between the listing and its turn, in every way, for every kind of file and before each part of a spreadsheet. The Sheets leave before, during and at the end of a run | `test_queue_scope` |
| What `review` reads | Each request for a document, spreadsheet, presentation or Office file, and for its comments, comes right after a look at owner and folders, also in a new attempt | `test_review_reads` |
| What `apply` reads | The same, before and after a change, and for what was done by hand. The file leaves after each single request that reads or changes it: nothing more is asked of it, and nothing is done twice | `test_apply_reads` |
| Requests for this tool's own Sheets | Each one, to read or to write, comes right after a look at owner and folders. The Sheet leaves after the first, second and later requests | `test_own_sheets` |
| Links in a report | What Google holds as the link of each cell after all requests: tab, heading, cell, slide, or the file | `test_own_sheets` |
| Releases | Each required job missing, running, failed, skipped or cancelled, runs of other commits, no answer | `test_release` |
| Privacy | What the guard finds and lets through, and where the program does not save | `test_privacy` |
| Each kind of requirement | Kept to, broken, approved, rejected, and the exceptions. [What is covered](requirements.md) | `test_requirements` |
| Replacing characters | What becomes what, and what is left alone because it may mean something else | `test_words` |
| The plan for real Google | Carried out in the simulation, to see that its script and its steps work | `test_live_plan` |
| Saving | The program waits until the disk has what was saved. The other tests don't wait, because Windows needs too long for it | `test_durability` |
| The project itself | The documents' numbers, links, limits and demo output are checked against the code and the benchmark | `test_project` |

To see whether the tests notice mistakes, single operators and numbers in the code were changed at random and the tests run on each change. The first sample caught 70 of 110. After tests were added for what had slipped through, new samples caught 142 of 160. Some of the remaining changes make no difference to any result.

CI adds the oldest supported versions of the dependencies, known vulnerabilities, the built package in a clean environment, the tests from the source distribution, and a search for private data in every version of every file.

## What the tests can't show

- **Google itself.** The fake Drive answers the way Google's documentation and earlier real runs say. Reading was also tried on a real Drive of about 1,100 files. Writing the report as a Google Sheet was tried once on that Drive, and every row arrived. Lost replies and interruptions while writing have only been tested against the fake.
- **Whether a real Google file comes out right.** `apply` has never been run against Google. That needs a separate Google account with files that may be damaged. [The plan for it](live-test.md) is ready. The stand-in follows Google's documentation, and Google does things that are not in it. If it does something unexpected, the comparison after writing should notice, but that too has only been tested with the stand-in.
- **How often it is right on real files.** See [validation](validation.md) for made-up ones.
- **Every file that Word, Excel and PowerPoint can produce.** The fixtures come from LibreOffice, python-docx, openpyxl and python-pptx.

Left out of the 95% coverage target is nothing. What is uncovered is mostly rare shapes of files and answers.

## Defects found after 0.5.2

| Defect | Tests |
|---|---|
| `review` looked at owner and folders once, and not again before its other requests and new attempts. Of the 60 tests in `test_review_reads`, 53 fail with the code of 0.5.2 | `test_a_file_that_leaves_before_a_new_attempt_is_not_read`, `test_a_folder_that_leaves_between_two_reads`, `test_a_spreadsheet_that_leaves_before_its_cells_are_read` |
| `apply` did not look again before a new attempt to read, nor before some of its later reads, nor before it looked for what was done by hand. Of the 185 tests in `test_apply_reads`, 137 fail without the correction | `test_a_file_that_leaves_before_a_new_attempt_is_not_read_or_changed`, `test_done_by_hand_in_a_file_that_left_is_not_read`, `test_whatever_the_moment_nothing_more_is_asked_of_it_and_it_can_go_on` |

## Defects found by the audit of 0.5.1

Of the 84 tests in `test_own_sheets`, 67 fail with the code of 0.5.1.

| Defect | Tests |
|---|---|
| The review Sheet and reports were read without a new look at owner and folders, also in a new attempt | `test_every_request_for_a_report_comes_right_after_a_look`, `test_every_request_for_a_review_comes_right_after_a_look`, `test_a_new_attempt_to_read_looks_again`, `test_decisions_are_not_read_from_a_sheet_that_left_a_moment_ago` |
| In a report only the name of the file was a link | `test_the_location_opens_a_heading_or_tab_of_a_document`, `test_the_location_opens_the_cell_or_the_tab_of_a_spreadsheet`, `test_the_location_opens_the_slide` |

## The defect found in 0.6.0

It was reported after the release. The tests are in `test_moved_files`. A reviewer (an AI agent that did not write the repair) then looked at it twice, and the last four rows are from there.

| Defect | Tests |
|---|---|
| Files that moved after `learn` were counted in the folder where they had been, and the evidence said "in this folder" | `test_a_file_is_compared_with_those_that_are_in_its_folder_now`, `test_name_styles_and_the_home_of_a_category_go_with_the_files`, `test_a_file_is_never_its_own_evidence_wherever_it_went`, `test_exempt_is_what_is_in_an_exempt_folder_now` |
| A folder was called by its old name | `test_a_folder_with_another_name_is_the_same_folder`, `test_the_baseline_is_described_with_the_names_of_today` |
| `check` with a link, `baseline`, `preview` and `apply` went by the places of the last scan | `test_each_check_goes_by_where_the_files_are`, `test_a_file_that_the_list_forgot_is_where_google_says` |
| An approval was carried out although the files it rested on were in another folder by then | `test_an_approval_is_not_carried_out_when_its_evidence_moved_away`, `test_an_approval_from_while_the_files_were_elsewhere`, `test_a_run_that_was_stopped_and_evidence_that_moved_since` |
| An approval was carried out although the folder had got a name that the rules exempt | `test_a_folder_that_became_exempt_by_its_new_name` |
| The same was missed if a folder further up was another one of the same name, if the baseline was empty, or if Google's list left the file out | `test_an_exempt_file_is_not_changed_however_it_became_exempt` |
| The first repair called an approval out of date if its file could not be read | `test_a_file_that_was_not_read_is_read_again_before_it_is_judged`, `test_what_cannot_be_judged_waits_and_stays_approved` |
| The next one stopped a whole review if one file was not open to you any more, and gave up an approval after a check that read fewer rows | `test_a_file_that_is_out_of_reach_does_not_keep_the_others_waiting`, `test_a_check_that_read_fewer_rows_costs_no_approval` |
| The first repair kept `learn --refresh` from replacing a damaged or very old baseline | `test_a_new_baseline_takes_the_place_of_one_that_cannot_be_used` |

## Defects found by the last audit of 0.5.0

Of the 52 tests in `test_queue_scope`, 50 fail with the code of 0.5.0.

| Defect | Tests |
|---|---|
| A file that left My Drive while it waited to be read was read, with the folders from the listing as proof | `test_a_file_that_leaves_while_it_waits_is_not_read`, `test_the_folders_of_the_listing_let_nothing_in`, `test_it_is_looked_up_before_every_new_attempt` |
| A review used the same old folders before it read a file | `test_a_review_reads_nothing_that_left_since_the_scan` |
| The review Sheet was read, written to and moved to the trash also outside My Drive, and an unfinished report was finished there | `test_a_review_sheet_outside_is_not_read_and_not_changed`, `test_giving_up_leaves_it_too_and_says_so`, `test_an_unfinished_report_outside_is_left_and_a_new_one_made` |
| A release could be published before CI had finished | `test_release` |

One older test asked for the opposite of the third repair, that the review Sheet is cleaned up wherever it is. It was taken out for that reason. No other test was removed or made weaker.

## Defects found by the audit of 0.5.0

A second independent audit looked at 0.5.0 before its release. The tests were written with the repairs. Run against the code before them, 97 of the 105 cases in `test_scope` fail; a few of those only because a function takes other arguments now.

| Defect | Tests |
|---|---|
| A file that left the person's My Drive after the baseline was recorded kept its say in what is normal, because it is no longer in the list and so nobody asked about it | `test_scope`, for each way of leaving and each command |
| A list with holes, or an error, could not be told from a loss | `test_scope`: unknown answers, half lists |
| After files were taken out, the report named the ID and number from before | `test_scope`: the same ID, number and files in text, CSV, JSON and Sheet |
| Moves, their second attempts, conversions, disposal and restoring trusted an earlier look or the program's own mark | `test_scope`: moves, staging, disposal, restoring |
| `check --sheet` still showed 14 and 9 columns | `test_report_sheet` |
| The guard missed links to folders, plain IDs, and reports, snapshots or rules under another name | `test_privacy` |
| Reports, rules and scans could be saved inside the repository | `test_privacy` |
| Three CI jobs ended with code 130 although all tests passed. A test sent an interruption through `exec`, and Python before 3.14 then ends that way however it is handled. The test now raises it without `exec`; no test was left out | `test_sixth_review` |

The repairs were then looked at by two reviewers, and the repairs of those by a third (AI agents that did not take part in writing them). The third also cut off a conversion at every single request, in 4,860 ways: no file, change or say in the baseline was lost by one interruption. What they could show by running it is repaired too:

| Defect | Tests |
|---|---|
| A converted file that was kept after a problem was used again, although one of the changes in it had been rejected since | `test_a_change_that_was_rejected_later_is_not_in_the_converted_file`, `test_with_the_office_file_in_the_trash_it_is_said_and_not_finished` |
| If a conversion was cut off after the Office file went to the trash, that file was taken for a loss and left the baseline | `test_an_interrupted_conversion_keeps_its_say` |
| A second mishap in a conversion could cost the file its place in the baseline, put both files into the trash, or leave the Office file there after the conversion was rejected | `test_scope_review`, two things that go wrong one after the other |
| A change that was sent and never arrived was sent again, although it no longer followed from the files that were left | `test_a_change_that_never_arrived_is_not_sent_when_its_reason_is_gone` |
| A file was moved to the approved folder although that had another name or place by then | `test_a_folder_that_became_another_one_gets_nothing` |
| In spreadsheets, reading the cells came between the look at the owner and the change | `test_a_spreadsheet_that_is_given_away_while_its_cells_are_read_is_left_alone` |
| After an interruption, an Office file was converted although it had moved to another folder | `test_an_office_file_that_moved_after_an_interruption_is_not_converted` |
| The guard read the disk and not what git would commit, and missed authors of comments, text in other encodings or spellings, IDs inside other words, and links | `test_privacy` |
| A place inside a repository was refused only after the sign-in or the scan | `test_nothing_is_asked_of_google_before_the_place_is_known_to_be_good` |
| The report Sheet gave a wrong folder for files on this computer, and showed the ID of a folder | `test_report_sheet` |

## Defects found by three reviews of 0.5.0

Before the release, two reviewers (AI agents that did not take part in writing the code) tried to break this version, and a third one examined the repairs. They confirmed more than 30 defects by running them. All are repaired: each has a test in `test_sixth_review` or `test_sixth_writes`, or was a matter of words in the Sheet or in the plan for the live test. The gravest:

| Defect | Tests |
|---|---|
| If the Sheet was sorted while outcomes were written, "Approve" could land in another row. The program no longer writes in the column Decision | `test_the_program_never_writes_a_decision` |
| An edited row was put right and then counted as approved | `test_a_changed_text_is_never_put_right_and_then_used` |
| A Word file with work done in the last seconds could go to the trash | `test_an_office_file_with_new_work_does_not_go`, `test_an_office_file_saved_in_the_last_split_second_comes_back` |
| If the person put the Office file into the trash during a conversion, the converted file could go there too | `test_the_only_copy_is_never_thrown_away` |
| Results of formulas were not compared: after an interruption, below the row limit, or if a clock depends on the text | `test_a_resumed_conversion_looks_at_the_results_of_formulas_again`, `test_a_formula_below_the_row_limit_could_notice_a_change`, `test_a_clock_is_only_excused_if_it_does_not_depend_on_the_change` |
| Rows could go that a formula names or fills | `test_the_name_of_a_tab_can_have_quotation_marks`, `test_which_formulas_can_fill_more_than_their_own_cell` |
| Following a long chain of formulas took minutes, and the seal of a converted file held what only a clock had changed | `test_a_long_chain_of_formulas_is_followed_quickly`, `test_what_follows_from_a_clock_is_no_part_of_the_seal` |
| Owner and folder were looked up once, and not again right before writing or before a second attempt | `test_a_document_that_moves_out_while_it_is_read_is_not_changed`, `test_the_owner_is_looked_up_before_a_second_attempt_too`, `test_a_new_name_from_the_person_is_not_overwritten` |

## Defects found by the audit of 0.4.0

The tests were written first: 47 of them failed on version 0.4.0.

| Defect | Tests |
|---|---|
| The result of a formula was compared without regard to spaces and dashes, so `=IF(A1="a - b",...)` could give something else and still be called verified. The same for results in the formula's own text, lookups and errors | `test_a_formula_that_answers_differently_is_never_taken_for_the_change`, `test_the_case_of_the_audit_is_put_back` |
| Empty rows could be deleted although a color rule or a filter used them, and only cells were compared afterwards | `test_rows_that_something_needs_are_never_deleted`, `test_a_rule_that_got_lost_with_the_rows_is_noticed` |
| When an interrupted conversion went on, the new file was not checked again | `test_a_resumed_conversion_checks_the_new_file_again`, `test_a_conversion_that_vanishes_with_the_office_file_brings_that_back` |
| "Failed" was also said when the change may have been made | `test_a_refusal_while_looking_after_a_write_is_no_failure`, `test_a_problem_while_looking_after_a_write_does_not_end_the_matter` |
| Files in folders of other people were in the baseline and could be changed. A link and `--shared` led to any file | `test_a_file_outside_counts_nowhere`, `test_there_is_no_way_around_the_limit`, `test_a_shortcut_counts_as_the_file_it_leads_to`, `test_a_file_that_left_after_the_approval_is_not_changed` |
| A paragraph with two dashes could only be approved as a whole | `test_one_place_in_a_paragraph_is_approved_and_the_other_rejected`, `test_one_place_is_approved_after_the_other_was_applied` |
| The Sheet had four tabs and 15 columns | `test_the_sheet_shows_two_tabs_and_six_columns`, `test_a_file_decides_what_is_pending_and_an_own_decision_comes_first`, `test_the_sheet_tells_approved_from_applied` |
| A decision for a group also approved a conversion | `test_a_conversion_is_not_approved_with_the_rest_of_its_file` |
| "Quiz: Part 1" and "Report 12" were taken for numbers of a series, and "Series - #1" and "Series#1" were not seen | `test_only_one_way_to_number_a_series_is_the_usual_one`, `test_an_ordinary_number_belongs_to_the_title` |

The rehearsal of the plan for real Google found one more: a rule and a habit that asked for the same new name were taken for two files of one name (`test_a_rule_and_a_habit_do_not_compete_for_the_same_new_name`).

## Defects found by two reviews of 0.4.0

Again before release, one reviewer (AI) looked at the spreadsheet corrections and one at text, documents, rules and names. They listed 34 points. Most are tested in `test_requirements`. One was that a test of this file failed on another copy of the code, which had been repaired by then. The most serious:

| Defect | Tests |
|---|---|
| Deleting empty rows could change what a formula gives, such as `=COUNTBLANK(A2:A)`, and was still called checked. Such formulas now keep the rows, and all results are compared afterwards | `test_spare_rows_that_something_needs`, `test_a_formula_that_gives_something_else_afterwards_is_no_success` |
| Rows were deleted that a rule for a cell, a pivot table, a color pattern or a formula with many results needed | `test_spare_rows_that_something_needs` |
| `A <- B` became `A → B` | `test_an_arrow_is_never_turned_around` |
| Arrows in code and in web pages were replaced | `test_arrows_in_code_and_formulas_wait_for_the_person` |
| Removing the sentence of an import took words of the person along, and joined lines | `test_a_note_that_is_not_clear_is_for_the_person`, `test_lines_of_a_note_stay_lines` |
| "Smith (USA)" was to become "Smith", and removing a `*` also rewrote the number before it | `test_only_a_mark_goes_and_the_rest_of_the_name_stays` |
| A heading that held only spaces was changed, and then reported as failed | `test_a_heading_with_only_spaces_is_for_the_person` |
| The rule for a folder lost to the rule for the whole Drive when it named a replacement | `test_the_rule_for_a_folder_says_what_to_use_there` |
| "Replace Arial with Georgia" forgot Georgia, and "Delete duplicate rows" was read as "delete empty rows" | `test_what_was_named_in_plain_words_is_used`, `test_duplicate_rows_are_not_empty_rows` |
| A column whose first cell is "X" was taken for answers, though it may be a heading or a sign for "times" | `test_which_columns_can_become_checkboxes` |

## Defects found by two reviews of 0.3.0

Before release, two separate reviewers (AI, working only from the code and the requirements) tried to break the way from review to apply. They listed 40 points. Each has a test in `test_fourth_review` or `test_words`. The most serious:

| Defect | Tests |
|---|---|
| A change approved after a conversion was cut off was reported as made, and was not | `test_what_is_approved_after_an_interruption_is_really_done`, `test_what_is_approved_when_the_old_file_is_gone_is_not_claimed` |
| The network library sends a request again by itself, so a file could be made twice | `test_a_request_that_makes_a_file_is_never_sent_twice`, `test_a_copy_that_google_was_late_to_list_is_removed` |
| Work in an unfinished converted file could go to the trash | `test_an_unfinished_file_that_someone_works_in_is_kept` |
| A conversion could lose bold text, lists, colors, formulas, fields or resolved comments without a word | `test_a_document_that_lost_its_dress_is_thrown_away`, `test_a_spreadsheet_that_lost_its_dress_is_thrown_away`, `test_what_google_may_drop_from_a_document_keeps_it`, `test_resolved_comments_also_keep_a_file` |
| What someone typed into a cell could be overwritten | `test_what_someone_types_into_the_cell_itself_is_kept`, `test_taking_a_text_back_does_not_overwrite_what_someone_typed` |
| Renewing a review dropped changes of files it could not read, and then called everything done | `test_renewing_never_drops_a_change_of_a_file_it_could_not_read` |
| A rejection also hid other places with the same text | `test_a_rejection_does_not_hide_another_placeholder_or_error`, `test_a_rejection_does_not_move_to_a_paragraph_of_the_same_text` |
| Dashes in web addresses and sums were replaced | `test_a_character_that_may_mean_something_else_is_left` |
| After new rules, an interrupted change could be neither finished nor given up | `test_what_was_begun_can_be_finished_after_new_rules` |
| One odd file stopped all others | `test_an_odd_file_does_not_block_everything`, `test_a_file_that_cannot_be_checked_does_not_stop_the_others` |

A third reviewer then looked only at the repairs, and listed 12 more points. Each has a test in the same file, and the stand-in for Google now keeps colors and line breaks the way Word files bring them, which had hidden two of them:

| Defect | Tests |
|---|---|
| If a run stopped before the converted file was first read, work in it still went to the trash | `test_work_in_a_file_that_was_never_read_is_kept_too`, `test_work_during_the_run_itself_is_kept`, `test_a_second_copy_that_someone_works_in_is_kept` |
| "Done by hand" was believed without looking after a review had been renewed | `test_done_by_hand_is_also_checked_after_renewing` |
| Links on slides, colors of empty cells, and the look of one paragraph among several could get lost unnoticed | `test_a_link_on_a_slide_must_arrive`, `test_the_color_of_an_empty_cell_must_arrive`, `test_the_look_of_each_paragraph_counts_not_only_that_it_occurs`, `test_number_formats_that_show_the_same` |
| Full storage stopped the whole review, and it could not be given up | `test_full_storage_stops_only_the_conversion` |
| A converted file that the person kept was never checked again | `test_a_converted_file_that_the_person_keeps_is_checked_again` |
| Ordinary Word and Excel files were refused: headings in the theme's color, tinted cells, printer settings, line breaks in a paragraph | `test_a_heading_in_a_color_of_the_theme_can_be_converted`, `test_colors_that_excel_gives_by_number`, `test_what_office_writes_into_ordinary_files_is_no_risk`, `test_a_line_break_inside_a_paragraph_does_not_hide_the_place` |

## Defects found by the audit of 0.2.0

Each was reproduced first: 30 of the 39 cases written for them failed on version 0.2.0. The other nine are controls.

| Defect | Cause | Tests |
|---|---|---|
| Rules that left no font for one folder were accepted | they were compared two by two, and only if one path contained the other | `test_overlapping_folders_that_leave_no_font_are_refused`, `test_the_search_for_conflicts_agrees_with_trying_every_path` |
| "A B" and "AB" counted as the same cell | spaces and control characters were removed before comparing | `test_a_space_or_a_hidden_character_makes_a_difference`, `test_control_characters_are_shown_and_not_dropped` |
| The same check could make a second report | the time a file was read was compared too, and only the first page of the search was looked at | `test_reading_a_file_again_does_not_make_another_report`, `test_a_report_on_a_later_page_of_the_search_is_found`, `test_two_runs_do_not_publish_at_the_same_time` |
| "Complete" said nothing about what was looked at | there was one mark for the whole run | `test_the_kinds_of_coverage_are_told_apart`, `test_a_finished_run_is_not_the_same_as_full_coverage`, `test_coverage_is_in_every_kind_of_report` |
| Two folders of one name were one folder | paths were compared as text | `test_the_same_name_in_two_folders_of_one_name_is_no_duplicate`, `test_each_folder_has_a_naming_habit_of_its_own`, `test_a_rule_can_name_one_folder_by_its_id` |
| A CSV without findings was a row of headings | only findings were written | `test_a_csv_without_findings_holds_the_run`, `test_nothing_found_in_nothing_checked_is_not_a_clean_result` |
| A database that did not open ended in a second error | a connection was closed that was never made | `test_a_store_that_does_not_open_gives_a_plain_message`, `test_a_store_that_fails_later_gives_a_plain_message` |
| The benchmark tested rules on quotation marks only | | [`rules_run`](validation.md#are-your-rules-carried-out) |

The new benchmark found more: `test_a_color_behind_word_text_is_seen_however_it_was_put_there`, `test_a_double_space_does_not_hide_the_rest_of_a_name` and `test_the_advice_follows_from_all_rules_together`.

## Defects found by the audit of 0.1

Each was reproduced first: 42 of the 52 cases in `test_audit_regressions` failed on version 0.1. The other ten are controls that had to stay as they were.

| Defect | Cause | Tests |
|---|---|---|
| Findings from an old copy were shown as current when a changed file could not be read | old facts were kept until the new ones arrived | `test_a_changed_file_that_cannot_be_read_is_not_reported_from_the_old_copy` |
| A refresh with failed files, or cut off, replaced the baseline with part of one | it was written file by file | `test_a_refresh_that_misses_a_file_keeps_the_old_baseline`, `test_a_refresh_that_is_cut_off_keeps_the_old_baseline` |
| Shares had the wrong denominator | exempt files and files that could not show the feature were counted | `test_exempt_files_do_not_dilute_a_share`, `test_the_evidence_counts_only_files_that_can_say_something` |
| Another `--max-rows`, or a new version, used the old scan | the settings were not part of the cache key | `test_other_reading_settings_do_not_reuse_the_cache`, `test_facts_from_another_extraction_version_are_read_again` |
| An exempt file still got findings | some checks did not ask | `test_a_full_exemption_covers_every_check`, `test_an_exemption_for_one_check_leaves_the_others` |
| Correct bullets on level 2 were called unusual | all levels were one habit | `test_each_bullet_level_has_its_own_habit`, `test_a_correct_second_level_is_not_called_unusual` |
| Wrong settings and rules that could never match were accepted | little was checked | `test_wrong_settings_and_rules_are_refused`, `test_max_rows_must_be_a_whole_number_above_zero` |
| A second Google account saw the first one's baseline | one database for all | `test_another_account_does_not_see_the_first_ones_baseline` |
| A link to someone else's file was read without a word | ownership was checked only in scans | `test_a_link_to_someone_elses_file_is_refused` |
| A partly understood list replaced the rules in use | saving did not depend on it | `test_a_list_that_is_partly_understood_does_not_replace_rules`, `test_a_new_list_keeps_settings_and_exemptions` |
| Reports became part of the Drive they describe | they looked like any spreadsheet | `test_reports_do_not_become_part_of_the_drive_they_describe` |
| A lost reply led to two reports, and a cut-off report looked finished | nothing marked a report or its state | `test_a_report_whose_creation_reply_is_lost_is_not_made_twice`, `test_an_interrupted_report_says_so_and_is_finished_later`, `test_the_same_report_is_not_saved_twice` |

## Defects found while repairing

| Defect | Tests |
|---|---|
| "Never use Arial" became "only Arial", and "Keep em dashes" became "never em dash" | `test_a_line_that_is_not_plainly_understood_is_said_to_be`, `test_a_line_keeps_its_direction` |
| Files that had been read were thrown away when a scan stopped | `test_an_error_that_every_file_would_meet_stops_the_scan_and_the_next_goes_on` |
| Google's own waiting time was ignored | `test_waits_grow_and_respect_what_google_asks_for` |
| Headers that Word does not show were counted, "List Bullet 2" was read as level 1 | `test_word_headers_count_only_when_they_are_used`, `test_a_document_gives_the_same_facts_in_both_formats` |
| Text in insertions, text boxes and footnotes was not read | `test_word_insertions_count_and_deletions_do_not`, `test_word_content_controls_and_text_boxes_are_read_once`, `test_word_footnotes` |
| One cell at the far corner of a sheet used up the memory | `test_one_stray_cell_does_not_make_a_huge_sheet` |
| Hyphens in dates, and marks for feet and inches, were counted | `test_only_a_hyphen_used_as_a_dash_says_something_about_dashes`, `test_feet_and_inches_are_not_quotes` |
| A mistake in more than 10% of the files was passed over in silence | `test_a_mistake_that_many_files_share_is_listed` |

## Defects found by an independent review

Before release, a separate reviewer (AI, working only from the code and the requirements) tried to break the new version. It listed 19 points, some with several defects. In `test_review`, 71 of the 85 cases failed on the code it saw, and the rest are controls. The most serious:

| Defect | Tests |
|---|---|
| "Always use em dashes" and "Use Georgia except in Sheets" became the opposite | `test_a_line_that_is_not_plainly_understood_is_said_to_be`, `test_a_reversed_rule_is_not_saved` |
| `--csv contract.docx` replaced the Word file | `test_a_report_never_replaces_another_file` |
| Another scan could shrink the baseline just before it was recorded | `test_the_baseline_is_recorded_while_other_scans_are_locked_out` |
| A first scan in which 18 of 20 files failed became the baseline | `test_a_first_run_that_mostly_failed_is_no_baseline` |
| Rules that could never match were accepted, and `[2024]` in a folder name acted as a wildcard | `test_a_rule_for_a_kind_of_file_that_never_has_it_is_refused`, `test_only_a_star_is_a_wildcard`, `test_a_pattern_that_fits_no_file_is_pointed_out` |
| The same habit was reported and also listed as "too common to report" | `test_what_is_reported_is_not_also_called_too_common`, `test_each_file_says_what_was_not_judged_and_why` |
| Files in someone else's folder were said to be at the top of the Drive | `test_a_file_in_someone_elses_folder_is_not_at_the_top` |
| A report whose rows had been deleted was handed out as finished | `test_a_report_that_someone_changed_is_left_alone_and_made_anew` |
| Moved text in Word was counted twice, and uncalculated formulas were passed over | `test_moved_text_in_word_is_counted_once`, `test_a_formula_that_was_never_calculated_is_noted` |
| A spreadsheet of 2 MB could have taken several GB of memory. It is now capped at about 1.4 GB | `test_much_xml_is_refused_before_it_fills_the_memory` |
| The benchmark counted a miss as disclosed if any file of that kind had a gap | it now looks at the file itself |

## Found by the first scan of a real Drive with this version

"8-8:30" in a document stopped the whole scan, and "12.5-14" would have. The tests, two reviews and the benchmark had missed it. `test_no_pair_of_numbers_stops_the_reading` now tries about 97,000 pairs, and a file that the program fails on is listed as unread instead of ending the scan (`test_a_file_the_program_fails_on_does_not_stop_the_others`). This was repaired after the held-out run. The results of both sets stayed exactly the same.

## Defects found by a second review

A second reviewer then tried to break the repairs, and listed 17 more points. In `test_second_review`, 80 of its 92 cases failed on the code it saw. The most serious:

| Defect | Tests |
|---|---|
| "Files named X do not belong in Y" became "belong in Y", and "Prefer Georgia to Arial" became "only Arial". A search for words that limit a line can never be complete, so now every word has to be known | `test_what_is_not_fully_understood_is_not_used`, `test_one_unknown_word_is_enough_to_refuse_a_line`, `test_ordinary_lines_are_understood` |
| A check of many files did not say what was not judged, except in `--json` and the Sheet | `test_a_check_of_many_files_says_what_was_not_judged`, `test_names_that_could_not_be_compared_leave_a_gap` |
| All folders of other people were taken for one folder | `test_folders_outside_the_drive_are_not_taken_for_one_folder` |
| Some overlapping rules were wrongly refused, and others left no font that could pass | `test_only_the_closest_larger_part_can_contradict`, `test_of_two_equal_parts_the_last_rule_counts` |
| Equations, exact line spacing and some charts were passed over without a note | `test_word_charts_and_equations_are_noted`, `test_exact_line_spacing_is_a_value_of_its_own`, `test_excel_charts_are_noted_wherever_they_are` |
| An earlier CSV report was replaced, with any notes in it | `test_no_existing_file_is_replaced_not_even_a_report` |
| A gap about another part of a name counted as disclosing a miss in the benchmark | scoring now looks at the check |
