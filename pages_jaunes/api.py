"""The /pages-jaunes/* endpoint functions (route_glue's route_table calls
them with the schema's loaded kwargs).

Search. One results page of the site is two upstream calls: the page (the
rows) and the map call sent the page's own map link (the same rows' phone
numbers and coordinates). Each page is cached with the link of the page
after it.

  * The default order (relevance) pages by a chain: the link of page N+1
    is on page N, and a plain `page=N` is another shuffle of the paid
    listings each time. So page N starts from the cached link of page N-1
    (kept in this process too), a client walking a list pays one page per
    call, and a cold page walks the pages before it, up to
    config.PAGES_JAUNES_MAX_COLD_JUMP of them; a jump further ahead answers
    400 asking for the pages in order.
  * Under the other orders the link of page 2 opens any page with its
    `page` changed, so a cold page N costs page 1 and page N.

A filter is one of the chips a results page offers ("Manger maintenant"):
`filter` takes a chip's name, looked up on page 1 of the same search, or
the token an earlier answer gave for it.

Businesses. businesses/details and businesses/reviews slice ONE cached
parse of the business page (pages-jaunes.business): the page carries the
first 20 reviews, how many reviews there are per rating and per topic, and
the token of each topic. So page 1 of a business's reviews in the default
order costs no call of its own, and every other page is one review call.
"""
import re
import threading
import time
from collections import OrderedDict
from urllib.parse import quote, unquote

import config
from cache import cached_call
from pages_jaunes import cache_config as ttl
from pages_jaunes import parsers
from pages_jaunes import refs
from pages_jaunes.fetch import (REVIEWS_PER_PAGE, ROWS_PER_PAGE, PagesJaunesBadRequest, PagesJaunesNotFound,
                                fetch_business, fetch_map, fetch_results, fetch_reviews, fetch_suggestions,
                                search_query)

LINK_MEMO_CAP = 20000       # next-page links kept in this process (about 400 bytes each)
_TOKEN_RE = re.compile(r"^[A-Za-z0-9+/]{40,800}={0,2}$")


# ---- the paging chain ----------------------------------------------------------------

# (search key, page) -> (the query that opens the page, or False = no such page; when it was kept)
_links = OrderedDict()
_links_lock = threading.Lock()


def _search_key(spec):
    return tuple(sorted((key, str(value)) for key, value in spec.items() if value is not None))


def _known_link(key, page):
    """(True, query or False) when this process knows what opens `page`, else (False, None)."""
    with _links_lock:
        if (key, page) in _links:
            query, kept_at = _links[(key, page)]
            if time.monotonic() - kept_at < ttl.LINK_CACHE.total_seconds():
                _links.move_to_end((key, page))
                return True, query
            del _links[(key, page)]
    return False, None


def _remember_link(key, page, query):
    with _links_lock:
        _links[(key, page)] = (query or False, time.monotonic())
        _links.move_to_end((key, page))
        while len(_links) > LINK_MEMO_CAP:
            _links.popitem(last=False)


def reset_links():
    """Tests: forget every next-page link."""
    with _links_lock:
        _links.clear()


def _first_page_request(spec):
    """How page 1 of a search is asked: (query, path)."""
    if spec.get("path"):
        return None, spec["path"] + (f"?tri={spec['tri']}" if spec.get("tri") else "")
    return search_query(spec["what"], spec.get("where"), tri=spec.get("tri"), pq=spec.get("pq")), None


def _read_page(query=None, path=None, first_page=False):
    """One results page with its phones and coordinates -> the cached page
    record; None when the site has no such page."""
    page = fetch_results(query, path=path, first_page=first_page)
    if page is None:
        return None
    parsed = parsers.parse_results(page)
    if parsed["rows"] and parsed["map_query"]:
        on_map = fetch_map(parsed["map_query"])
        if on_map:
            parsers.merge_map(parsed["rows"], parsers.parse_map(on_map))
    return {
        "heading": parsed["heading"],
        "total_count": parsed["total_count"],
        "total_pages": parsed["total_pages"],
        "rows": parsed["rows"],
        "filters": [{**chip, "token": unquote(chip["token"])} for chip in parsed["filters"]],
        "applied_filters": parsed["applied_filters"],
        "next": parsed["next_query"],
    }


_NO_PAGE = {"heading": None, "total_count": 0, "total_pages": 0, "rows": [], "filters": [], "applied_filters": [],
            "next": None}


def _results_page(spec, page, budget=None, asked=None):
    """Page `page` of a search -> its cached record (rows, totals, filter
    chips, `next`: the query of the page after it). A page the site does
    not have is the empty record."""
    key = _search_key(spec)
    budget = config.PAGES_JAUNES_MAX_COLD_JUMP if budget is None else budget
    asked = asked or page

    def build(**_):
        if page == 1:
            query, path = _first_page_request(spec)
            try:
                return _read_page(query, path, first_page=True) or dict(_NO_PAGE)
            except PagesJaunesNotFound:
                if spec.get("path"):
                    raise PagesJaunesNotFound(f"pagesjaunes.fr has no category page {spec['path']}")
                if not spec.get("where"):
                    # a phone number is looked up without a place: the site's page for "no place" then
                    # means nobody is listed under the number, which is an empty list
                    return dict(_NO_PAGE)
                raise PagesJaunesNotFound(f"the site knows no place {spec['where']!r} (locations/suggestions lists "
                                          "the places it knows)")
        query = _link_of(page)
        return (_read_page(query) if query else None) or dict(_NO_PAGE)

    def _link_of(wanted):
        known, query = _known_link(key, wanted)
        if known:
            return query
        if spec.get("tri"):
            # any page opens with the link page 1 gives for page 2, its `page` changed
            first = _results_page(spec, 1)
            link = first["next"]
            return re.sub(r"([?&])page=2\b", rf"\g<1>page={wanted}", link) if link else False
        if budget <= 0:
            raise PagesJaunesBadRequest(
                f"page {asked} is too far ahead: the default order (sort=relevance) is read page after page, at most "
                f"{config.PAGES_JAUNES_MAX_COLD_JUMP} pages past the last one asked. Ask the pages in order, or use "
                "sort=distance, rating or reviews, which open any page directly.")
        before = _results_page(spec, wanted - 1, budget - 1, asked)
        return before["next"] or False

    result = cached_call("pages-jaunes.results_page", {**spec, "page": page}, build, ttl.SEARCH_CACHE)
    if result.get("rows"):
        _remember_link(key, page + 1, result.get("next"))
    return result


# ---- businesses/search ---------------------------------------------------------------

def _pq_token(value):
    """A chip token however it reached us (as the answer gave it, percent-encoded
    once or twice, its + turned into spaces) -> the form the site's links write; None when it is no token."""
    token = value.strip()
    for _ in range(3):
        if "%" not in token:
            break
        token = unquote(token)
    token = token.replace(" ", "+")
    return quote(token, safe="/") if _TOKEN_RE.match(token) else None


def _resolve_filter(spec, value):
    """The `filter` param -> the chip's token in the site's own form. A
    name is looked up among the chips page 1 of the unfiltered search
    offers; an unknown one is a 400 that lists them."""
    token = _pq_token(value)
    if token:
        return token
    chips = _results_page(spec, 1)["filters"]
    wanted = refs.folded(value)
    for chip in chips:
        if refs.folded(chip["name"]) == wanted:
            return quote(chip["token"], safe="/")
    names = ", ".join(f'"{chip["name"]}"' for chip in chips)
    raise PagesJaunesBadRequest(
        f"filter: no chip named {value!r} on this search. " + (f"It offers: {names}. " if names else "It offers no filter. ")
        + "A chip that opens further choices lists them in `filters` of its own answer, each with a token to pass here.")


def _search(query, location, page, sort, filter):
    spec = {"what": query.get("what"), "where": query.get("where") or location, "path": query.get("path"),
            "tri": refs.SORTS[sort] if sort != refs.DEFAULT_SORT else None, "pq": None}
    if filter:
        if spec["path"]:
            raise PagesJaunesBadRequest("filter: a filter goes with a search by `query` and `location`, not with a category link.")
        spec = {**spec, "pq": _resolve_filter(spec, filter)}
    record = _results_page(spec, page)
    totals = record if record["rows"] or page == 1 else _results_page(spec, 1)
    if spec["pq"] and totals["rows"] and not totals["applied_filters"]:
        # the site answers a token it does not know with the unfiltered list
        raise PagesJaunesBadRequest("filter: the site does not know this token. Take one from `filters` of an answer to "
                                    "the same search, or give a chip's name.")
    return {
        "query": query.get("what") or (refs.SITE + query["path"]),
        "location": spec["where"],
        "sort": sort,
        "heading": record["heading"] or totals["heading"],
        "applied_filters": record["applied_filters"] or totals["applied_filters"],
        "filters": record["filters"] or totals["filters"],
        "businesses": record["rows"],
        "pagination": {
            "page": page,
            "items_per_page": ROWS_PER_PAGE,
            "total_pages": min(totals["total_pages"] or 0, config.PAGES_JAUNES_MAX_PAGE),
            "total_count": totals["total_count"],
        },
    }


def businesses_search(**data):
    return cached_call("pages-jaunes.search", data, _search, ttl.SEARCH_CACHE)


# ---- the shared business record ------------------------------------------------------

def _business_record(business):
    return parsers.parse_business(fetch_business(business), business)


def _record(business):
    return cached_call("pages-jaunes.business", {"business": business}, _business_record, ttl.BUSINESS_CACHE)


def business_details(business):
    """Everything a business page shows, its first 20 reviews included
    (businesses/reviews has the rest, sorted and filtered)."""
    record = _record(business)
    return {key: value for key, value in record.items() if key != "review_filters"}


# ---- businesses/reviews --------------------------------------------------------------

def _topic_token(record, topic):
    wanted = refs.folded(topic)
    topics = record["review_filters"]["topics"]
    for known in topics:
        if wanted in (refs.folded(known["name"]), refs.folded(known["token"])):
            return known
    names = ", ".join(f'"{known["name"]}"' for known in topics)
    raise PagesJaunesBadRequest(f"topic: this business has no review topic {topic!r}. "
                                + (f"It has: {names}." if names else "Its reviews have no topic."))


def _matching_count(record, rating, topic):
    """How many reviews match the filters, as the business page counts them; None when it does not say."""
    filters = record["review_filters"]
    if rating and topic:
        return None
    if rating:
        return next((row["count"] for row in filters["ratings"] if row["stars"] == rating), 0)
    if topic:
        return topic["count"]
    if filters["total"] is None and len(record["reviews"]) < REVIEWS_PER_PAGE:
        return len(record["reviews"])       # a page without the filter form lists all its reviews (most often none)
    return filters["total"]


def _with_source_links(rows, record):
    """The review call leaves out the link to the partner a review came
    from (the business page has it): fill it from the page's partner list."""
    links = {partner["source"]: partner["link"] for partner in record["partner_ratings"]}
    links.update({row["source"]: row["source_link"] for row in record["reviews"] if row["source_link"]})
    return [{**row, "source_link": row["source_link"] or links.get(row["source"])} for row in rows]


def _reviews(business, page, sort, rating, topic):
    record = _record(business)
    known_topic = _topic_token(record, topic) if topic else None
    total = _matching_count(record, rating, known_topic)
    offset = (page - 1) * REVIEWS_PER_PAGE
    if page == 1 and sort == refs.DEFAULT_REVIEW_SORT and not rating and not topic:
        rows, remaining = record["reviews"], None       # the business page carries this very page
    elif total is not None and offset >= total:
        rows, remaining = [], 0
    else:
        answer = parsers.parse_reviews(fetch_reviews(business, offset, refs.REVIEW_SORTS[sort], rating,
                                                     known_topic["token"] if known_topic else None))
        rows, remaining = _with_source_links(answer["reviews"], record), answer["remaining"]
    pagination = {"page": page, "items_per_page": REVIEWS_PER_PAGE}
    if total is None:
        # a rating and a topic together: the site counts neither, so the next page follows what it would load.
        # Its count of what is left is of the unfiltered list (it says 17 left under an empty answer), so a
        # page that is not full is the last one whatever that count says
        pagination.update({"has_next": bool(remaining) and len(rows) >= REVIEWS_PER_PAGE, "total_pages": None,
                           "total_count": None})
    else:
        pagination.update({"total_pages": -(-total // REVIEWS_PER_PAGE), "total_count": total})
    return {
        "business": {"id": record["id"], "name": record["name"], "link": record["link"], "rating": record["rating"],
                     "review_count": record["review_count"]},
        "sort": sort,
        "filters": {"rating": rating, "topic": known_topic["name"] if known_topic else None},
        "counts_by_rating": record["review_filters"]["ratings"],
        "topics": [{"name": known["name"], "count": known["count"]} for known in record["review_filters"]["topics"]],
        "reviews": rows,
        "pagination": pagination,
    }


def business_reviews(**data):
    return cached_call("pages-jaunes.reviews", data, _reviews, ttl.REVIEWS_CACHE)


# ---- suggestions ---------------------------------------------------------------------

def _business_suggestions(query):
    return {"query": query, **parsers.parse_business_suggestions(fetch_suggestions("what", query))}


def businesses_suggestions(**data):
    return cached_call("pages-jaunes.business_suggestions", data, _business_suggestions, ttl.SUGGESTIONS_CACHE)


def _location_suggestions(query, limit):
    locations = parsers.parse_location_suggestions(fetch_suggestions("where", query, limit))[:limit]
    return {"query": query, "count": len(locations), "locations": locations}


def locations_suggestions(**data):
    return cached_call("pages-jaunes.location_suggestions", data, _location_suggestions, ttl.SUGGESTIONS_CACHE)


def _category_suggestions(query):
    categories = parsers.parse_category_suggestions(fetch_suggestions("activity", query))
    return {"query": query, "count": len(categories), "categories": categories}


def categories_suggestions(**data):
    return cached_call("pages-jaunes.category_suggestions", data, _category_suggestions, ttl.SUGGESTIONS_CACHE)
