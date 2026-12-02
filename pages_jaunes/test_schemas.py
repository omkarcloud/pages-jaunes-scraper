"""Offline tests for the /pages-jaunes/* request schemas."""
import pytest

from pages_jaunes import schemas
from schema_fields import load_query


def ok(schema, **query):
    data, error = load_query(schema, query)
    assert error is None, error
    return data


def bad(schema, field, **query):
    data, error = load_query(schema, query)
    assert data is None and field in error["errors"], error
    return error["errors"][field][0]


# ---- businesses/search ---------------------------------------------------------------

def test_search_defaults():
    data = ok(schemas.BusinessesSearchSchema, query="plombier", location="Paris")
    assert data == {"query": {"what": "plombier"}, "location": "Paris", "page": 1, "sort": "relevance", "filter": None}


def test_search_takes_every_sort_and_a_page():
    for sort in ("relevance", "distance", "rating", "reviews", "RATING"):
        assert ok(schemas.BusinessesSearchSchema, query="hotel", location="Nice", sort=sort)["sort"] == sort.lower()
    assert ok(schemas.BusinessesSearchSchema, query="hotel", location="Nice", sort="")["sort"] == "relevance"
    assert ok(schemas.BusinessesSearchSchema, query="hotel", location="Nice", page="500")["page"] == 500
    assert "Must be one of" in bad(schemas.BusinessesSearchSchema, "sort", query="hotel", location="Nice", sort="price")
    bad(schemas.BusinessesSearchSchema, "page", query="hotel", location="Nice", page="501")
    bad(schemas.BusinessesSearchSchema, "page", query="hotel", location="Nice", page="0")


def test_search_needs_a_location_unless_the_query_carries_its_own():
    message = bad(schemas.BusinessesSearchSchema, "location", query="plombier")
    assert "needs a location" in message
    assert ok(schemas.BusinessesSearchSchema, query="01 43 55 34 28")["query"] == {"what": "0143553428", "is_phone": True}
    link = "https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui=restaurant&ou=Lyon"
    assert ok(schemas.BusinessesSearchSchema, query=link)["query"] == {"what": "restaurant", "where": "Lyon"}
    category = "https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants"
    assert ok(schemas.BusinessesSearchSchema, query=category)["query"] == {"path": "/annuaire/lyon-69/restaurants"}
    assert "Leave location out" in bad(schemas.BusinessesSearchSchema, "location", query=category, location="Lyon")
    assert "Leave location out" in bad(schemas.BusinessesSearchSchema, "location", query="0143553428", location="Paris")


def test_search_refuses_other_sites_links_and_unknown_params():
    assert "pagesjaunes.fr" in bad(schemas.BusinessesSearchSchema, "query", query="https://www.yelp.fr/search?find_desc=x",
                                   location="Paris")
    bad(schemas.BusinessesSearchSchema, "query", location="Paris")
    bad(schemas.BusinessesSearchSchema, "query", query="  ", location="Paris")
    bad(schemas.BusinessesSearchSchema, "radius", query="plombier", location="Paris", radius="5")
    bad(schemas.BusinessesSearchSchema, "location", query="plombier", location="x" * 121)


def test_search_filter_is_kept_as_given():
    data = ok(schemas.BusinessesSearchSchema, query="restaurant", location="Lyon", filter=" Manger maintenant ")
    assert data["filter"] == "Manger maintenant"
    bad(schemas.BusinessesSearchSchema, "filter", query="restaurant", location="Lyon", filter="x" * 1201)


# ---- businesses/details, businesses/reviews ------------------------------------------

def test_business_accepts_an_id_or_a_link():
    assert ok(schemas.BusinessSchema, business="58129129") == {"business": "58129129"}
    assert ok(schemas.BusinessSchema, business="https://www.pagesjaunes.fr/pros/04387672#zoneHoraires") == {"business": "04387672"}
    assert ok(schemas.BusinessSchema, business="4387672") == {"business": "04387672"}
    message = bad(schemas.BusinessSchema, "business", business="la-mere-brazier")
    assert "8 digits" in message and "pagesjaunes.fr" in message
    bad(schemas.BusinessSchema, "business")
    bad(schemas.BusinessSchema, "business", business="https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants")


def test_reviews_defaults_and_filters():
    assert ok(schemas.BusinessReviewsSchema, business="58129129") == {
        "business": "58129129", "page": 1, "sort": "newest", "rating": None, "topic": None}
    data = ok(schemas.BusinessReviewsSchema, business="58129129", page="2", sort="rating", rating="4",
              topic="Qualité de la cuisine")
    assert data == {"business": "58129129", "page": 2, "sort": "rating", "rating": 4, "topic": "Qualité de la cuisine"}


@pytest.mark.parametrize("field,value", [("rating", "0"), ("rating", "6"), ("rating", "five"), ("sort", "oldest"),
                                         ("page", "501"), ("topic", "x" * 81)])
def test_reviews_refuses_values_the_site_does_not_read(field, value):
    bad(schemas.BusinessReviewsSchema, field, business="58129129", **{field: value})


# ---- suggestions ---------------------------------------------------------------------

def test_suggestions():
    assert ok(schemas.BusinessesSuggestionsSchema, query=" plomb ") == {"query": "plomb"}
    assert ok(schemas.CategoriesSuggestionsSchema, query="plomb") == {"query": "plomb"}
    assert ok(schemas.LocationsSuggestionsSchema, query="lyo") == {"query": "lyo", "limit": 10}
    assert ok(schemas.LocationsSuggestionsSchema, query="lyo", limit="3")["limit"] == 3
    bad(schemas.LocationsSuggestionsSchema, "limit", query="lyo", limit="11")
    bad(schemas.BusinessesSuggestionsSchema, "query")
    bad(schemas.BusinessesSuggestionsSchema, "query", query="x" * 101)
    bad(schemas.CategoriesSuggestionsSchema, "limit", query="plomb", limit="3")


def test_every_field_says_what_it_is():
    for schema in (schemas.BusinessesSearchSchema, schemas.BusinessSchema, schemas.BusinessReviewsSchema,
                   schemas.BusinessesSuggestionsSchema, schemas.LocationsSuggestionsSchema,
                   schemas.CategoriesSuggestionsSchema):
        for name, field in schema().fields.items():
            assert field.metadata.get("description"), f"{schema.__name__}.{name}"
