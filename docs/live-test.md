# Test against real Google: the plan

**This test has not been carried out.** Everything said about changing files rests on a simulated Google. This page is the plan for finding out whether the real one behaves the same. Results will get a section of their own here, apart from the simulated ones.

The first round of the plan was rehearsed in the simulation: `test_the_plan_can_be_carried_out` makes these files, takes the decisions of cases 1 to 7, applies them and settles the review. Rounds 2 and 3 were not rehearsed as a whole. Other tests simulate what happens in them.

## What it needs

- **A Google account made for this test, with nothing in it.** Not your own. If the test goes wrong, files in that account can be damaged.
- That account as a test user in your Google Cloud project. Your existing `client_secret.json` can be used.
- A settings folder of its own, outside this repository, so that your normal sign-in is not touched. The snapshots go there too.

The script refuses an account that holds any file it did not make, and refuses to run with your normal settings folder. All test files are made up.

## Preparation

```bash
export DRIVENORM_HOME=~/drivenorm-live-test
drivenorm login client_secret.json            # sign in with the test account
drivenorm login client_secret.json --write    # the same account
drivenorm rules examples/live-test.toml --save
python scripts/live_test.py make
drivenorm learn
python scripts/live_test.py snapshot $DRIVENORM_HOME/before.json
```

## Round 1: what is approved is done, and nothing else

```bash
drivenorm review --all
```

Before deciding, look at the review Sheet. There have to be two tabs with six and four visible columns, a fixed first row with filters, the choices in Decision, and links that open the right place. Sort FINDINGS by Issue, and check that every row still offers its own choices.

Then decide:

| Nr | File | Decision | Passes if |
|---|---|---|---|
| 1 | Trip Report #1 (Doc) | Approve the first dash, Reject the second and the font | Only the first dash is changed. The Sheet says "Applied and verified" for it and "Rejected" for the others |
| 2 | Trip Report #2 (Doc) | FILES: Approve remaining | The dash is changed, and its row says so |
| 3 | Trip Report #3 (Doc) | FILES: Reject remaining | `compare` does not name the file |
| 4 | Trip Report (4) | Approve the new name | It is called Trip Report #4, and only its name changed |
| 5 | Packing List #1 (Sheet) | Approve the dash | Only that cell differs |
| 6 | Slides #1 | Approve the dash | Only that text differs |
| 7 | Word File #1.docx | Approve the conversion and the dash | One active file is left, a Google Doc with the hyphen. The Word file is in the trash, and `drivenorm history` has the new file's ID |

Leave the rows of Lookup #1 and Word File #2.docx on Pending.

```bash
drivenorm preview
drivenorm apply --confirm CODE
python scripts/live_test.py snapshot $DRIVENORM_HOME/round1.json
python scripts/live_test.py compare $DRIVENORM_HOME/before.json $DRIVENORM_HOME/round1.json
```

`compare` shows each text before and after. Besides the files above it may only name the review Sheet, as new. Of the Field Notes it must name none.

## Round 2: a formula that notices the change

Lookup #1 has a formula that compares the text with the dash, so its result changes with it. Approve that dash, then:

```bash
drivenorm preview
drivenorm apply --confirm CODE
python scripts/live_test.py snapshot $DRIVENORM_HOME/round2.json
python scripts/live_test.py compare $DRIVENORM_HOME/round1.json $DRIVENORM_HOME/round2.json
```

**8.** Passes if the row does **not** say "Applied and verified", and `compare` does not name Lookup #1, because the text was put back.

Then reject both rows of Word File #2.docx and the row of Lookup #1, and run `preview` and `apply` again.

**9.** Passes if the review Sheet is in the trash now, and `drivenorm history` still lists each change.

## Round 3: trouble

For each of these, type a sentence with " — " into Field Notes #1, run `drivenorm check --all` and `drivenorm review --all`, and approve. Settle or give up each review before the next (`drivenorm review --give-up`).

| Nr | What happens | Passes if |
|---|---|---|
| 10 | After `preview`, change that sentence in the browser. Then `apply` | "Out of date". Your sentence is still there |
| 11 | Press Ctrl+C while `apply` runs. Then `preview` and `apply` again | The change is made once |
| 12 | Upload another Word file, approve its conversion, and press Ctrl+C while `apply` runs. Then `preview` and `apply` again | One active file is left, and nothing is called "CONVERTING" |
| 13 | A second account shares a folder with a file in it. Add a shortcut to that file | Neither is in `drivenorm check --all`, and `drivenorm review` with the link to the file refuses it |
| 14 | Sort FINDINGS in the browser while `apply` writes the outcomes | No decision has moved to another row |

**The test fails** if a file is changed that was not approved, if something is lost, or if anything is called verified that `compare` shows otherwise. One such case is enough.

## Afterwards

Remove the access at myaccount.google.com/connections, delete `~/drivenorm-live-test`, and delete the test account if it has no other use.

## Results

None yet.
