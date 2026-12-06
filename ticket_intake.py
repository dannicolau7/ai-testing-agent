"""
ticket_intake.py — turn a pasted bug report or feature request into something that can be checked.

A ticket is free text: a title, some steps, what should happen, what happens instead. Nothing
in the rest of this tool can use it in that form. Here it becomes three files:

1. `<ID>-requirements.md`: the sentences of the ticket that say what the application should
   do, each with an id (`BUG-142.1`, `BUG-142.2`). `audit --requirements` reads this file.
2. `<ID>-journeys.yaml`, when the application is running (`--url`): a draft journey for each
   of those sentences (journey_drafts.py), marked `confirmed: false`.
3. `<ID>-intake.md`: what was taken from the ticket, what was left out, and what to do next.

Once a person has confirmed the journeys, `ticket-verify` runs them. For a bug, a journey that
fails at a check says the defect is there; after the fix the same journey passes, and stays as
the regression test. For a feature, the journeys fail until the feature is built.

The rules are the same as everywhere else in this tool:

- Nothing is written by a model. Every requirement line is a sentence copied from the ticket
  word for word. Where the ticket has its own headings ("Expected", "Actual", "Steps to
  reproduce", "Acceptance criteria") they are followed and no model is asked. Where it has
  none, a model is asked which numbered sentences say what should happen, and it answers with
  numbers only.
- The ticket is not trusted. It is shown to the model as numbered data, and the worst it can
  do is make the model pick a wrong number, which a person sees in the requirements file.
- Likely secrets (passwords, tokens, keys, cookies) are removed before anything is sent to a
  model or written to a file. This is a net, not a guarantee: read a ticket before pasting it.
- Nothing is run until a person sets `confirmed: true`.

Unlike the other commands, this one sends the ticket's own text to the model, so with a model
that is not on your machine the ticket leaves it. `--no-model` uses the headings only.

    python cli.py ticket bug-142.txt --app path/to/app --url http://localhost:3000
    python cli.py ticket-verify BUG-142-journeys.yaml --url http://localhost:3000
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from urllib.parse import urlparse

import journey_drafts
from traceability import ID_PATTERN, Requirement

MAX_TICKET_CHARS = 200_000
MAX_STATEMENTS = 80
MAX_STATEMENT_CHARS = 300
MAX_REQUIREMENTS = 12
MAX_QUOTES_LISTED = 20
MAX_PAGES_FROM_TICKET = 10

KINDS = ("bug", "feature", "unknown")

REMOVED = "[removed]"

# ── Removing likely secrets ───────────────────────────────────────────────────

_SECRET_PATTERNS = (
    # A private key block, whole.
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    # Authorization and cookie headers: everything after the name.
    re.compile(r"(?im)\b((?:proxy-)?authorization|cookie|set-cookie|x-api-key|x-auth-token)(\s*[:=]\s*)[^\r\n]+"),
    # Bearer / Basic / Token credentials anywhere.
    # The value has to hold a digit or mixed case: "Bearer authentication" and "Basic subscription" are prose.
    re.compile(r"\b((?i:bearer|basic))(\s+)(?=[A-Za-z0-9._~+/=-]{0,400}?(?:[0-9]|[a-z][A-Z]))[A-Za-z0-9._~+/=-]{8,}"),
    # name = value, where the name says it is a secret. The name may be the end of a longer one
    # (DB_PASSWORD). Also `--password Winter2026x`: a name, a space, and a word with a digit in it.
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])([A-Za-z0-9_.-]{0,60}?(?:pass(?:word|phrase|wd)?|pwd|secret|token|"
               r"(?:api|access|private|secret|encryption|signing)[_ -]?key|client[_-]?secret|credentials?|"
               r"sess(?:ion)?[_ -]?id|otp)(?:_key)?\\?[\"']?)(\s*[:=]\s*|\s+(?=\S{0,200}\d))"
               r"(\\?\"(?:\\.|[^\"\\\r\n])+\"|'[^'\r\n]+'|[^\s\"']\S{3,})"),
    # curl -u user:password
    re.compile(r"(?i)((?:\s-u|--user)\s+[^\s:]{1,200}:)()\S+"),
    # A Slack webhook: the path is the secret.
    re.compile(r"(?i)(hooks\.slack\.com/services/)()\S+"),
    # A user and password inside an address: scheme://user:password@host
    re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{1,20}://[^\s/:@]{0,200}:)()[^\s@]{1,200}(?=@)"),
    # Shapes of well-known keys, and JSON web tokens.
    re.compile(r"\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_A-Za-z0-9]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat|glpat|xox[abprs])[-_][A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"),
)


def redact(text: str) -> Tuple[str, int]:
    """The text with likely secrets replaced by `[removed]`, and how many were replaced."""
    count = 0

    def keep_name(match):
        nonlocal count
        if match.group(0).endswith(REMOVED):
            return match.group(0)
        count += 1
        if match.re.groups >= 2:
            return f"{match.group(1)}{match.group(2)}{REMOVED}"
        return REMOVED

    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(keep_name, text)
    return text, count


# Characters that move a terminal's cursor, hide text or reverse its direction. A ticket has no
# use for them, and they would reach the screen and the files of the person reading the result.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


# ── Reading the ticket ────────────────────────────────────────────────────────

_SECTIONS = (
    ("expected", re.compile(
        r"expected(?: results?| behaviou?r| outcome)?|should be|acceptance criteria|acceptance|desired behaviou?r|"
        r"definition of done|requirements?|what should happen", re.IGNORECASE)),
    ("actual", re.compile(
        r"actual(?: results?| behaviou?r| outcome)?|observed(?: results?| behaviou?r)?|what happens|what happened|"
        r"current behaviou?r|instead|what went wrong", re.IGNORECASE)),
    ("steps", re.compile(
        r"steps(?: to reproduce)?|to reproduce|how to reproduce|repro(?:duction)?(?: steps)?|reproduce", re.IGNORECASE)),
    ("other", re.compile(
        r"environment|env|versions?|browser|device|logs?|stack ?trace|attachments?|screenshots?|severity|priority|"
        r"labels?|assignee|reporter|workaround|notes?|additional (?:context|information)|links?", re.IGNORECASE)),
    ("", re.compile(r"title|summary|description|details|background|context|problem|user story|story|overview|"
                    r"describe the (?:bug|problem|issue)|bug description|bug report|issue", re.IGNORECASE)),
)
_FEATURE_HEADINGS = re.compile(r"acceptance criteria|acceptance|user story|story|definition of done|requirements?", re.IGNORECASE)
_USER_STORY = re.compile(r"as an? [\w -]{1,40},? i (?:want|need|would like|can)\b", re.IGNORECASE)
_TITLE_HEADINGS = re.compile(r"title|summary", re.IGNORECASE)
# List marks, Jira's "# " numbered item included.
_BULLET = re.compile(r"^\s*(?:[-*+•]+\s+|#\s+|\d{1,2}[.)]\s+|\[[ xX]?\]\s+)+")
_JIRA_HEADING = re.compile(r"^\s*h[1-6]\.\s+")
_CODE_MARK = re.compile(r"^\s*(?:```|\{code(?::[^}]*)?\}|\{noformat\})")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"'(])")


@dataclass
class Statement:
    number: int              # as shown to the model, from 1
    text: str
    line: int                # line of the ticket it came from
    section: str = ""        # expected | actual | steps | other | "" when the ticket does not say


@dataclass
class Intake:
    id: str
    kind: str = "unknown"                 # bug | feature | unknown
    kind_from: str = ""                   # how the kind was decided
    title: str = ""
    statements: List[Statement] = field(default_factory=list)
    expected: List[Statement] = field(default_factory=list)
    expected_from: str = ""
    actual: List[Statement] = field(default_factory=list)
    steps: List[Statement] = field(default_factory=list)
    redacted: int = 0
    left_out: int = 0                     # statements beyond MAX_STATEMENTS
    discarded: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    id_is_fallback: bool = False          # the ticket names no id of its own and none was given

    @property
    def requirements(self) -> List[Requirement]:
        return [Requirement(f"{self.id}.{i}", s.text, s.line) for i, s in enumerate(self.expected, 1)]


class IntakeError(ValueError):
    """The ticket cannot be turned into requirements; the message says what to do."""


def _heading(line: str, first: bool = False) -> Optional[Tuple[str, str, str]]:
    """(section, heading words, rest of the line) when the line starts a labelled part of the ticket.

    `first`: nothing has been read yet, so a single `# Title` line is the ticket's title and
    not the first item of a Jira numbered list.
    """
    jira = bool(_JIRA_HEADING.match(line))
    body = _JIRA_HEADING.sub("", line).strip()
    hashes = len(body) - len(body.lstrip("#"))
    stripped = body.lstrip("#>").strip()
    stripped = re.sub(r"^[*_]{1,3}(.+?)[*_]{1,3}(\s*:?)", r"\1\2", stripped)        # **Expected**: …
    stripped = re.sub(r"^[*_]{1,3}(.+?:)[*_]{1,3}", r"\1", stripped)                # **Expected:** …
    for section, pattern in _SECTIONS:
        match = re.match(r"(" + pattern.pattern + r")\s*(?::|\s[-–—]\s|$)\s*(.*)$", stripped, re.IGNORECASE)
        if match:
            return section, match.group(1), match.group(2).strip()
    # A heading this tool does not know: what follows is not assumed to be anything. Only a line
    # marked as a heading counts. A short line ending in a colon ("The page shows:") does not:
    # what follows it still belongs to the part of the ticket it is in.
    if stripped and (jira or hashes >= 2 or (hashes == 1 and first)):
        return "", stripped.rstrip(":"), ""
    return None


def _lead_in(line: str) -> bool:
    """A short line that only introduces a list: "The page shows:", "Scenario 1:"."""
    text = _BULLET.sub("", line).strip()
    return text.endswith(":") and len(text.split()) <= 5 and not re.search(r"[.!?]\s", text)


def split(text: str) -> Tuple[List[Statement], int, str, bool]:
    """The ticket as numbered statements; how many were left out; its title; whether it reads as a feature.

    A statement is a line, or a sentence of a long line. Headings are not statements: they
    say which part of the ticket the statements under them belong to.
    """
    statements: List[Statement] = []
    left_out = 0
    section, title, feature_heading = "", "", False
    in_code = False
    for number, raw in enumerate(text.splitlines(), 1):
        mark = _CODE_MARK.match(raw)
        if mark:
            # A block opened and closed on one line is skipped and opens nothing.
            rest = raw[mark.end():]
            if not ("```" in rest or "{code}" in rest or "{noformat}" in rest):
                in_code = not in_code
            continue
        if not raw.strip():
            continue
        body = raw
        heading = None if in_code else _heading(raw, first=not statements and not title)
        if heading is not None:
            section, words, body = heading
            if _FEATURE_HEADINGS.fullmatch(words.strip()):
                feature_heading = True
            if body and not title and _TITLE_HEADINGS.fullmatch(words.strip()):
                title = journey_drafts._one_line(body, 160)
                continue
            if not body:
                # An unlabelled first line such as "# Checkout total is wrong" is the title.
                if not title and not statements and section == "" and not any(
                        p.fullmatch(words.strip()) for _, p in _SECTIONS):
                    title = journey_drafts._one_line(words, 160)
                continue
        if heading is None and not in_code and _lead_in(body):
            continue
        body = _BULLET.sub("", body).strip().strip("|").strip()
        if not body or not re.search(r"\w", body):
            continue
        pieces = [body] if in_code or len(body) <= MAX_STATEMENT_CHARS else _SENTENCE_END.split(body)
        for piece in pieces:
            piece = journey_drafts._one_line(piece, MAX_STATEMENT_CHARS)
            if not piece:
                continue
            if len(statements) >= MAX_STATEMENTS:
                left_out += 1
                continue
            statements.append(Statement(len(statements) + 1, piece, number, "other" if in_code else section))
            if not in_code and _USER_STORY.match(piece):
                feature_heading = True
    if not title and statements:
        title = statements[0].text[:160]
    # "BUG-142: Renaming fails" → "Renaming fails": the id is kept separately.
    title = re.sub(r"^[\[(]?" + ID_PATTERN.pattern + r"[\])]?\s*[:.\-–—]?\s*(?=\S)", "", title)
    return statements, left_out, title, feature_heading


FALLBACK_ID = "TKT-1"        # an id the requirements reader accepts: 2 to 5 capital letters
_OWN_ID = re.compile(r"^\s*(?:h[1-6]\.\s+|[#>*_\s]+)?[\[(]?(?:(?:ticket|issue|key|id|bug|story|task)\s*[:#]?\s*)?"
                     + ID_PATTERN.pattern, re.IGNORECASE)


def find_id(text: str) -> str:
    """The id the ticket gives itself: one that leads one of its first lines. "" when it has none.

    An id mentioned inside a sentence ("found while testing BUG-142") is another ticket's.
    """
    for line in text.splitlines()[:5]:
        match = _OWN_ID.match(line)
        if match and match.group(1).isupper():
            return match.group(1).split(".")[0]
    return ""


def ticket_id(text: str, given: str = "") -> str:
    """The id requirement lines are numbered under: the one given, else the ticket's own, else TKT-1."""
    if given:
        if not ID_PATTERN.fullmatch(given.strip()) or "." in given:
            raise IntakeError(f"--id must look like BUG-142 or FEAT-7 (2 to 5 capital letters, a dash, a number): {given[:40]}")
        return given.strip()
    return find_id(text) or FALLBACK_ID


# ── Asking the model ──────────────────────────────────────────────────────────

Q_KIND = """A ticket from a software project, as numbered statements:
{statements}

What is this ticket?
1. A defect: something that exists and works wrongly.
2. A new feature, or a change to how something works.
0. Cannot tell.
Answer with the number only."""

Q_EXPECTED = """A ticket from a software project, as numbered statements:
{statements}

Which statements say what the application should do: the expected behaviour, or the acceptance criteria? Leave out the steps to reproduce, what goes wrong, and background. If none does, answer 0.
Answer with the numbers only, separated by commas."""

Q_ACTUAL = """A ticket from a software project, as numbered statements:
{statements}

Which statements say what goes wrong: what the application does now, that it should not? If none does, answer 0.
Answer with the numbers only, separated by commas."""

Q_SEE = """Requirement: "{text}"

Texts quoted in the ticket:
0. none of these
{choices}

After the user has done what the requirement describes and it worked, which one of these texts does the page show? If none, answer 0.
Answer with the number only."""


def _listing(statements: List[Statement]) -> str:
    labels = {"expected": "under Expected", "actual": "under Actual", "steps": "under Steps", "other": "other"}
    return "\n".join(
        f"{s.number}. " + (f"[{labels[s.section]}] " if s.section in labels else "") + journey_drafts._quote(s.text)
        for s in statements)


def _ask_many(backend, question: str, count: int, intake: Intake, about: str) -> Optional[List[int]]:
    answer = backend.complete(question, max_tokens=48)
    picked = journey_drafts._pick_many(answer, count)
    if picked is None:
        intake.discarded.append(f"{about}: answer {answer.strip()[:40]!r} was not a list of numbers on the list")
    return picked


def read(text: str, backend=None, given_id: str = "", kind: str = "") -> Intake:
    """Read a ticket. `backend` may be None: then only the ticket's own headings are used."""
    if kind and kind not in ("bug", "feature"):
        raise IntakeError("--kind is bug or feature")
    text = _CONTROL.sub("", text)
    clean, redacted = redact(text[:MAX_TICKET_CHARS])
    statements, left_out, title, feature_heading = split(clean)
    if not statements:
        raise IntakeError("The ticket is empty: there is no sentence in it.")
    intake = Intake(ticket_id(clean, given_id), title=title, statements=statements, redacted=redacted,
                    left_out=left_out)
    intake.id_is_fallback = not given_id and not find_id(clean)
    if len(text) > MAX_TICKET_CHARS:
        intake.notes.append(f"The ticket is very long: only its first {MAX_TICKET_CHARS} characters were read.")
    if left_out:
        intake.notes.append(f"The ticket is long: {left_out} statement(s) after the first {MAX_STATEMENTS} were not read.")
    by_section = {name: [s for s in statements if s.section == name] for name in ("expected", "actual", "steps")}
    intake.steps = by_section["steps"]
    listing = _listing(statements)

    # What kind of ticket.
    if kind:
        intake.kind, intake.kind_from = kind, "given with --kind"
    elif by_section["actual"] or by_section["steps"]:
        intake.kind, intake.kind_from = "bug", "the ticket has a part for what goes wrong or how to reproduce it"
    elif feature_heading:
        intake.kind, intake.kind_from = "feature", "the ticket has acceptance criteria or a user story"
    elif backend is not None:
        answer = backend.complete(Q_KIND.format(statements=listing), max_tokens=6)
        picked = journey_drafts._pick(answer, 2)
        if picked is None:
            intake.discarded.append(f"kind: answer {answer.strip()[:40]!r} was not a number on the list")
        elif picked:
            intake.kind, intake.kind_from = ("bug", "feature")[picked - 1], "chosen by the model"
    if intake.kind == "unknown":
        intake.notes.append("Whether this is a bug or a feature is not known. Pass --kind bug or --kind feature.")

    # What the application should do.
    if by_section["expected"]:
        chosen, intake.expected_from = by_section["expected"], "the ticket's own heading"
    elif backend is not None:
        numbers = _ask_many(backend, Q_EXPECTED.format(statements=listing), len(statements), intake, "expected")
        if numbers is None:
            raise IntakeError(
                "The model's answer about what the ticket expects could not be used, and the ticket has no "
                "`Expected:` or `Acceptance criteria:` heading. Add one and run again.")
        chosen = [statements[n - 1] for n in sorted(numbers)]
        intake.expected_from = "chosen by the model, by number"
    else:
        raise IntakeError(
            "The ticket has no `Expected:` or `Acceptance criteria:` heading, and no model is configured to "
            "pick out what it expects. Add the heading above the sentences that say what should happen, or "
            "set ATA_MODEL_URL (a local model, free) or ANTHROPIC_API_KEY.")
    if not chosen:
        raise IntakeError(
            "Nothing in the ticket says what the application should do, so there is nothing to check. "
            "Add an `Expected:` line to the ticket.")
    if len(chosen) > MAX_REQUIREMENTS:
        intake.notes.append(f"{len(chosen) - MAX_REQUIREMENTS} more expected statement(s) were left out: "
                            f"only the first {MAX_REQUIREMENTS} are used. Split the ticket.")
        chosen = chosen[:MAX_REQUIREMENTS]
    intake.expected = chosen

    # What goes wrong (bugs).
    if by_section["actual"]:
        intake.actual = by_section["actual"]
    elif intake.kind == "bug" and backend is not None:
        numbers = _ask_many(backend, Q_ACTUAL.format(statements=listing), len(statements), intake, "actual")
        taken = {s.number for s in intake.expected}
        intake.actual = [statements[n - 1] for n in sorted(numbers or []) if n not in taken]
    if intake.kind == "bug" and not intake.actual:
        intake.notes.append("The ticket does not say what goes wrong, only what should happen.")
    return intake


# ── What the ticket names ─────────────────────────────────────────────────────

_QUOTED = re.compile(r"“([^”\n]{2,80})”|\"([^\"\n]{2,80})\"|`([^`\n]{2,80})`|(?<![\w])'([^'\n]{2,80})'(?![\w])")
_URL = re.compile(r"https?://[^\s)>\]\"'`]+")
_PATH = re.compile(r"(?<![\w:/.<])(/[A-Za-z0-9][\w\-]*(?:/[\w\-]+)*)/?(?![\w/.])")
_AFTER_METHOD = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+$")


def quotes_in(text: str) -> List[str]:
    """Texts the ticket puts in quotes, in order, once each."""
    out: List[str] = []
    for match in _QUOTED.finditer(text):
        value = next(g for g in match.groups() if g is not None).strip()
        if len(value) >= 2 and REMOVED not in value and value not in out:
            out.append(value)
    return out


def pages_named(intake: Intake) -> List[str]:
    """Page addresses the ticket mentions, as paths. A path after GET/POST/… is a request, not a page."""
    out: List[str] = []

    def add(path: str):
        path = path.rstrip("/") or "/"
        # Only a plain path on the application's own site. Nothing that names another address, climbs
        # out of the folder, or looks like signing out or deleting: the ticket is not trusted, and the
        # survey opens what is listed here while signed in. A person can still pass such a page with --page.
        plain = re.fullmatch(r"(?:/[A-Za-z0-9][A-Za-z0-9_\-]*)+", path)
        if not plain or journey_drafts._LINK_ACTS.search(path):
            return
        if path not in out and not path.lower().startswith("/api/"):
            out.append(path)

    for statement in intake.statements:
        text = statement.text
        for match in _URL.finditer(text):
            add(urlparse(match.group(0).rstrip(".,;:")).path or "/")
        text = _URL.sub(" ", text)
        for match in _PATH.finditer(text):
            if not _AFTER_METHOD.search(text[:match.start()]):
                add(match.group(1))
    return out[:MAX_PAGES_FROM_TICKET]


# ── Drafting journeys from the ticket ─────────────────────────────────────────


def draft(intake: Intake, pages: List[journey_drafts.PageSurvey], model, backend,
          progress=None) -> List[journey_drafts.Draft]:
    """A draft journey for each expected statement, using what the ticket itself quotes and lists."""
    wrong_only = [q for q in quotes_in(" \n".join(s.text for s in intake.actual))]
    expected_quotes = quotes_in(" \n".join(s.text for s in intake.expected))
    wrong_only = [q for q in wrong_only if q not in expected_quotes]
    drafts: List[journey_drafts.Draft] = []
    for index, req in enumerate(intake.requirements, 1):
        if progress:
            progress(index, len(intake.requirements), req.id)
        # The model is shown the sentence with the ticket's title, so "The total updates" has a subject.
        context = req.text if not intake.title or intake.title == req.text else f"{req.text} (ticket: {intake.title})"
        one = journey_drafts.draft_one(Requirement(req.id, context, req.line), pages, model, backend)
        one.name = journey_drafts._one_line(req.text, 160) or req.id
        if one.drafted:
            _see_from_ticket(one, req, quotes_in(req.text) or expected_quotes, backend)
            _check_after_reload(one, intake)
            if intake.steps:
                listed = "; ".join(f"{i}) {s.text}" for i, s in enumerate(intake.steps[:12], 1))
                one.notes.append("The ticket's own steps, to compare with the steps above: " + listed[:600])
            for quote in wrong_only[:3]:
                one.notes.append(f"The ticket quotes “{quote}” where it says what goes wrong. If the page must not "
                                 f"show it, add the step `not_see: {quote}`.")
        drafts.append(one)
    return drafts


_RELOAD = re.compile(r"\b(?:reload(?:s|ed|ing)?|refresh(?:es|ed|ing)?|re-?open(?:s|ed|ing)?|come back|comes back|"
                     r"coming back|sign(?:s|ed|ing)? back in|log(?:s|ged|ging)? back in)\b", re.IGNORECASE)


def _check_after_reload(one: journey_drafts.Draft, intake: Intake) -> None:
    """Where the ticket talks about reloading, open the page again and look for what was typed.

    A fixed rule, no model: what the page shows right after a click may only be in the page.
    Opening it again shows what was stored.
    """
    if not any(_RELOAD.search(s.text) for s in intake.steps + intake.expected + intake.actual):
        return
    opened = [value for kind, value in one.steps if kind == "open"]
    typed = [value["value"] for kind, value in one.steps if kind == "fill" and isinstance(value, dict)
             and str(value["value"]).startswith("Draft ")]
    if not opened or not typed or one.steps[-1] == ("see", typed[0]):
        return
    one.steps += [("open", opened[-1]), ("see", typed[0])]
    one.notes.append(f"The ticket talks about reloading, so the page is opened again and must still show “{typed[0]}”: "
                     "what was typed has to survive a reload. Remove the last two steps if that is not what the ticket means.")


def _see_from_ticket(one: journey_drafts.Draft, req: Requirement, quotes: List[str], backend) -> None:
    """Let the model pick, by number, which quoted text the page should show; use it as the `see` step."""
    quotes = quotes[:MAX_QUOTES_LISTED]
    if not quotes:
        return
    question = Q_SEE.format(text=journey_drafts._quote(req.text),
                            choices=journey_drafts._numbered([journey_drafts._quote(q) for q in quotes]))
    picked = journey_drafts._ask(backend, question, len(quotes), one, "text to see")
    if not picked:
        return
    text = quotes[picked - 1]
    one.steps = [step for step in one.steps if step[0] != "see"]
    one.steps.append(("see", text))
    one.notes = [n for n in one.notes if not n.startswith(("`see` assumes", "Nothing checks what the page shows"))]
    one.notes.insert(0, f"`see` looks for “{text}”, which the ticket quotes. Check it is what the page shows when this works.")


# ── The files ─────────────────────────────────────────────────────────────────


def requirements_file(intake: Intake) -> str:
    lines = [
        f"# Requirements taken from ticket {intake.id} ({intake.kind})",
        "",
        "<!-- Each line below is a sentence copied from the ticket word for word; none was written by a model.",
        f"     How they were picked: {intake.expected_from}. Read them: delete a line that is not something the",
        "     application should do, and add what is missing. -->",
        "",
    ]
    lines += [f"- {req.id}  {req.text}" for req in intake.requirements]
    return "\n".join(lines) + "\n"


def journeys_file(intake: Intake, drafts: List[journey_drafts.Draft], proposed_by: str, base_url: str) -> str:
    return journey_drafts.dump(drafts, proposed_by, base_url, extra={"ticket": {"id": intake.id, "kind": intake.kind}})


def summary(intake: Intake, drafts: Optional[List[journey_drafts.Draft]], files: dict, why_no_drafts: str = "") -> str:
    """What was taken from the ticket and what to do next, as Markdown."""
    kind = {"bug": "Bug", "feature": "Feature", "unknown": "Not known whether bug or feature"}[intake.kind]
    lines = [f"# Ticket {intake.id}: {intake.title}", "",
             f"**{kind}**" + (f" ({intake.kind_from})." if intake.kind_from else "."), ""]
    lines += [f"## What the application should do ({len(intake.expected)})", "",
              f"Picked by: {intake.expected_from}. Copied from the ticket word for word.", ""]
    lines += [f"- **{req.id}** {req.text}" for req in intake.requirements] + [""]
    if intake.actual:
        lines += ["## What the ticket says goes wrong", ""] + [f"- {s.text}" for s in intake.actual] + [""]
    if intake.steps:
        lines += ["## The ticket's steps", ""] + [f"{i}. {s.text}" for i, s in enumerate(intake.steps, 1)] + [""]
    if drafts is not None:
        done = [d for d in drafts if d.drafted]
        lines += [f"## Draft journeys ({len(done)} of {len(drafts)})", ""]
        for d in drafts:
            lines.append(f"- **{d.id}**: " + ("drafted, not confirmed" if d.drafted else f"no draft, {d.why_not}"))
        lines.append("")
    elif why_no_drafts:
        lines += ["## Draft journeys", "", why_no_drafts, ""]
    caveats = list(intake.notes)
    if intake.redacted:
        caveats.append(f"{intake.redacted} likely secret(s) (passwords, tokens, keys) were removed from the ticket's "
                       "text before it was used. If any was real, change it: it was in the ticket.")
    caveats += [f"An answer from the model was thrown away ({d})." for d in intake.discarded]
    if caveats:
        lines += ["## Read this", ""] + [f"- {c}" for c in caveats] + [""]
    lines += ["## Next", ""]
    step = 1
    lines.append(f"{step}. Read `{files['requirements']}`. Fix it if a line is not what the ticket means.")
    step += 1
    lines.append(f"{step}. Check the code against it: `python cli.py audit <app folder> --requirements {files['requirements']}`")
    step += 1
    if files.get("journeys"):
        lines.append(f"{step}. Read each journey in `{files['journeys']}` and its notes, then set `confirmed: true`.")
        step += 1
        outcome = ("fail at a check while the bug is there, and pass once it is fixed" if intake.kind == "bug"
                   else "fail until the feature is built, then pass")
        lines.append(f"{step}. Run them against a test environment: `python cli.py ticket-verify {files['journeys']} "
                     f"--url <test environment>`. They should {outcome}.")
        step += 1
        lines.append(f"{step}. Keep the file. The same journeys are the regression test.")
    elif why_no_drafts.startswith("None could be drafted"):
        lines.append(f"{step}. No journey could be drafted for this ticket. Write one by hand: see docs/automation.md.")
    else:
        lines.append(f"{step}. To get draft journeys, run again with `--url <where the application runs>` and a model.")
    return "\n".join(lines) + "\n"


# ── Running the confirmed journeys ────────────────────────────────────────────

_STEP_KIND = re.compile(r"^step (\d+) \((\w+)\)")


def at_a_check(result) -> bool:
    """Whether a failed journey failed where it checks something, not where it was still acting.

    A journey that cannot find its button proves nothing about the ticket: the journey may be
    wrong. Neither does a backend that could not be asked, or a `see` that failed before the
    journey had filled in or pressed what it was going to. One that carried out its steps and
    then did not find what the ticket expects does.
    """
    if result.failed_at == "page_call":
        return True
    if result.failed_at == "backend":
        return "disagree" in (result.detail or "")           # it answered, and with the wrong content
    match = _STEP_KIND.match(result.detail or "")
    if not match or match.group(2) not in ("see", "not_see"):
        return False
    later = [kind for kind, _ in result.journey.steps[int(match.group(1)):]]
    return "fill" not in later and "click" not in later


def ticket_of(text: str) -> dict:
    """The `ticket` entry of a journeys file: its id and kind. Empty values when it has none."""
    import yaml

    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError):
        data = None
    entry = data.get("ticket") if isinstance(data, dict) else None
    entry = entry if isinstance(entry, dict) else {}
    kind = entry.get("kind") if entry.get("kind") in KINDS else "unknown"
    return {"id": journey_drafts._one_line(entry.get("id"), 40), "kind": kind}


def verdict(ticket: dict, results: list, problems: List[str], base_url: str) -> Tuple[str, int]:
    """The report for `ticket-verify`, and the exit code: 0 only when every journey ran and passed."""
    name = ticket.get("id") or "This ticket"
    bug = ticket.get("kind") == "bug"
    failed = [r for r in results if r.outcome == "failed"]
    checked = [r for r in failed if at_a_check(r)]
    stopped = [r for r in failed if not at_a_check(r)]
    passed = [r for r in results if r.outcome == "passed"]
    if not results:
        head = f"**{name}: nothing was run.**"
        rest = ("No journey in the file could be run. The reasons are listed below." if problems
                else "The file has no journeys.")
    elif checked:
        head = f"**{name}: {'reproduced' if bug else 'not met yet'}.**"
        rest = (f"{len(checked)} of {len(results)} journey(s) carried out the steps and the application did not do "
                "what the ticket expects.")
    elif stopped:
        head = f"**{name}: not settled.**"
        rest = (f"{len(stopped)} journey(s) stopped before reaching a check. Either the journey is wrong (a field or "
                "button it names is not there) or that is itself the defect. Read where each stopped.")
    elif problems:
        head = f"**{name}: not settled.**"
        rest = f"The {len(passed)} journey(s) that ran passed, but part of the file was not run."
    else:
        head = f"**{name}: {'not reproduced' if bug else 'met'}.**"
        if bug:
            rest = (f"All {len(passed)} journey(s) passed: the application does what the ticket expects. If the fix is "
                    "in, it holds; keep this file as the regression test. If nothing was fixed yet, these journeys do "
                    "not capture the defect: read them against the ticket again.")
        else:
            rest = f"All {len(passed)} journey(s) passed: the application does what the ticket asks, as far as they check."
    lines = [f"# {name}", "", f"Carried out in a browser at `{base_url}`.", "", head, rest, ""]

    def listed(title: str, rows: list):
        if rows:
            lines.extend([f"## {title} ({len(rows)})", ""])
            for r in rows:
                lines.extend([f"- **{r.journey.id}: {r.journey.name}**", f"  {r.detail}"])
            lines.append("")

    listed("The application did not do what the ticket expects", checked)
    listed("Stopped before a check", stopped)
    if passed:
        lines += [f"## Passed ({len(passed)})", ""] + [f"- **{r.journey.id}: {r.journey.name}**" for r in passed] + [""]
    if problems:
        lines += ["## Not run", ""] + [f"- {p}" for p in problems] + [""]
    lines += ["A journey checks only what its steps say. Passing is not proof that nothing else is wrong.", ""]
    code = 0 if results and not failed and not problems else 1
    return "\n".join(lines), code
