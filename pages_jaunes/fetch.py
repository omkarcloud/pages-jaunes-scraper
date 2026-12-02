"""PagesJaunes transport: plain curl_cffi on www.pagesjaunes.fr, the French
business directory. No browser, no login, no cookie minted anywhere.

The site sits behind Cloudflare's bot management, and what it reads is the
TLS profile: from the server's own address the Safari 17 profile is let in
on every surface, while the Chrome, Edge and newer Safari profiles get the
403 "Sécurité" challenge page (pod probes 2026-11-28 and 2026-12-02). So
every session is `safari17_0` and sends that browser's own headers, plus
the few a page's own requests carry (HEADERS below): `priority` among them,
without which the site answers the same 403. No cookie is needed: a new
session passes cold.

Surfaces (each answered 200 from the pod as safari17_0):

  GET  /annuaire/chercherlespros?quoiqui=<what>&ou=<where>[&tri=][&pq=]
       one results page, server-rendered, 20 rows. Also the category pages
       (/annuaire/<place>/<activity>), which are the same list. The links
       inside (next page, the map, the filter chips, websites) are base64
       in `data-pjlb` attributes (parsers.py reads them).
  POST /carte/ajax/search_elements?<the query of the page's own map link>
       the same 20 rows as map pins (coordinates) and with their phone
       numbers, which the list page only shows after a click. XML around
       HTML and JSON. It answers the same rows only with the page's own
       query (its `contexte` token); a plain query matched 9 to 17 of 20.
  GET  /pros/<id>                              a business page (HTML + ld+json)
  GET  /pros/ajax/contributions/<id>?offset=&limit=20&avis[tri]=[&avis[note]=][&avis[qualite_asa]=]
       20 reviews (XML around HTML), the call of the page's own review filters
  GET  /autocomplete/search/what|where|activity?query=&profile=BROWSING   JSON

How the site says no:
  * HTTP 403 "Sécurité" (cf-mitigated: challenge)     the exit is refused: Blocked
  * HTTP 404 "Oups…" on a results page                no result, an unknown
    place, or a page past the end: an empty list, not an error
  * HTTP 200 "Oups…" with no row                      the same, for a search without a place
  * HTTP 200 "Problème technique" (9 KB)              a value it does not read
    (a wrong sort, a broken token): BadRequest
  * HTTP 404 on a business page or its reviews         unknown id: NotFound

Paging. `page=N` alone is not a stable page: the default order shuffles the
paid listings on every plain call (three plain pages held 54 different
businesses of 60). Each results page hands out the link of the next one,
with a `contexte` token; that chain is the list (123 pages walked without a
repeat). The token of page N opens pages up to N+1 under the default order,
and any page under the other orders. Tokens still worked after 4 days. The
chain itself lives in api.py; here a page is fetched by the query it is
given.

Egress: one session per request thread on config.PAGES_JAUNES_EXIT (the
server's own IP). PAGES_JAUNES_DIRECT_REFUSALS challenges in a row there
move every new session to the exits of config.PAGES_JAUNES_FALLBACK_EXITS
(French residential) for PAGES_JAUNES_BLOCK_COOLDOWN seconds, process-wide;
before that, the last retry of a call borrows the fallback exit, so one
refused call still answers. A retryable failure drops the thread's session:
the retry rides a fresh exit.

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  PagesJaunesUpstreamError  transport failure / 5xx / unexpected body   retryable
  PagesJaunesBlocked        403 / 429 / the challenge page              retryable
  PagesJaunesBadRequest     the site rejected a value                   never retried
  PagesJaunesNotFound       unknown business                            never retried
"""
import html as html_lib
import json
import re
import threading
import time
from urllib.parse import quote

import config
import egress
from pages_jaunes.refs import SEARCH_PATH, SITE
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from scraper_utils import ladder, retry, sessions
from scraper_utils.pages import is_challenged

IMPERSONATE = "safari17_0"      # the profile the site lets in (module docstring); chrome is refused from the pod
PAGE_TIMEOUT = 30               # a results page is 250-500 KB, a business page up to 450 KB
DATA_TIMEOUT = 20
REVIEWS_PER_PAGE = 20           # the largest page the review call serves (limit=50, 100 and 500 answered 20)
ROWS_PER_PAGE = 20              # a results page, fixed by the site
MAX_SUGGESTED_PLACES = 10       # limit=20, 50 and 200 answered 10

# What each call adds to the profile's own headers (user-agent, accept,
# accept-language, accept-encoding and the sec-fetch-* of a navigation are
# the session's). The values are the ones the site's pages sent
# (samples/pages/*.request.json and probes/ajax_headers_*.json of the
# research, 2026-11-28). `priority` is not decoration: the site refuses a
# request without it. Safari's bare navigation headers got the 403 page on
# 21 of 21 fresh French exits and on the pod's own IP; with `priority`
# every page passed, 4 of 4 exits and the pod (probes/nav_headers.py and
# the pod probes of 2026-12-02 in notes/config/pages_jaunes.md). A referer
# without it did not pass from the pod.
_XHR = {
    "x-requested-with": "XMLHttpRequest",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "priority": "u=1, i",
}
HEADERS = {
    "page": {"priority": "u=0, i", "upgrade-insecure-requests": "1"},
    "xml": {**_XHR, "accept": "application/xml, text/xml, */*; q=0.01"},
    "map": {**_XHR, "accept": "application/xml, text/xml, */*; q=0.01", "origin": SITE},
    "json": {**_XHR, "accept": "application/json, text/javascript, */*; q=0.01"},
}

HEADING_ERROR = "Problème technique"     # the h1 of the page the site answers a value it does not read (HTTP 200)
HEADING_EMPTY = "Oups… nous n"           # how the h1 of its "no answer to this search" page starts (HTTP 200 or 404)
TITLE_UNKNOWN_PLACE = "PagesJaunes"      # the whole <title> of that page when the place was not understood (or is missing);
#                                          a search without a result is titled "Aucun résultat pour la recherche : …"
_H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S | re.I)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


class PagesJaunesUpstreamError(UpstreamError):
    """Transport failure, 5xx or an unexpected payload — retryable."""


class PagesJaunesBlocked(PagesJaunesUpstreamError, Blocked):
    """403 / 429 or the Cloudflare challenge page — retryable on a fresh exit."""


class PagesJaunesBadRequest(BadRequest):
    """The site answered its "Problème technique" page: a value it does not read — never retried."""


class PagesJaunesNotFound(NotFound):
    """No such business — never retried."""


# ---- sessions and the exit ladder ------------------------------------------------------

# One curl session per request thread (a curl handle must not be shared
# across threads). It carries nothing expensive: no cookie is needed.
_local = threading.local()
# Process-wide: the exit step new sessions ride while a hold runs (0 = PAGES_JAUNES_EXIT).
_ladder_lock = threading.Lock()
_held_step = 0
_hold_until = 0.0
_refusals = 0                   # challenges in a row on the step the sessions ride


def _exits():
    """The exit ladder: the configured exit, then the fallback exits in order."""
    return [config.PAGES_JAUNES_EXIT, *(e for e in config.PAGES_JAUNES_FALLBACK_EXITS if e)]


def _has_exit_behind(step):
    return step + 1 < len(_exits())


def _step():
    """The step a session built NOW rides: the held step while a hold runs,
    else 0; one further for the last retry of a call."""
    return min(ladder.current_step(_held_step, _hold_until, _local, _has_exit_behind), len(_exits()) - 1)


def _build_session(step):
    sess = egress.exit_session(_exits()[step], impersonate=IMPERSONATE)
    sess._pages_jaunes_step = step
    return sess


def _session():
    sess = getattr(_local, "session", None)
    step = _step()
    if sess is not None and getattr(sess, "_pages_jaunes_step", 0) != step:
        sessions.drop(_local)           # a session follows the ladder, in both directions
        sess = None
    if sess is None:
        sess = sessions.thread_session(_local, lambda: _build_session(step))
    return sess


def _drop_session(error=None):
    """Close the thread's session so the retry rides a fresh exit. A
    challenge is also counted: PAGES_JAUNES_DIRECT_REFUSALS in a row move
    every new session one exit down the ladder for the cooldown."""
    global _held_step, _hold_until, _refusals
    sess = getattr(_local, "session", None)
    own = getattr(sess, "_pages_jaunes_step", None)
    sessions.drop(_local)
    if not isinstance(error, PagesJaunesBlocked) or own is None:
        return
    exits = _exits()
    with _ladder_lock:
        held = _held_step if time.time() < _hold_until else 0
        if own != held or held + 1 >= len(exits):
            return                      # a borrowed step, or the last exit: nothing behind it to move to
        _refusals += 1
        if _refusals < config.PAGES_JAUNES_DIRECT_REFUSALS:
            return
        _refusals = 0
        _held_step = held + 1
        _hold_until = time.time() + config.PAGES_JAUNES_BLOCK_COOLDOWN
    print(f"pages-jaunes: exit {exits[held]!r} refused, sessions on {exits[held + 1]!r} "
          f"for {config.PAGES_JAUNES_BLOCK_COOLDOWN} s")


def _passed(step):
    """A call was let in on `step`: the run of challenges on the step the sessions ride is over."""
    global _refusals
    if _refusals:
        with _ladder_lock:
            if step == (_held_step if time.time() < _hold_until else 0):
                _refusals = 0


def _retrying(fn):
    """fn() under the shared retry policy: only PagesJaunesUpstreamError
    (Blocked included) is retried; NotFound and BadRequest surface at once.
    The last retry of a call rides the exit behind the one in use."""
    return retry.run_flagged(fn, config, PagesJaunesUpstreamError, _drop_session, _local)


def reset_ladder():
    """Tests: back to the configured exit, no hold."""
    global _held_step, _hold_until, _refusals
    with _ladder_lock:
        _held_step, _hold_until, _refusals = 0, 0.0, 0


# ---- one request ---------------------------------------------------------------------

def classify(status, headers, text, label):
    """What an answer is: "ok", "empty" (the site's "no answer to this
    search" page) or "missing" (a plain 404). Raises Blocked for a
    challenge or 403 / 429, BadRequest for the "Problème technique" page,
    an upstream error for anything else."""
    if is_challenged(status, headers, text) or status in (401, 403, 429):
        raise PagesJaunesBlocked(f"HTTP {status} (challenge) for {label}")
    if status == 404:
        return "missing"
    if status != 200:
        raise PagesJaunesUpstreamError(f"HTTP {status} for {label}")
    heading = first_heading(text)
    if heading == HEADING_ERROR:
        raise PagesJaunesBadRequest(f"the site rejected {label}")
    if heading.startswith(HEADING_EMPTY):
        return "empty"
    return "ok"


def page_title(text):
    """A page's <title>, whitespace collapsed ('' when it has none). The
    site writes the tag with attributes and line breaks inside."""
    match = _TITLE_RE.search(text or "")
    return " ".join(html_lib.unescape(match.group(1)).split()) if match else ""


def first_heading(text):
    """The text of a page's first <h1> ('' when it has none)."""
    match = _H1_RE.search(text or "")
    return " ".join(_TAG_RE.sub(" ", match.group(1)).split()) if match else ""


def _call(method, url, label, kind, referer=None, timeout=DATA_TIMEOUT):
    """One call under the retry policy -> (state, body text); state as classify() names it."""
    headers = dict(HEADERS[kind])
    if referer:
        headers["referer"] = referer

    def once():
        sess = _session()
        step = sess._pages_jaunes_step
        try:
            if method == "POST":
                resp = sess.post(url, data=b"", headers=headers, timeout=timeout)
            else:
                resp = sess.get(url, headers=headers, timeout=timeout)
        except Exception as e:
            raise PagesJaunesUpstreamError(f"request failed for {label}: {type(e).__name__}: {e}")
        text = resp.text or ""
        try:
            state = classify(resp.status_code, resp.headers, text, label)
        except PagesJaunesBadRequest:
            _passed(step)               # the site's own answer: the exit was let in
            raise
        _passed(step)
        return state, text
    return _retrying(once)


# ---- results pages -------------------------------------------------------------------

def search_query(what, where=None, tri=None, pq=None):
    """The query string of a first results page, as the site's own form and
    filter chips write it. `pq` is a chip's token, already percent-encoded
    the way the page wrote it."""
    parts = [f"pq={pq}"] if pq else []
    parts.append("quoiqui=" + quote(what, safe=""))
    if where:
        parts.append("ou=" + quote(where, safe=""))
    if tri:
        parts.append("tri=" + quote(tri, safe=""))
    return "&".join(parts)


def fetch_results(query=None, path=None, label="search", first_page=False):
    """One results page -> its HTML, or None for the site's "no answer"
    page (no result, a page past the end). `query` is the raw query string
    of /annuaire/chercherlespros (search_query(), or the one a page's own
    next link carries); `path` is a category page instead (with its own
    query string when it has one). On the first page of a search
    (`first_page`) the "no answer" page without a title of its own means
    the site did not understand the place: NotFound."""
    url = SITE + (path if path else f"{SEARCH_PATH}?{query}")
    state, text = _call("GET", url, label, "page", timeout=PAGE_TIMEOUT)
    if state != "ok":
        if first_page and page_title(text) == TITLE_UNKNOWN_PLACE:
            raise PagesJaunesNotFound(f"{label}: unknown place")
        return None
    if 'id="bi-' not in text:
        # a 200 without a row and without the "Oups" heading is no results page
        raise PagesJaunesUpstreamError(f"{label}: a page without results ({page_title(text)[:80]!r})")
    return text


def fetch_map(map_query, label="map"):
    """The map call for one results page -> its XML text, or None when the
    site has no answer. `map_query` is the raw query string of the page's
    own map link (/carte/recherche?...): with it the call returns the same
    rows as the page."""
    state, text = _call("POST", f"{SITE}/carte/ajax/search_elements?{map_query}", label, "map",
                        referer=f"{SITE}/carte/recherche?{map_query}")
    if state != "ok":
        return None
    if "<changes>" not in text:
        raise PagesJaunesUpstreamError(f"{label}: unexpected answer {text[:80]!r}")
    return text


# ---- businesses ------------------------------------------------------------------------

def fetch_business(business):
    """A business page's HTML. Unknown id -> NotFound."""
    label = f"business {business}"
    state, text = _call("GET", f"{SITE}/pros/{business}", label, "page", timeout=PAGE_TIMEOUT)
    if state != "ok":
        raise PagesJaunesNotFound(f"{label} not found")
    if 'id="teaser-header"' not in text:
        raise PagesJaunesUpstreamError(f"{label}: not a business page ({page_title(text)[:80]!r})")
    return text


def reviews_query(offset=0, tri=None, note=None, topic=None):
    """The query string of the review call, as the page's own filter form sends it."""
    parts = [f"offset={int(offset)}", f"limit={REVIEWS_PER_PAGE}"]
    if note:
        parts.append(f"avis%5Bnote%5D={int(note)}")
    if topic:
        parts.append("avis%5Bqualite_asa%5D=" + quote(topic, safe=""))
    if tri:
        parts.append("avis%5Btri%5D=" + quote(tri, safe=""))
    return "&".join(parts)


def fetch_reviews(business, offset=0, tri=None, note=None, topic=None):
    """One page of a business's reviews -> the XML text. Unknown id -> NotFound."""
    label = f"reviews of {business}"
    url = f"{SITE}/pros/ajax/contributions/{business}?{reviews_query(offset, tri, note, topic)}"
    state, text = _call("GET", url, label, "xml", referer=f"{SITE}/pros/{business}")
    if state != "ok":
        raise PagesJaunesNotFound(f"business {business} not found")
    if "<changes>" not in text:
        raise PagesJaunesUpstreamError(f"{label}: unexpected answer {text[:80]!r}")
    return text


# ---- suggestions -----------------------------------------------------------------------

def fetch_suggestions(kind, query, limit=None):
    """The search box's suggestions -> the decoded JSON ({"nbHits", "hits"}).
    `kind` is what | where | activity."""
    label = f"{kind} suggestions"
    url = f"{SITE}/autocomplete/search/{kind}?query={quote(query, safe='')}&profile=BROWSING"
    if limit:
        url += f"&limit={int(limit)}"
    state, text = _call("GET", url, label, "json", referer=SITE + "/")
    if state != "ok":
        return {"nbHits": 0, "hits": []}
    try:
        payload = json.loads(text)
    except ValueError:
        raise PagesJaunesBlocked(f"non-JSON answer for {label}: {text[:120]!r}")
    if not isinstance(payload, dict):
        raise PagesJaunesUpstreamError(f"unexpected payload for {label}: {text[:120]!r}")
    return payload
