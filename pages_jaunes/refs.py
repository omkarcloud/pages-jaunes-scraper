"""Reference resolvers, link builders and the choice tables for /pages-jaunes/*.

ONE param per input: `business` accepts a business id OR any pagesjaunes.fr
link of that business; `query` accepts what a visitor types in the "what or
who" box (an activity, a name, a phone number) OR a pagesjaunes.fr results
link. Resolvers raise ValueError with a user-facing message (RefField turns
it into a 400).

Identifier shapes (www.pagesjaunes.fr, 2026-11-28 and 2026-12-02):
  * business  8 digits, leading zeros included ("04387672", "58129129"):
              the "code établissement". Its page is /pros/<id>;
              /pros/detail?code_etablissement=<id> serves the same page, the
              map names it /carte/<id> and a map pin "<id>p".
  * review    24 hex characters (an "Avis-<id>" list item).
  * phone     a search for 10 digits without a space ("0143553428") is the
              site's reverse lookup and needs no place; "+33 1 43 55 34 28"
              or "01 43 55 34 28" typed as they are find nothing, so
              phone_query() rewrites them.
  * results link  /annuaire/chercherlespros?quoiqui=<what>&ou=<where> (a
              search), or a category page: /annuaire/<place>/<activity>,
              /annuaire/departement/<place>/<activity>,
              /annuaire/region/<place>/<activity>.
"""
import re
import unicodedata
from urllib.parse import parse_qs, quote, unquote, urlparse

SITE = "https://www.pagesjaunes.fr"
HOSTS = ("pagesjaunes.fr",)
SEARCH_PATH = "/annuaire/chercherlespros"

BUSINESS_ID_RE = re.compile(r"^[0-9]{8}$")
_LOOSE_ID_RE = re.compile(r"^[0-9]{5,8}$")
REVIEW_ID_RE = re.compile(r"^[0-9a-f]{24}$")
_LINK_ID_RES = (
    re.compile(r"^/pros/([0-9]{5,8})/?$"),
    re.compile(r"^/carte/([0-9]{5,8})/?$"),
    re.compile(r"^/contribution/(?:votre-avis|photos)/([0-9]{5,8})/?$"),
)
# /annuaire/departement/<place> and /annuaire/region/<place> alone are index pages, not results: no activity
_CATEGORY_PATH_RE = re.compile(r"^/annuaire/(?:(?:departement|region)/)?(?!(?:departement|region)/)[a-z0-9-]+/[a-z0-9-]+/?$")
_PHONE_CHARS_RE = re.compile(r"^[0-9+().  -]+$")

# sort: the public value -> the site's own `tri` token (the sort control of a
# results page; relevance is the site's default)
SORTS = {
    "relevance": "PERTINENCE-ASC",
    "distance": "DISTANCE-ASC",
    "rating": "NOTE_GLOBALE-DESC",
    "reviews": "NOMBRE_GLOBAL_AVIS-DESC",
}
DEFAULT_SORT = "relevance"

# reviews sort: the public value -> the site's `avis[tri]` token ("Trier par"
# on a business page). The site reads no direction: date is newest first,
# rating is highest first.
REVIEW_SORTS = {
    "newest": "date_publication",
    "rating": "note_globale",
}
DEFAULT_REVIEW_SORT = "newest"

_BUSINESS_HELP = ("Must be a PagesJaunes business id (8 digits: 58129129) or a pagesjaunes.fr business link "
                  "(https://www.pagesjaunes.fr/pros/58129129).")


def _is_site_host(host):
    host = (host or "").lower().split(":")[0]
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def _site_url(value):
    """A parsed pagesjaunes.fr link, or None when `value` is not a link at
    all. A link to another site raises ValueError."""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    elif re.match(r"^(?:www\.|m\.)?pagesjaunes\.fr/", text, re.I):
        text = "https://" + text
    if not re.match(r"^https?://", text, re.I):
        return None
    url = urlparse(text)
    if not _is_site_host(url.netloc):
        raise ValueError("Must be a pagesjaunes.fr link.")
    return url


def business_id(value):
    """'4387672' / '04387672' -> '04387672' (the site pads its ids to 8 digits); else None."""
    value = (value or "").strip()
    return value.zfill(8) if _LOOSE_ID_RE.match(value) else None


def resolve_business(value):
    """A business id, or any pagesjaunes.fr link of the business -> the 8-digit id."""
    value = (value or "").strip()
    found = business_id(value)
    if found:
        return found
    url = _site_url(value)
    if url is None:
        raise ValueError(_BUSINESS_HELP)
    for pattern in _LINK_ID_RES:
        match = pattern.match(url.path)
        if match:
            return match.group(1).zfill(8)
    code = parse_qs(url.query).get("code_etablissement") or parse_qs(url.query).get("codeEtablissement")
    if code and business_id(code[0]):
        return business_id(code[0])
    raise ValueError(_BUSINESS_HELP)


def phone_query(value):
    """A French phone number however it is written ('+33 1 43 55 34 28',
    '01.43.55.34.28', '0033143553428') -> '0143553428', the one form the
    site's reverse lookup reads. None for anything else."""
    value = (value or "").strip()
    if not value or not _PHONE_CHARS_RE.match(value):
        return None
    digits = re.sub(r"[^0-9+]", "", value)
    if digits.startswith("+33"):
        digits = "0" + digits[3:].lstrip("0")
    elif digits.startswith("0033"):
        digits = "0" + digits[4:].lstrip("0")
    return digits if re.match(r"^0[1-9][0-9]{8}$", digits) else None


def resolve_query(value):
    """The `query` param -> what the search is built from:

        {"what": "plombier"}                       an activity or a name
        {"what": "0143553428", "is_phone": True}   a phone number (no place needed)
        {"what": "restaurant", "where": "Lyon"}    a search link
        {"path": "/annuaire/lyon-69/restaurants"}  a category link
    """
    value = (value or "").strip()
    if not value:
        raise ValueError("Must not be empty.")
    url = _site_url(value)
    if url is None:
        phone = phone_query(value)
        if phone:
            return {"what": phone, "is_phone": True}
        if len(value) > 200:
            raise ValueError("Longer than 200 characters.")
        return {"what": value}
    path = unquote(url.path).rstrip("/") or "/"
    if path == SEARCH_PATH:
        params = parse_qs(url.query)
        what = " ".join((params.get("quoiqui") or [""])[0].split())
        if not what:
            raise ValueError("That search link has no `quoiqui` (what is searched).")
        where = " ".join((params.get("ou") or [""])[0].split())
        phone = phone_query(what) if not where else None
        if phone:
            return {"what": phone, "is_phone": True}
        return {"what": what, "where": where} if where else {"what": what}
    if _CATEGORY_PATH_RE.match(path) and not path.startswith("/annuaire/ajax/"):
        return {"path": path}
    raise ValueError("Must be what you search for (plombier, a business name, a phone number) or a pagesjaunes.fr "
                     "results link (https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui=plombier&ou=Paris, "
                     "https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants).")


def folded(value):
    """A label for comparing: accents, case and punctuation dropped
    ('Manger maintenant !' -> 'manger maintenant')."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def business_link(business):
    return f"{SITE}/pros/{business}"


def search_link(what, where=None):
    """The results page a visitor would open for this search."""
    link = f"{SITE}{SEARCH_PATH}?quoiqui={quote(what, safe='')}"
    return link + (f"&ou={quote(where, safe='')}" if where else "")


def absolute(link):
    """A site path ('/pros/1', '//host/x') -> a full link; a full link as it is; None for nothing."""
    link = (link or "").strip()
    if not link or link.startswith(("javascript:", "#", "tel:", "mailto:")):
        return None
    if link.startswith("//"):
        return "https:" + link
    if link.startswith("/"):
        return SITE + link
    return link if re.match(r"^https?://", link, re.I) else None
