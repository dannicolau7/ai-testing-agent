# Automated tests to keep: backend and frontend

`audit` and `agent` report on an application once. `automate` writes the tests that go on
checking it: a folder with no dependency on this tool, to commit beside the application and
run on every change.

```bash
python cli.py automate path/to/app --url http://localhost:8000 \
    --sign-in sign-in.yaml --journeys journeys.yaml -o automation/

AUTOMATION_BASE_URL=http://localhost:8000 pytest automation -rs
```

## What it writes

| Folder | One test for | It passes when |
|---|---|---|
| `api/` | each operation in the API spec | the status is one the spec documents, and a success carries the fields the spec requires |
| `api/` | each operation that needs sign-in | a caller with no sign-in is refused |
| `api/` | each operation with required fields | a body with none of them is turned down, not accepted and not a crash |
| `ui/test_pages.py` | each page the browser reached | it loads, throws no error, and none of its own requests fail |
| `ui/test_journeys.py` | each journey in the journeys file | the steps work in the page, the page sends the request it should, and the backend holds the result |

Plus `support.py` (sign-in and reading answers), `sign-in.yaml` if you gave one, a `README.md`
for the team, `requirements.txt`, and `ci-example.yml` for GitHub Actions.

## What each test is checked against

- **Backend tests are checked against the API spec**, which is what the team has said the API
  does. The spec comes from `--spec`, the source, or the running test environment.
- **With no spec, no backend test is written.** A test written from the code alone repeats the
  code's bugs and calls them correct. The suite's README says this in place of the tests.
- **Page tests** need no standard beyond "works": a page that throws or whose own request
  fails is broken whatever it was meant to do.
- **Journeys are written or confirmed by a person.** Each is a requirement carried out in the
  page. `python cli.py draft-journeys` can draft them from the requirements with a model, but a
  draft is marked `confirmed: false` and is left out of the suite until a person has read it
  and set `confirmed: true`. See "Drafting journeys" below.

## Drafting journeys

```bash
python cli.py draft-journeys path/to/app -r requirements.md --url http://localhost:3000 \
    --page /notes -o journey-drafts.yaml
```

1. A browser opens the start page and the pages it links to (and any `--page`), and lists the
   fields and buttons on each. Nothing is typed and nothing is clicked. Each link is followed by
   loading its page, so links that look like signing out or deleting, and links whose address
   carries a token, are not followed; the command says how many it skipped and how many pages
   were left unopened by `--max-pages`.
2. For each requirement a model is asked up to five multiple-choice questions: which page,
   which button, which fields to fill in first (only when the button is outside a form; inside
   a form, all of that form's fields are filled), which request the page should send, and
   which request would show the stored result.
3. The answers become a journey with `confirmed: false`, and `notes` saying what a person has
   to check. A requirement the model places on no page is listed under `not_drafted`.

What keeps a draft honest:

| Risk | What prevents it |
|---|---|
| The model invents a page, button or route | It answers with a number from a list. Anything else is thrown away and recorded under `discarded` |
| The model invents the expected result | It writes no text. Typed values come from fixed rules (the field's type, the requirement's id and the field's own label), and `see` and `backend_must_show` look for the typed value |
| A wrong draft is run | Entries with `confirmed: false` are left out by `journey`, `agent` and `automate`, each time with a message. So is an entry with a misspelt key such as `Confirmed:` |
| A step acts on a look-alike | A step acts on the field or button called exactly that. Part of a name is accepted only when one element matches; otherwise the journey stops and says so |
| A journey is sent somewhere else | `open` and `backend_must_show` refuse an address that is not on the site the journeys run against, so sign-in headers and typed values stay there |
| A confirmed file is overwritten | `draft-journeys` refuses to replace an existing file without `--force` |
| Text on a page steers the model | Labels, headings and page addresses reach the model as single lines of data with double quotes removed. The most they can cause is a wrong number, which the reader of the draft sees |
| Code or data leaves the machine | The model is sent the requirement, page addresses (with their query strings, except ones that carry a token) and headings, field and button labels, and route names only. With `ATA_MODEL_URL` on this machine, nothing leaves it |

Limits:

- One page and one button per journey. A requirement that takes several pages needs steps
  added by hand.
- Only fields a `fill` step can type into. Drop-downs, checkboxes and file fields are named in
  the notes and left for a person.
- `see` assumes the page shows what was typed. For a requirement where the user sees something
  else ("Saved", a total, an error), change it.
- Pages that need sign-in need `--header 'Cookie: ...'`. Without it every page redirects to the
  sign-in page, and only that page is listed.
- A field that shares its label with an earlier field on the page, a drop-down, a checkbox and a
  file field cannot be filled by a step. The draft's notes name each one; a form that requires
  one will not be sent as drafted.
- Only `<button>`, submit inputs and `role=button` elements are offered as things to press.
- `journey` exits with 1 while the file still holds an unconfirmed draft, even if every
  confirmed journey passed: delete the drafts you do not want.
- Tried with scripted answers only. It has not been run with a real model, so how often a
  model picks the right page and button is not yet measured.

## From a ticket

Paste a bug report or a feature request into a text file (or pipe it in with `-`):

```bash
python cli.py ticket bug-142.txt --app path/to/app --url http://localhost:3000 -o tickets/
python cli.py ticket - --no-model < feature.txt          # headings only, nothing sent to a model
```

There is an example of each in `examples/tickets/`.

What happens:

1. **Likely secrets are removed.** Passwords, tokens, keys, cookies and `Authorization`
   headers are replaced by `[removed]` before the text is sent anywhere or written to a file,
   and the summary says how many. This is a net and not a guarantee: read a ticket before
   pasting it, and treat a secret that was in a ticket as leaked.
2. **The ticket is split into numbered statements**, one per line or sentence. Headings such
   as `Expected:`, `Actual:`, `Steps to reproduce:` and `Acceptance criteria:` say which part
   a statement belongs to. Text inside a code block is never a requirement.
3. **What the application should do is picked out.** Under an `Expected` or `Acceptance
   criteria` heading, by that heading, with no model. Without one, a model is asked which
   numbered statements say what should happen, and answers with numbers. Either way each
   requirement line is a statement copied from the ticket word for word, with an id such as
   `BUG-142.1`. The file works with `audit --requirements`, so a ticket that names a route
   (`POST /api/notes/archive`) is checked against the code as well.
4. **With `--url` and a model, a journey is drafted for each requirement**, as in "Drafting
   journeys" above, with three things taken from the ticket:
   - pages the ticket names (`/notes`) are opened even if no link leads to them. Only plain paths
     on the site and under the address given are opened, and none that looks like signing out
     or deleting; pass such a page yourself with `--page` if it is wanted;
   - where the ticket quotes a text (`"Renamed"`), the model may pick it, by number, as what
     the page should show, and it replaces the `see` step;
   - where the ticket talks about reloading, the page is opened again and must still show
     what was typed. That is a fixed rule, and it catches a page that says "saved" when
     nothing was stored.
   The ticket's own steps are written into each draft's `notes`, to compare.
5. **Nothing runs** until a person has read the journeys file and set `confirmed: true`.
   Running `ticket` again does not replace an existing journeys file unless `--force` is given.

Then:

```bash
python cli.py ticket-verify tickets/BUG-142-journeys.yaml --url http://localhost:3000
```

| It says | When | Exit code |
|---|---|---|
| **reproduced** (bug) / **not met yet** (feature) | A journey carried out its steps and a check failed: the page did not show the text, the request was not sent, or the backend disagrees | 1 |
| **not settled** | A journey stopped before a check (a field or button it names is not there, or the backend could not be asked), or part of the file is not confirmed. The journey may be wrong, or that may be the defect: it says where each stopped | 1 |
| **not reproduced** (bug) / **met** (feature) | Every journey ran and passed | 0 |
| **nothing was run** | No journey is confirmed | 1 |

So the order for a bug is: run it before the fix and expect **reproduced**; fix; run the same
file and expect **not reproduced**; keep the file in the suite. A bug whose journey passes
before any fix is not captured by that journey, and the report says so.

Limits:

- A ticket about something no page shows (a nightly job, an email, a slow query) gets
  requirements and no journey.
- "Bug or feature" is read from the headings, else asked of the model, else `--kind`.
- At most 12 requirements and 80 statements per ticket; the summary says what was left out.
- It reads a pasted ticket. It does not connect to a ticket system.
- Headings are recognised in English only (Markdown, bold, Jira `h3.` and GitHub issue forms).
  A ticket in another language, or with other headings, needs a model to pick the statements.
- Removing secrets can blank part of an ordinary sentence (`token: expired` becomes
  `token: [removed]`). The summary says how many were removed; put the words back by hand.
- A ticket's id is one that leads one of its first five lines. Without one it is numbered
  `TKT-1`, `TKT-2`, … in the output folder; pass `--id` to name it.
- `ticket` does not replace a requirements file that was edited, or that came from another
  ticket with the same id, without `--force`.
- The same limits as drafted journeys apply: one page and one button per journey, and it has
  been tried with scripted answers and the demo site only, not with a real model.

## The suite is data plus fixed code

`operations.json`, `pages.json` and `journeys.json` say what to check. The `.py` files read
them and never change. To add or drop a check, edit the JSON. After the application changes,
generate the folder again (`--force` writes over it).

## Rules the suite keeps

- A test that would change data is skipped unless `AUTOMATION_ALLOW_WRITES=1`. Journeys always
  count as changing data.
- A test that got no answer, has no sign-in, or met a row that does not exist is **skipped
  with the reason, never passed**. Run with `-rs` to read the reasons.
- Being turned away as the test user is a skip, not a failure: many specs leave 401 and 403
  out, and it usually means the operation needs another role.
- No password, cookie or token is written. `sign-in.yaml` names environment variables.
- The tool that writes the suite opens only this machine, or one named with
  `--authorization`.

## How the browser tests are written

They use Playwright, and follow its current practice:

- **Elements are found the way a user finds them**: by label, by role and name, by visible
  text. Not by CSS classes or position, which break when the page is restyled.
- **Assertions wait.** "The page shows this text" keeps looking until it does or time runs
  out, so a slow page is not a failed test.
- **No fixed sleeps.** After a click the test waits until the page has no request in flight.
  (`wait_for_load_state("networkidle")` is not used for this: it returns at once on a page
  that has already been idle, which made an early version of these tests flaky.)
- **A failing test leaves a trace**: `test-results/<name>.zip`, with a screenshot of every
  step, the page at each moment and every request. Open it with `playwright show-trace`. A
  passing test leaves nothing.
- **Sign-in stays with the site.** The cookie is stored for the application's host alone and a
  token is added only to requests that go to it. Sent as an ordinary extra header, either would
  also be handed to every other site the page loads a script or a font from.
- **Each test has a fresh browser context**, so one test's sign-in or data never leaks into
  the next.

## What it has been tried on

| Application | What was generated | Result on the unmodified application |
|---|---|---|
| FastAPI full-stack template (real, PostgreSQL) | 47 backend tests for 23 operations, from the spec the application serves | 23 pass, 23 skipped with reasons, 1 fails: `POST /api/v1/private/users/` answers 500 for an address that already exists, where its spec documents 200 and 422. That is a real fault in the application |
| Flask tutorial application (real, no API spec) | 7 page tests and 1 journey; no backend tests, as it has no spec | 8 pass. The journey writes a post through the page and finds it in the backend |
| The demo site with planted problems | page tests and 3 journeys | 4 fail, one for each planted problem; 4 pass |

In this project's own tests, an application that keeps to its spec passes every backend test,
and each of five ways of breaking the spec fails exactly the test for it.

## What it does not do

- It does not write journeys. A person does, or confirms ones drafted by `draft-journeys`.
- It tests one signed-in user, the role called `user`. Operations that need another role are
  skipped; the permissions table (`agent --permissions`) is the tool for roles.
- It checks that required fields are present in a reply, not their types or values.
- It sends the smallest body the spec accepts. A body that satisfies the schema can still be
  turned down (a wrong current password, an address already in use); that is a skip.
- It does not clean up what a run creates. Use a test environment you can reset.
- Two real applications and a demo are not many. Expect to find things on a third.
