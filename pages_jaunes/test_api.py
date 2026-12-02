"""Offline tests for the /pages-jaunes/* endpoint functions: the paging
chain, the filter chips, and what the review endpoint takes from the cached
business page. The fetch functions and the cache are fakes fed from the
fixtures."""
import gzip
import json
from pathlib import Path

import pytest

import config
from pages_jaunes import api, parsers
from pages_jaunes.fetch import PagesJaunesBadRequest, PagesJaunesNotFound

FIXTURES = Path(__file__).parent / "fixtures"


def raw(name):
    path = FIXTURES / name
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return handle.read()
    return path.read_text(encoding="utf-8")


PAGE_1, PAGE_2 = raw("results_plombier_paris.html.gz"), raw("results_plombier_paris_page_2.html.gz")
MAP_1, MAP_2 = raw("results_plombier_paris_map.xml.gz"), raw("results_plombier_paris_page_2_map.xml.gz")
NEXT_OF_1 = parsers.parse_results(PAGE_1)["next_query"]
NEXT_OF_2 = parsers.parse_results(PAGE_2)["next_query"]
MAP_OF_1 = parsers.parse_results(PAGE_1)["map_query"]
MAP_OF_2 = parsers.parse_results(PAGE_2)["map_query"]


class Site:
    """A fake of the site's results pages: page 1 and 2 of "plombier, Paris", nothing after."""

    def __init__(self):
        self.pages, self.maps = [], []

    def fetch_results(self, query=None, path=None, label="search", first_page=False):
        self.pages.append(path or query)
        if query == NEXT_OF_1:
            return PAGE_2
        if query == NEXT_OF_2 or (query and "page=" in query):
            return None
        return PAGE_1

    def fetch_map(self, map_query, label="map"):
        self.maps.append(map_query)
        return {MAP_OF_1: MAP_1, MAP_OF_2: MAP_2}.get(map_query)


@pytest.fixture
def site(monkeypatch):
    store = {}

    def cached_call(namespace, data, fn, ttl, cache=True, refresh=False):
        key = namespace + json.dumps(data, sort_keys=True, default=str)
        if key not in store:
            store[key] = fn(**data)
        return json.loads(json.dumps(store[key]))

    fake = Site()
    monkeypatch.setattr(api, "cached_call", cached_call)
    monkeypatch.setattr(api, "fetch_results", fake.fetch_results)
    monkeypatch.setattr(api, "fetch_map", fake.fetch_map)
    api.reset_links()
    fake.store = store
    yield fake
    api.reset_links()


def search(page=1, sort="relevance", filter=None, query=None, location="Paris"):
    return api.businesses_search(query=query or {"what": "plombier"}, location=location, page=page, sort=sort, filter=filter)


# ---- businesses/search: the answer ---------------------------------------------------

def test_search_answer_shape(site):
    answer = search()
    assert list(answer) == ["query", "location", "sort", "heading", "applied_filters", "filters", "businesses", "pagination"]
    assert answer["query"] == "plombier" and answer["location"] == "Paris" and answer["heading"] == "Plombier à Paris"
    assert answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 24, "total_count": 480}
    first = answer["businesses"][0]
    assert first["phone"] == "06 26 29 94 51" and first["location"]["latitude"] == 48.85056
    assert list(first)[:4] == ["id", "name", "link", "categories"]
    assert list(first)[list(first).index("phone"):list(first).index("phone") + 3] == ["phone", "phones", "website"]
    assert answer["filters"][0]["name"] == "Une réparation" and "%" not in answer["filters"][0]["token"]
    assert site.pages == ["quoiqui=plombier&ou=Paris"] and site.maps == [MAP_OF_1]


def test_the_map_call_is_sent_the_pages_own_map_link(site):
    search(page=2)
    assert site.maps == [MAP_OF_1, MAP_OF_2]


# ---- businesses/search: the paging chain ---------------------------------------------

def test_relevance_pages_follow_the_sites_own_next_links(site):
    first, second = search(1), search(2)
    assert site.pages == ["quoiqui=plombier&ou=Paris", NEXT_OF_1]
    assert not {row["id"] for row in first["businesses"]} & {row["id"] for row in second["businesses"]}
    assert second["pagination"] == {"page": 2, "items_per_page": 20, "total_pages": 24, "total_count": 480}


def test_a_cold_page_walks_the_pages_before_it_once(site):
    search(2)
    assert site.pages == ["quoiqui=plombier&ou=Paris", NEXT_OF_1]
    search(2), search(1)
    assert len(site.pages) == 2                                  # both pages are cached now


def test_a_page_past_the_end_is_an_empty_page_with_the_lists_totals(site):
    answer = search(3)
    assert answer["businesses"] == [] and answer["heading"] == "Plombier à Paris"
    assert answer["pagination"] == {"page": 3, "items_per_page": 20, "total_pages": 24, "total_count": 480}
    assert site.pages[-1] == NEXT_OF_2
    assert search(4)["businesses"] == [] and site.pages[-1] == NEXT_OF_2      # no link to page 4: nothing is asked


def test_a_jump_too_far_ahead_is_refused_without_a_call(site, monkeypatch):
    monkeypatch.setattr(config, "PAGES_JAUNES_MAX_COLD_JUMP", 5)
    with pytest.raises(PagesJaunesBadRequest) as refused:
        search(40)
    assert "page 40" in str(refused.value) and "sort=distance" in str(refused.value) and site.pages == []
    search(1), search(2)
    assert search(5)["businesses"] == []                         # within reach of the last page asked


def test_the_next_link_is_kept_in_this_process(site):
    search(1)
    site.store.clear()                                           # the cache row of page 1 is gone
    search(2)
    assert site.pages == ["quoiqui=plombier&ou=Paris", NEXT_OF_1]              # page 1 was not read again


def test_other_sorts_open_any_page_with_page_ones_link(site):
    search(7, sort="distance")
    assert site.pages[0] == "quoiqui=plombier&ou=Paris&tri=DISTANCE-ASC"
    assert site.pages[1] == NEXT_OF_1.replace("page=2", "page=7") and len(site.pages) == 2
    search(9, sort="distance")
    assert site.pages[2] == NEXT_OF_1.replace("page=2", "page=9")              # page 1 is read once


def test_a_category_link_is_read_as_its_own_first_page(site):
    answer = search(query={"path": "/annuaire/lyon-69/restaurants"}, location=None, sort="rating")
    assert site.pages == ["/annuaire/lyon-69/restaurants?tri=NOTE_GLOBALE-DESC"]
    assert answer["query"] == "https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants" and answer["location"] is None


def test_a_search_link_carries_its_own_place(site):
    answer = search(query={"what": "plombier", "where": "Paris"}, location=None)
    assert answer["location"] == "Paris" and site.pages == ["quoiqui=plombier&ou=Paris"]


# ---- businesses/search: filters ------------------------------------------------------

def test_a_filter_by_name_is_looked_up_on_page_one(site, monkeypatch):
    chip = api._results_page({"what": "plombier", "where": "Paris", "path": None, "tri": None, "pq": None}, 1)["filters"][1]
    assert chip["name"] == "Une urgence ! Ca fuit, c'est bouché !"
    filtered = raw("results_restaurant_lyon_filter_japonais.html.gz")
    monkeypatch.setattr(api, "fetch_results", lambda query=None, path=None, label="search", first_page=False:
                        (site.pages.append(query), filtered if query.startswith("pq=") else PAGE_1)[1])
    answer = search(filter="une urgence ca fuit c'est bouche")
    asked = site.pages[-1]
    assert asked.startswith("pq=") and asked.endswith("&quoiqui=plombier&ou=Paris")
    assert asked.split("&")[0][3:] == api.quote(chip["token"], safe="/")
    assert answer["applied_filters"] == ["Un type de cuisine", "Japonais"] and answer["pagination"]["total_count"] == 191


def test_a_filter_token_goes_out_in_the_sites_own_form(site):
    token = "qBou4NTXoe2+Zuzp/YDdj2VhaBVa/mdTANxh8r/ldQKr0KdYA7Y6HykXh6TL+ILgMflPzKYz=="
    written = "qBou4NTXoe2%2BZuzp/YDdj2VhaBVa/mdTANxh8r/ldQKr0KdYA7Y6HykXh6TL%2BILgMflPzKYz%3D%3D"
    assert api._pq_token(token) == written
    assert api._pq_token(written) == written                                  # as the page wrote it
    assert api._pq_token(written.replace("%", "%25")) == written              # encoded once more on the way
    assert api._pq_token(token.replace("+", " ")) == written                  # a + a query string turned into a space
    assert api._pq_token("Manger maintenant") is None and api._pq_token("A" * 20) is None


def test_an_unknown_filter_name_lists_the_chips(site):
    with pytest.raises(PagesJaunesBadRequest) as refused:
        search(filter="pizza")
    assert "Une réparation" in str(refused.value) and "pizza" in str(refused.value)


def test_a_token_the_site_ignores_is_refused(site):
    with pytest.raises(PagesJaunesBadRequest) as refused:
        search(filter="A" * 80)                                  # the fake site answers the unfiltered page 1
    assert "does not know this token" in str(refused.value)


def test_a_filter_does_not_go_with_a_category_link(site):
    with pytest.raises(PagesJaunesBadRequest):
        search(query={"path": "/annuaire/lyon-69/restaurants"}, location=None, filter="Manger maintenant")


# ---- businesses/search: what the site does not have ----------------------------------

def test_no_result_is_an_empty_page(site, monkeypatch):
    monkeypatch.setattr(api, "fetch_results", lambda *args, **kwargs: None)
    answer = search(query={"what": "zzqxjkvwq"})
    assert answer["businesses"] == [] and answer["filters"] == []
    assert answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 0, "total_count": 0}


def test_an_unknown_place_is_not_found(site, monkeypatch):
    def unknown(query=None, path=None, label="search", first_page=False):
        raise PagesJaunesNotFound("search: unknown place")

    monkeypatch.setattr(api, "fetch_results", unknown)
    with pytest.raises(PagesJaunesNotFound) as missing:
        search(location="Zzqxjkvwq")
    assert "Zzqxjkvwq" in str(missing.value) and "locations/suggestions" in str(missing.value)
    with pytest.raises(PagesJaunesNotFound) as missing:
        search(query={"path": "/annuaire/zzzz-99/restaurants"}, location=None)
    assert "/annuaire/zzzz-99/restaurants" in str(missing.value)


def test_a_phone_number_nobody_is_listed_under_is_an_empty_page(site, monkeypatch):
    def no_place(query=None, path=None, label="search", first_page=False):
        raise PagesJaunesNotFound("search: unknown place")       # what fetch_results makes of results_no_place

    monkeypatch.setattr(api, "fetch_results", no_place)
    answer = search(query={"what": "0199999999", "is_phone": True}, location=None)
    assert answer["businesses"] == [] and answer["query"] == "0199999999" and answer["location"] is None
    assert answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 0, "total_count": 0}


# ---- businesses/details and businesses/reviews ---------------------------------------

@pytest.fixture
def businesses(site, monkeypatch):
    pages = {"58129129": raw("business_58129129_plumber.html.gz"), "51500742": raw("business_51500742_restaurant.html.gz"),
             "03255177": raw("business_03255177_hotel.html.gz")}
    calls = {"business": [], "reviews": []}

    def fetch_business(business):
        calls["business"].append(business)
        if business not in pages:
            raise PagesJaunesNotFound(f"business {business} not found")
        return pages[business]

    def fetch_reviews(business, offset=0, tri=None, note=None, topic=None):
        calls["reviews"].append((business, offset, tri, note, topic))
        if business == "58129129" and offset == 20:
            return raw("reviews_58129129_offset_20.xml.gz")
        if note == 1:
            return raw("reviews_unknown_topic_58129129.xml")     # no review, under a "17 of 37 left" button
        if note == 4:
            return raw("reviews_51500742_rating_4.xml")
        if topic:
            return raw("reviews_51500742_topic_cuisine.xml.gz")
        return raw("reviews_58129129_by_rating.xml.gz")

    monkeypatch.setattr(api, "fetch_business", fetch_business)
    monkeypatch.setattr(api, "fetch_reviews", fetch_reviews)
    return calls


def reviews(business="58129129", page=1, sort="newest", rating=None, topic=None):
    return api.business_reviews(business=business, page=page, sort=sort, rating=rating, topic=topic)


def test_details_is_the_business_page_with_its_first_reviews(businesses):
    details = api.business_details("51500742")
    assert "review_filters" not in details and len(details["reviews"]) == 18
    assert list(details)[:6] == ["id", "name", "link", "categories", "badges", "description"]
    keys = list(details)
    assert keys[keys.index("phone"):keys.index("social") + 1] == ["phone", "phone_international", "phones", "website",
                                                                 "websites", "social"]
    with pytest.raises(PagesJaunesNotFound):
        api.business_details("99999999")


def test_details_and_reviews_share_one_fetch_of_the_page(businesses):
    api.business_details("58129129")
    answer = reviews()
    assert businesses["business"] == ["58129129"] and businesses["reviews"] == []       # page 1 is on the business page
    assert len(answer["reviews"]) == 20 and answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 2,
                                                                     "total_count": 37}
    assert answer["business"] == {"id": "58129129", "name": "Atie Bat", "link": "https://www.pagesjaunes.fr/pros/58129129",
                                  "rating": 5.0, "review_count": 37}
    assert answer["counts_by_rating"] == [{"stars": 5, "count": 37}] and answer["topics"][0] == {"name": "Recommandé", "count": 32}


def test_the_second_page_of_reviews_is_one_review_call(businesses):
    answer = reviews(page=2)
    assert businesses["reviews"] == [("58129129", 20, "date_publication", None, None)]
    assert len(answer["reviews"]) == 17 and answer["pagination"]["total_pages"] == 2
    assert reviews(page=3)["reviews"] == [] and len(businesses["reviews"]) == 1         # past the end: no call


def test_reviews_sorted_by_rating_ask_the_site(businesses):
    reviews(sort="rating")
    assert businesses["reviews"] == [("58129129", 0, "note_globale", None, None)]


def test_reviews_filters_are_counted_from_the_business_page(businesses):
    by_stars = reviews("51500742", rating=4)
    assert businesses["reviews"][-1] == ("51500742", 0, "date_publication", 4, None)
    assert by_stars["pagination"]["total_count"] == 1 and by_stars["filters"] == {"rating": 4, "topic": None}
    assert by_stars["reviews"][0]["source_link"].startswith("https://thefork.fr/")       # filled from the page
    by_topic = reviews("51500742", topic="qualite de la cuisine")
    assert businesses["reviews"][-1] == ("51500742", 0, "date_publication", None, "QUALITE CUISINE")
    assert by_topic["filters"]["topic"] == "Qualité de la cuisine" and by_topic["pagination"]["total_count"] == 10
    assert reviews("51500742", rating=2)["reviews"] == [] and len(businesses["reviews"]) == 2   # the page counts none


def test_a_rating_and_a_topic_together_have_no_total(businesses):
    answer = reviews("51500742", rating=5, topic="Recommande")
    assert answer["pagination"] == {"page": 1, "items_per_page": 20, "has_next": False, "total_pages": None,
                                    "total_count": None}


def test_a_page_that_is_not_full_has_no_next_page_whatever_the_site_says_is_left(businesses):
    answer = reviews("58129129", rating=1, topic="Recommande")     # the site counts what is left of the unfiltered list
    assert businesses["reviews"] == [("58129129", 0, "date_publication", 1, "SATISFACTION RECOMMANDE")]
    assert answer["reviews"] == [] and answer["pagination"]["has_next"] is False


def test_an_unknown_topic_names_the_business_topics(businesses):
    with pytest.raises(PagesJaunesBadRequest) as refused:
        reviews("51500742", topic="prix")
    assert "Qualité de la cuisine" in str(refused.value) and businesses["reviews"] == []


def test_a_business_without_reviews(businesses):
    answer = reviews("03255177")
    assert answer["reviews"] == [] and answer["counts_by_rating"] == [] and answer["topics"] == []
    assert answer["pagination"] == {"page": 1, "items_per_page": 20, "total_pages": 0, "total_count": 0}


# ---- suggestions ---------------------------------------------------------------------

def test_suggestions(site, monkeypatch):
    answers = {"what": "suggestions_what_plomb.json", "where": "suggestions_where_saint.json",
               "activity": "suggestions_activity_plomb.json"}
    monkeypatch.setattr(api, "fetch_suggestions", lambda kind, query, limit=None: json.loads(raw(answers[kind])))
    found = api.businesses_suggestions(query="plomb")
    assert list(found) == ["query", "keywords", "businesses"] and found["keywords"][0] == "plombiers"
    places = api.locations_suggestions(query="saint", limit=3)
    assert places["count"] == 3 and len(places["locations"]) == 3 and places["locations"][0]["slug"] == "saint-etienne-42"
    assert api.categories_suggestions(query="plomb")["categories"][0]["name"] == "plombiers"
