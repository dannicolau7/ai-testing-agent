"""
journey_drafts.py — draft journeys from written requirements, for a person to confirm.

A journey (journeys.py) carries a requirement out in the page and checks the backend agrees.
Writing one by hand for every requirement is the slow part. Here the tool drafts them:

1. A browser opens the application's pages and lists what is on each: the fields a user can
   fill in and the buttons a user can press. Nothing is clicked or typed. Links are followed
   by loading them, except ones that look like signing out or deleting.
2. For each requirement a model is asked a few multiple-choice questions: on which page is
   this done, which button does it, which fields are filled in first, which request should
   the page send, and which request would show the result.
3. The answers become a journey in the same form journeys.py reads, marked
   `confirmed: false`.

The model proposes; it does not decide, and it cannot make anything up:

- It only ever answers with numbers from a list. It cannot name a page, a field, a button or
  a route that is not there, and an answer that is not a number on the list is thrown away
  and recorded.
- It writes no test content. What is typed into each field is chosen by fixed rules from the
  field's type, the requirement's id and the field's own label, and the text the journey then
  looks for is that same typed value.
- Nothing is run. A draft is skipped by `journey`, `agent` and `automate` until a person has
  read it and set `confirmed: true`. A draft can save or delete, like any journey.

What is on a page comes from the application, so it is not trusted: it is shown to the model
as data, and the worst it can do is make the model pick a wrong number, which a person sees
when reading the draft.

The model is sent the requirement, page addresses and headings, field labels, button labels
and route names. It is never sent source code or the text of a page.

    python cli.py draft-journeys path/to/app -r requirements.md --url http://localhost:3000
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urldefrag, urljoin, urlparse

import app_audit
import browser_audit

MAX_PAGES_LISTED = 40
MAX_CHOICES_LISTED = 40
MAX_ROUTES_LISTED = 60

# Field types a `fill` step can type into. Anything else is left for a person.
_TYPED = {"text", "search", "email", "number", "password", "tel", "url", "date", "time",
          "datetime-local", "month", "textarea", ""}
_NOT_FIELDS = {"hidden", "submit", "button", "image", "reset"}

_LOOKS_LIKE = (
    ("email", re.compile(r"e-?mail", re.IGNORECASE)),
    ("password", re.compile(r"pass(word|phrase|code)?\b|\bpin\b", re.IGNORECASE)),
    ("tel", re.compile(r"phone|mobile|\btel\b", re.IGNORECASE)),
    ("url", re.compile(r"\burl\b|website|web ?site|\blink\b", re.IGNORECASE)),
    ("number", re.compile(r"amount|price|quantity|\bqty\b|\bage\b|\bcount\b|\bnumber of\b", re.IGNORECASE)),
)


@dataclass
class FieldSeen:
    label: str               # how a `fill` step finds it: its label, placeholder or name
    type: str = "text"
    form: int = -1           # which form on the page it is in; -1 for none
    required: bool = False


@dataclass
class ButtonSeen:
    text: str
    form: int = -1


@dataclass
class PageSurvey:
    path: str
    heading: str = ""
    fields: List[FieldSeen] = field(default_factory=list)
    buttons: List[ButtonSeen] = field(default_factory=list)
    # Fields left out because an earlier field on the page has the same label: (label, form).
    same_label: List[Tuple[str, int]] = field(default_factory=list)


@dataclass
class Draft:
    id: str
    name: str
    steps: List[Tuple[str, object]] = field(default_factory=list)
    page_must_call: str = ""             # "METHOD /path"
    backend_get: str = ""
    backend_contains: str = ""
    notes: List[str] = field(default_factory=list)       # what a person has to check
    discarded: List[str] = field(default_factory=list)   # answers that could not be used
    why_not: str = ""                    # set when no journey could be drafted

    @property
    def drafted(self) -> bool:
        return bool(self.steps)


# ── Looking at the pages ──────────────────────────────────────────────────────

# Runs in the page. Reads labels and types; changes nothing.
_SURVEY_JS = r"""
() => {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const forms = Array.from(document.forms);
  const visible = (e) => {
    // Inside a closed dialog or a collapsed menu an element has no box: a user cannot use it.
    if (typeof e.checkVisibility === 'function') {
      if (!e.checkVisibility({ checkVisibilityCSS: true })) return false;
    } else {
      const style = getComputedStyle(e);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    }
    return e.getClientRects().length > 0;
  };
  const labelOf = (e) => {
    // The order a browser uses to name a field: aria-label wins over a <label>.
    let text = clean(e.getAttribute('aria-label'));
    if (!text && e.labels && e.labels.length) {
      const copy = e.labels[0].cloneNode(true);
      copy.querySelectorAll('input,select,textarea,button').forEach((c) => c.remove());
      text = clean(copy.innerText || copy.textContent);
    }
    return text || clean(e.getAttribute('placeholder')) || clean(e.getAttribute('name'));
  };
  const fields = Array.from(document.querySelectorAll('input, textarea, select'))
    .filter((e) => visible(e) && !e.disabled && !e.readOnly)
    .map((e) => ({
      label: labelOf(e),
      type: e.tagName === 'TEXTAREA' ? 'textarea' : e.tagName === 'SELECT' ? 'select' : (e.getAttribute('type') || 'text').toLowerCase(),
      form: forms.indexOf(e.form),
      required: !!e.required,
    }));
  const buttons = Array.from(document.querySelectorAll('button, input[type=submit], input[type=button], [role=button]'))
    .filter((e) => visible(e) && !e.disabled)
    .map((e) => ({
      text: clean(e.getAttribute('aria-label') || e.innerText || e.value || e.getAttribute('title')),
      form: forms.indexOf(e.form || e.closest('form')),
    }));
  const h = document.querySelector('h1, h2');
  return { heading: clean(h ? h.innerText : document.title), fields, buttons };
}
"""


def page_from(path: str, raw: dict) -> PageSurvey:
    """A page as the drafting step uses it, from what was read in the browser.

    Fields and buttons without a label cannot be found again by a journey, so they are left
    out. So is a second field or button with the same label as an earlier one: a step that
    names it would act on the first.
    """
    survey = PageSurvey(path=path, heading=_one_line(raw.get("heading"), 80))
    seen_fields, seen_buttons = set(), set()
    for item in raw.get("fields") or []:
        if not isinstance(item, dict):
            continue
        label, kind = _one_line(item.get("label"), 80), str(item.get("type") or "text").lower()
        if not label or kind in _NOT_FIELDS:
            continue
        if label.lower() in seen_fields:
            survey.same_label.append((label, _int(item.get("form"))))
            continue
        seen_fields.add(label.lower())
        survey.fields.append(FieldSeen(label, kind, _int(item.get("form")), bool(item.get("required"))))
    for item in raw.get("buttons") or []:
        if not isinstance(item, dict):
            continue
        text = _one_line(item.get("text"), 80)
        if not text or text.lower() in seen_buttons:
            continue
        seen_buttons.add(text.lower())
        survey.buttons.append(ButtonSeen(text, _int(item.get("form"))))
    return survey


# Links the survey does not follow: opening them is itself an action, or they carry a secret.
_LINK_ACTS = re.compile(r"log[ _-]?out|sign[ _-]?out|delete|remove|destroy|unsubscribe|revoke|deactivate", re.IGNORECASE)
_QUERY_SECRET = re.compile(r"(?:^|[?&])[^=&]*(?:token|key|sig|signature|session|auth|code|pass(?:word)?|secret)[^=&]*=",
                           re.IGNORECASE)


def survey(start: str, extra_paths: Optional[List[str]] = None, max_pages: int = 25,
           headers: Optional[Dict[str, str]] = None, timeout_ms: int = 15000,
           report: Optional[dict] = None) -> List[PageSurvey]:
    """Open the start page, follow same-site links, and list each page's fields and buttons.

    Nothing is typed and nothing is clicked. A link is followed with a plain page load, so a
    link that signs out or deletes when merely opened is not followed, and neither is one
    whose address carries a token. `extra_paths` are pages to open as well, for pages no link
    leads to. `report`, when given, is filled with what was left out: `not_opened` (pages past
    the limit) and `links_skipped`.

    Page addresses are recorded relative to `start`, the way a journey's `open` step is read.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise browser_audit.BrowserUnavailable(
            "Drafting journeys needs Playwright: pip install playwright && playwright install chromium") from exc

    parsed = urlparse(start)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    base = parsed.path.rstrip("/")            # journeys are run against `start`, so paths are relative to it
    queue = [start]
    skipped = 0
    for extra in extra_paths or []:
        # urljoin resolves "..", and turns "http://other/x" into that address: check where it lands.
        target = urldefrag(urljoin(origin + base + "/", str(extra).lstrip("/")))[0]
        if target == origin + base or target.startswith(origin + base + "/"):
            queue.append(target)
        else:
            skipped += 1
    visited: set = set()
    listed: set = set()
    pages: List[PageSurvey] = []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(executable_path=os.environ.get("ATA_BROWSER_PATH") or None)
        except PlaywrightError as exc:
            raise browser_audit.BrowserUnavailable(
                "No browser could be started. Run `playwright install chromium`, or set ATA_BROWSER_PATH. "
                f"({str(exc).splitlines()[0][:120]})") from exc
        context = browser_audit.signed_in_context(browser, start, headers)
        try:
            while queue and len(pages) < max_pages:
                url = urldefrag(queue.pop(0))[0]
                if url in visited:
                    continue
                visited.add(url)
                page = context.new_page()
                try:
                    response = page.goto(url, wait_until="networkidle", timeout=timeout_ms)
                    if response is None or response.status >= 400:
                        continue
                    kind = (response.headers.get("content-type") or "").lower()
                    if kind and "html" not in kind:
                        continue
                    # Where the browser ended up: a redirect to a sign-in page must not be listed
                    # under the address that was asked for.
                    url = urldefrag(page.url)[0]
                    raw = page.evaluate(_SURVEY_JS)
                    links = page.eval_on_selector_all(
                        "a[href]", "els => els.map(e => [e.getAttribute('href'), (e.innerText || '').slice(0, 80)])")
                except PlaywrightError:
                    continue
                finally:
                    page.close()
                visited.add(url)
                landed = urlparse(url)
                path = landed.path or "/"
                if not (url == origin or url.startswith(origin + "/")) or url in listed:
                    continue
                if base and path != base and not path.startswith(base + "/"):
                    continue                      # outside the part of the site the journeys run against
                path = path[len(base):] or "/"
                if landed.query:
                    path += "?" + landed.query
                # An address a step could not name safely, or one the model's prompt should not carry.
                if path != _one_line(path, 200) or '"' in path or path.startswith("//") or "://" in path.split("?")[0]:
                    continue
                listed.add(url)
                pages.append(page_from(path, raw if isinstance(raw, dict) else {}))
                for link in links or []:
                    href, text = (link + ["", ""])[:2] if isinstance(link, list) else (link, "")
                    if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                        continue
                    target = urldefrag(urljoin(url, href))[0]
                    if not (target == origin or target.startswith(origin + "/")) or target in visited \
                            or target in queue or browser_audit._STATIC.search(urlparse(target).path):
                        continue
                    if _LINK_ACTS.search(text or "") or _LINK_ACTS.search(urlparse(target).path) \
                            or _QUERY_SECRET.search("?" + urlparse(target).query):
                        skipped += 1
                        continue
                    queue.append(target)
        finally:
            context.close()
            browser.close()
    if report is not None:
        report["not_opened"] = len([u for u in dict.fromkeys(queue) if urldefrag(u)[0] not in visited])
        report["links_skipped"] = skipped
    return pages


# ── What to type ──────────────────────────────────────────────────────────────


def value_for(field_seen: FieldSeen, requirement_id: str) -> Optional[str]:
    """What a draft types into a field, by fixed rules. None when a `fill` step cannot do it.

    Values carry the requirement's id, so a journey's result can be told apart from other
    data in the test environment. Nothing here comes from a model.
    """
    kind = field_seen.type
    if kind not in _TYPED:
        return None
    if kind in ("text", "search", ""):
        for looks, pattern in _LOOKS_LIKE:
            if pattern.search(field_seen.label):
                kind = looks
                break
    slug = re.sub(r"[^a-z0-9]+", "-", requirement_id.lower()).strip("-") or "draft"
    fixed = {
        "email": f"draft-{slug}@example.com",
        "password": f"Draft-{slug}-Pw1!",
        "tel": "+15555550100",
        "url": f"https://example.com/draft-{slug}",
        "number": "7",
        "date": "2030-01-15",
        "time": "09:30",
        "datetime-local": "2030-01-15T09:30",
        "month": "2030-01",
    }
    if kind in fixed:
        return fixed[kind]
    return f"Draft {requirement_id} {field_seen.label.lower()}"[:60]


def _is_marker(field_seen: FieldSeen) -> bool:
    """Free text that the page and the backend can be expected to show again."""
    if field_seen.type not in ("text", "search", "textarea", ""):
        return False
    return not any(pattern.search(field_seen.label) for _, pattern in _LOOKS_LIKE)


# ── Asking the model ──────────────────────────────────────────────────────────

_INTRO = 'Requirement: "{text}"\n\n'

Q_PAGE = _INTRO + """Pages of the application:
0. none of these
{choices}

On which one page does a user carry out the action the requirement describes? If the requirement is not something a user does on one of these pages, answer 0.
Answer with the number only."""

Q_BUTTON = _INTRO + """Buttons on the page {page}:
0. none of these
{choices}

Which one button does the user press to carry out the action the requirement describes? If none of them does it, answer 0.
Answer with the number only."""

Q_FIELDS = _INTRO + """The user will press the button "{button}" on the page {page}. Fields on that page:
0. none of these
{choices}

Which fields does the user fill in before pressing that button? Answer with the numbers only, separated by commas, or 0."""

Q_CALL = _INTRO + """The user presses the button "{button}" on the page {page}. Requests the application's server accepts:
0. none of these, or not sure
{choices}

Which one request should the page send to the server when the user does this?
Answer with the number only."""

Q_READ = _INTRO + """After the action worked, its result is stored on the server. Requests that read from the server:
0. none of these, or not sure
{choices}

Which one request would show the stored result?
Answer with the number only."""


def _one_line(value, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else -1


def _quote(text: str) -> str:
    """Text from the application or a requirement, as it is shown to the model: one line, no quotes."""
    return _one_line(text, 200).replace('"', "'")


def _numbered(items: List[str]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))


def _pick(answer: str, count: int) -> Optional[int]:
    """The number the model chose, or None when the answer is not one number on the list."""
    # "3", "3.", "(3)", "Answer: 3". Not "-1", "1.5" or "1 or 2": those are not one choice.
    match = re.fullmatch(r"(?:(?:the\s+)?(?:answer|option|choice|number)(?:\s+is)?\s*[:=]?\s*)?[(\[#]?([0-9]{1,3})[)\].]?",
                         answer.strip(), re.IGNORECASE)
    if match is None or int(match.group(1)) > count:
        return None
    return int(match.group(1))


def _pick_many(answer: str, count: int) -> Optional[List[int]]:
    """The numbers the model chose, in order and once each. None when the answer is not a list of them."""
    text = answer.strip()
    if not re.fullmatch(r"[0-9]{1,3}(?:\s*(?:,|;|\band\b|\s)\s*[0-9]{1,3}){0,20}\.?", text):
        return None
    numbers = [int(n) for n in re.findall(r"[0-9]{1,3}", text)]
    if not numbers or any(n > count for n in numbers):
        return None
    chosen: List[int] = []
    for n in numbers:
        if n and n not in chosen:
            chosen.append(n)
    return chosen


def _ask(backend, question: str, count: int, draft: Draft, about: str, many: bool = False):
    answer = backend.complete(question, max_tokens=24 if many else 6)
    picked = _pick_many(answer, count) if many else _pick(answer, count)
    if picked is None:
        draft.discarded.append(f"{about}: answer {answer.strip()[:40]!r} was not a number on the list")
    return picked


def draft_one(req, pages: List[PageSurvey], model: Optional[app_audit.AppModel], backend) -> Draft:
    """Draft a journey for one requirement, or say why none was drafted."""
    draft = Draft(req.id, _one_line(req.text, 160) or req.id)
    if not _one_line(req.text, 160):
        draft.why_not = "the requirement has no text on its line"
        return draft
    usable = [p for p in pages if p.buttons][:MAX_PAGES_LISTED]
    if not usable:
        draft.why_not = "no page with a button was found"
        return draft
    if len([p for p in pages if p.buttons]) > MAX_PAGES_LISTED:
        draft.discarded.append("some pages were not shown to the model: there were too many")
    text = _quote(req.text)

    def describe(page: PageSurvey) -> str:
        parts = [_quote(page.path)]
        if page.heading:
            parts.append(f'"{_quote(page.heading)}"')
        if page.fields:
            parts.append("fields: " + ", ".join(_quote(f.label) for f in page.fields[:8]))
        parts.append("buttons: " + ", ".join(_quote(b.text) for b in page.buttons[:8]))
        return "  ".join(parts)

    picked = _ask(backend, Q_PAGE.format(text=text, choices=_numbered([describe(p) for p in usable])),
                  len(usable), draft, "page")
    if not picked:
        draft.why_not = ("the model's answer about the page could not be used" if picked is None
                         else "the model found no page where a user does this")
        return draft
    page = usable[picked - 1]

    buttons = page.buttons[:MAX_CHOICES_LISTED]
    if len(page.buttons) > MAX_CHOICES_LISTED:
        draft.discarded.append(f"{len(page.buttons) - MAX_CHOICES_LISTED} button(s) on {page.path} were not shown to the model")
    picked = _ask(backend, Q_BUTTON.format(text=text, page=page.path, choices=_numbered([_quote(b.text) for b in buttons])),
                  len(buttons), draft, "button")
    if not picked:
        draft.why_not = ("the model's answer about the button could not be used" if picked is None
                         else f"the model found no button on {page.path} that does this")
        return draft
    button = buttons[picked - 1]

    # Which fields to fill. In a form, all of that form's fields: no question is needed.
    if button.form >= 0:
        chosen = [f for f in page.fields if f.form == button.form]
    else:
        # The button is in no form, so any field on the page may belong to it.
        if len(page.fields) > MAX_CHOICES_LISTED:
            draft.discarded.append(f"{len(page.fields) - MAX_CHOICES_LISTED} field(s) on {page.path} were not shown to the model")
        loose = page.fields[:MAX_CHOICES_LISTED]
        chosen = []
        if loose:
            numbers = _ask(backend, Q_FIELDS.format(text=text, button=_quote(button.text), page=page.path,
                                                    choices=_numbered([_quote(f.label) for f in loose])),
                           len(loose), draft, "fields", many=True)
            if numbers is None:
                draft.notes.append("Which fields to fill in is not known: the model's answer could not be used. Add the `fill` steps.")
            else:
                chosen = [loose[n - 1] for n in numbers]

    draft.steps.append(("open", page.path))
    marker = ""
    for seen in chosen:
        value = value_for(seen, req.id)
        if value is None:
            draft.notes.append(f"The field “{seen.label}” ({seen.type}) is not filled in: a `fill` step cannot set it."
                               + (" It is required, so the form will not be sent as drafted." if seen.required else ""))
            continue
        draft.steps.append(("fill", {"field": seen.label, "value": value}))
        if not marker and _is_marker(seen):
            marker = value
    draft.steps.append(("click", button.text))
    for label, form in page.same_label:
        if form == button.form or button.form < 0:
            draft.notes.append(f"Another field on this page is also called “{label}”. A `fill` step reaches only the "
                               "first, so this one is not filled in.")
    if marker:
        draft.steps.append(("see", marker))
        draft.notes.append(f"`see` assumes the page shows “{marker}” afterwards. Change it to what the requirement says the user sees.")
    else:
        draft.notes.append("Nothing checks what the page shows afterwards. Add a `see` step with what the requirement says the user sees.")
    if browser_audit.DESTRUCTIVE.search(button.text):
        draft.notes.append(f"Pressing “{button.text}” may delete, send or pay. Run it in a test environment only.")

    routes = (model.routes if model else [])
    writes = [r for r in routes if r.method in app_audit.MUTATING]
    if len(writes) > MAX_ROUTES_LISTED:
        draft.discarded.append(f"{len(writes) - MAX_ROUTES_LISTED} route(s) that change data were not shown to the model")
    writes = writes[:MAX_ROUTES_LISTED]
    if writes:
        names = [f"{r.method} {r.path}" for r in writes]
        listing = _numbered([f"{name}  (function {_quote(writes[i].handler) or 'unknown'})" for i, name in enumerate(names)])
        picked = _ask(backend, Q_CALL.format(text=text, button=_quote(button.text), page=page.path, choices=listing),
                      len(names), draft, "request")
        if picked:
            draft.page_must_call = names[picked - 1]
    if not draft.page_must_call:
        draft.notes.append("No request is checked. Add `page_must_call` with the request the page should send.")

    reads = [r for r in routes if r.method == "GET" and "{" not in app_audit.normalize_path(r.path)][:MAX_ROUTES_LISTED]
    if marker and reads:
        names = [r.path for r in reads]
        listing = _numbered([f"GET {name}  (function {_quote(reads[i].handler) or 'unknown'})" for i, name in enumerate(names)])
        picked = _ask(backend, Q_READ.format(text=text, choices=listing), len(names), draft, "result")
        if picked:
            draft.backend_get, draft.backend_contains = names[picked - 1], marker
    if not draft.backend_get:
        draft.notes.append("The backend is not checked, so this proves the page and not the data. Add `backend_must_show`.")
    return draft


def propose(requirements: list, pages: List[PageSurvey], model: Optional[app_audit.AppModel], backend,
            progress=None) -> List[Draft]:
    drafts = []
    for index, req in enumerate(requirements, 1):
        if progress:
            progress(index, len(requirements), req.id)
        drafts.append(draft_one(req, pages, model, backend))
    return drafts


# ── The drafts file ───────────────────────────────────────────────────────────


def dump(drafts: List[Draft], proposed_by: str, base_url: str = "", extra: Optional[dict] = None) -> str:
    """The drafts as a journeys file. Every entry is `confirmed: false`.

    `extra` is written at the top of the file, before the journeys (ticket_intake.py names the ticket there).
    """
    import yaml

    header = (
        "# Journeys drafted by a model from the requirements" + (f", looking at {base_url}" if base_url else "") + ".\n"
        "# Nothing here is run until a person has read it. For each journey: check the steps do\n"
        "# what the requirement says, read its `notes`, fix what is wrong, then change\n"
        "# `confirmed: false` to `confirmed: true`. A journey does what its steps say, saving and\n"
        "# deleting included, so run confirmed journeys against a test environment only:\n"
        "#   python cli.py journey <this file> --url <test environment>\n"
        "# The values typed into fields were chosen by fixed rules, not by the model.\n"
    )
    entries = []
    for draft in drafts:
        if not draft.drafted:
            continue
        entry: dict = {"id": draft.id, "name": draft.name, "confirmed": False,
                       "steps": [{kind: value} for kind, value in draft.steps]}
        if draft.page_must_call:
            entry["page_must_call"] = draft.page_must_call
        if draft.backend_get:
            entry["backend_must_show"] = {"get": draft.backend_get, "contains": draft.backend_contains}
        if draft.notes:
            entry["notes"] = draft.notes
        if draft.discarded:
            entry["discarded"] = draft.discarded
        entries.append(entry)
    data: dict = {"proposed_by": proposed_by, **(extra or {}), "journeys": entries}
    left = [{"id": d.id, "requirement": d.name, "why": d.why_not, **({"discarded": d.discarded} if d.discarded else {})}
            for d in drafts if not d.drafted]
    if left:
        data["not_drafted"] = left
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
