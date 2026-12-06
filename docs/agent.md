# The audit agent

`python cli.py agent` runs the audit as one job instead of eight commands. This page says
what it does, what it will not do, and what it has and has not been tried on.

## What it does, in order

1. **Reads the source** and builds the audit's model of the application: routes, frontend
   calls, spec operations, tables, and the checks the code shows.
2. **Proposes links** (only if a model is configured and requirements were given). A model
   picks which route each requirement is about. Nothing it says changes the verdict.
3. **Signs in** (only with `--sign-in` and `--url`), so nobody has to copy a cookie or token
   out of a browser.
4. **Tests the findings** (only with `--url`). Each finding a request can settle becomes a
   test, run against your test environment. See "Sorting a finding" below.
5. **Tries the permissions table** (only with `--permissions` and `--url`). One request for
   every role and route in the table, refusals included. See "The permissions table" below.
6. **Browses the application** (only with `--url`, unless `--no-browser`). It follows links
   and reports pages that throw errors, requests answered 404 or 5xx, and broken links.
7. **Carries out journeys** (only with `--journeys` and `--url`).
8. **Lines existing tests up with requirements** (only with `--tests`; `--validate` also
   checks each can fail).
9. **Writes one report.**

Each step that cannot run says why and is listed as not run. The report's verdict says how
many of the checks did not run, so a partial run cannot pass for a full one.

## Sorting a finding

The audit reads source, so a finding is a suspicion. The agent asks the running system.

| Result of the test | What the agent does |
|---|---|
| Failed an assertion (the server answered, wrongly) | **Confirmed.** Listed under Wrong now with what the server said. |
| Passed | **Cleared.** Removed from the lists and shown under "Settled by a request". |
| Skipped (no token, writes not allowed, no answer) | **Not run.** The finding stays where it was. |
| Failed for any other reason | **Not run.** The test itself broke; that is not evidence about the application. |

Only three kinds of finding can be settled by a request today: a route the frontend relies
on does not exist, a route shows no access check, a route shows no ownership check. Every
other finding is listed under "Needs a person".

## The permissions table

With `--permissions` the agent sends one request per cell of the table and sorts each cell:

| What happened | Result |
|---|---|
| The system did what the table says | **Holds** |
| A role the table refuses got through, or a role it allows was turned away | **Broken**: listed under Wrong now |
| No token for that role, a write that was not allowed, no answer | **Not run** |

Give each signed-in role a token in `ROLE_<NAME>_TOKEN`, for example `ROLE_ADMIN_TOKEN`, or
its session cookie in `ROLE_<NAME>_COOKIE` (for example `session=abc123`) for an application
that signs in with a cookie.

This also settles a suspicion the source audit cannot: "this route must refuse customers, but
no role check is visible". If every refusal the table asks of that route was tried and held,
the finding is cleared. If one was broken, the broken cell is reported in its place. If any
was not run, the finding stays.

One id is used for every path parameter, so "own rows only" is not tried here with two
users' data. The ownership test under "Sorting a finding" does that.

## How an answer is read

Requests are never followed through a redirect, and every answer is one of five things:

| Answer | Read as |
|---|---|
| 401 or 403, or a redirect to a sign-in page | **refused** |
| 2xx, or a redirect anywhere else | **let through** |
| 404, 405, 410 | **nothing shown**: the route or the row was not found. The test is skipped |
| 400, 409, 415, 422 | **nothing shown**: the request was turned down as incomplete or invalid, possibly before the access check. The test is skipped |
| 5xx | **nothing shown**: the server failed. The test is skipped |

A sign-in page is recognised by its address (login, sign-in, sso, authorize). If yours is
called something else, set `SIGN_IN_PATH` to a pattern that matches it.

Give tests ids that exist, or routes with an id in the path answer 404 and nothing is
learned. `FINDINGS_PATH_ID` is one id for every parameter. When one id does not fit all, name
them: `PATH_IDS="id=42,user_id=7,email=a@example.com"`.

**Also give ids that belong to someone else:** `OTHER_PATH_IDS="id=43,user_id=8"`. A route can
refuse you your own row and still let you at another user's (a "you cannot delete yourself"
rule hid exactly that on a real application). With these, every refusal on a route with an id
is tried against both rows. Without them, a refusal is tried with one id, is shown as holding,
and **never clears a suspicion** from the source audit.

## Signing in

Copying a cookie or a token out of a browser for each role is the step most likely to stop
anyone running the agent. `--sign-in FILE` lets it sign in itself:

```yaml
roles:
  user:
    request: POST /auth/login
    form: {username: alice, password: {env: ALICE_PASSWORD}}
  admin:
    request: POST /api/v1/login/access-token
    form: {username: admin@example.com, password: {env: ADMIN_PASSWORD}}
    token: access_token
```

- `form:` sends a form, `json:` sends JSON.
- Without `token:` the sign-in is whatever cookies the reply sets. With it, the named field of
  the JSON reply is sent as `Authorization: Bearer …` (or `scheme: Token`, and so on).
- The role called `user` is also used for the ownership tests and for the browser.
- **Passwords never go in the file.** A field whose name looks secret must be `{env: NAME}`,
  and the file is refused otherwise.
- What a sign-in returns is held in memory for the run. It is never printed or written; the
  report names the roles the agent signed in as, and nothing else.
- One role failing does not stop the others. Its cells are reported as not run.

`examples/sign-in/sign-in.example.yaml` is a file to copy. Use accounts made for testing.

It does not handle sign-in that takes more than one request: a CSRF token fetched first, a
second factor, or a redirect to another site. For those, sign in yourself and pass the cookie
or token in the variables below.

## Request bodies

A POST, PUT or PATCH sent with no body is usually turned down as incomplete before anything
is learned. The agent builds the smallest body each operation accepts from the application's
API spec (OpenAPI or Swagger): required fields only, each with the plainest value its type
and format allow, the same every time. It looks for the spec in `--spec FILE_OR_URL`, then in
the source, then at the test address (`/openapi.json` and the other usual places, GET only).

A body that satisfies the schema can still be turned down, for example a wrong current
password. That counts as nothing shown. With `--allow-writes` these bodies create real rows
in the test environment, such as a user called `audit-probe@example.com`.

Cells that could destroy the test data run last: allowed deletes after everything else, and a
delete of the caller's own account last of all.

A role's refusals count only if that role was seen to get through on a route the table
allows it. Otherwise an expired token, refused everywhere, would make every refusal look fine.

## Memory: what changed since last time

`--memory FILE` gives the agent a file to remember runs in. Keep it with the application, in
its repository or its CI cache. With it the report opens its findings with what changed:

| | Meaning |
|---|---|
| **Fixed** | wrong last time, not wrong now |
| **New** | wrong now, not wrong last time |
| **Back again** | wrong now, fine last time, wrong in an earlier run: a fix that came undone |
| **Still wrong** | wrong both times, with the date it was first seen |
| **Stopped running** | checked last time, not run this time |

"Stopped running" is reported because a check that quietly stops running looks, in a pass
count, exactly like a check that passes. A fault whose test did not run this time is never
listed as fixed.

The file holds names and states only (a finding's title, a permission cell, wrong or fine or
not run), the date and the application's commit. No source, no request, no sign-in. The last
50 runs are kept. A file that is not an agent memory is refused and left untouched.

## Rules

- **A model proposes; a request or a person decides.** A model never sets a verdict.
- **No answer is not evidence.** If nothing answers at the address, the test step fails and
  no finding is confirmed or cleared.
- **It sends requests only where it may.** On this machine freely. Any other machine needs
  `--authorization` with who gave written permission and where it is filed, at least ten
  characters; the text is recorded in the report. An address with a user name or password in
  it, or one that is not http or https, is refused.
- **It changes data only with `--allow-writes`.** Without it, a test that sends POST, PUT,
  PATCH or DELETE is skipped, and the finding stays.
- **Secrets stay out.** Tokens are read from `FINDINGS_USER_TOKEN`, `FINDINGS_OTHER_ID`,
  `FINDINGS_PATH_ID`, `ROLE_<NAME>_TOKEN`, and the `_COOKIE` forms of the same. The report
  says which were set, never their values.

## What it writes (`--out-dir`)

| File | What it is |
|---|---|
| `report.md`, `report.html` | The report. The HTML reads well on a phone and prints cleanly. |
| `run.json` | Every step, every confirmation, what changed since the last run, what needs a person. |
| `tests-from-findings.py`, `tests-from-permissions.py` | The tests it ran. Run them yourself to see the same result. |
| `requirement-links.yaml` | The links a model proposed, all `confirmed: false`. |

## Using a model

No model is needed. With one, it proposes links. A local model through any OpenAI-compatible
server is free and sends nothing out:

```bash
ATA_MODEL_URL=http://localhost:11434/v1 ATA_MODEL_NAME=llama3.2 \
  python cli.py agent app -r requirements.md --out-dir agent-run
```

The model is sent each requirement and the names of routes and handlers. It is never sent
source code. `--no-model` turns it off even if one is configured. Confirm the proposals in
`requirement-links.yaml`, then pass the file back with `--links`.

## What it has been tried on

- Small applications with planted faults, in this project's tests.
- **Four real running applications**: the Flask project's tutorial application (cookie
  sign-in), the FastAPI full-stack template (tokens, an admin role, PostgreSQL), and two of
  our own: Agent Escrow (keys and roles) and Verdict's web interface (no sign-in at all).
  The first run on each of the first two was wrong: five false alarms out of five on one, and
  a real hole reported as cleared on the other. The fourth showed that an application with no
  sign-in by design was reported as a list of faults; it is now also one question for a
  person. `docs/real-code-trial.md` says what was wrong and what changed.
  `trials/live_flask.py` repeats the first trial on every change.

That is all. Four small applications, two of them ours, are not evidence about yours. Its
browser and journey steps have run only on the demo site.

## What it cannot do yet

- Its memory is of results, not of decisions. It cannot yet remember that a person looked at
  a finding and judged it acceptable.
- It does not yet use request bodies to settle findings about missing columns or request
  shapes.
- It does not write journeys itself. `python cli.py draft-journeys` drafts them from requirements,
  and it runs only the ones a person has confirmed.
- It signs in with one request only (`--sign-in`). A CSRF token, a second factor or a
  sign-in on another site needs you to sign in and pass the cookie or token yourself.
- It does not handle forms protected by a CSRF token. A POST without one is refused for that
  reason, which reads as "refused" whoever sent it.
- It does not read requirements from a ticket system. A pasted ticket can be turned into
  requirements and draft journeys first, with `python cli.py ticket` (docs/automation.md).
