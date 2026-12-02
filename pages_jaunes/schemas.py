"""Marshmallow request schemas for every /pages-jaunes/* route.

ONE param per input (never a sibling `url` / `id` pair):

    business   a business id (8 digits: 58129129) OR any pagesjaunes.fr
               link of the business (/pros/58129129)
    query      what a visitor types in the site's "what or who" box: an
               activity (plombier), a name (Atie Bat), a French phone
               number in any form (the site's reverse lookup) OR a
               pagesjaunes.fr results link (a search link or a category
               page)
    location   what goes in its "where" box: a city, a postcode, a
               department (name or number), a region or a street address

A search needs a location, as on the site; a phone number and a results
link carry their own. `filter` is one of the chips a results page offers,
by its name or by the token an answer gave for it; `sort` and the review
filters take only the values the site reads (it answers an error page for
any other, so they are refused here).
"""
from marshmallow import ValidationError, validates_schema

import config
from pages_jaunes import refs
from schema_fields import BaseSchema, ChoiceField, LimitField, PageField, PositiveInt, QueryField, RefField, StrippedString
from scraper_utils.schema import max_length as _max_length

MAX_LOCATION_LENGTH = 120
MAX_FILTER_LENGTH = 1200        # a chip token is 150 to 400 characters, longer once percent-encoded
MAX_TOPIC_LENGTH = 80
MAX_SUGGESTION_QUERY = 100
MAX_REVIEW_PAGE = 500           # 10,000 reviews; a page past a business's last review is an empty page
MAX_LOCATION_SUGGESTIONS = 10   # the most places the site suggests (limit=20, 50 and 200 answered 10)


class BusinessRefField(RefField):
    resolver = staticmethod(refs.resolve_business)


class SearchQueryField(RefField):
    """What is searched, or a results link -> the search it names (refs.resolve_query)."""
    resolver = staticmethod(refs.resolve_query)


class DefaultedChoice(ChoiceField):
    """A choice whose empty value means its default, as a missing one does
    (StrippedString hands back None for `?sort=`)."""

    def _deserialize(self, value, attr, data, **kwargs):
        value = super()._deserialize(value, attr, data, **kwargs)
        if value is None and isinstance(self.load_default, str):
            return self.load_default
        return value


class BusinessesSearchSchema(BaseSchema):
    query = SearchQueryField(metadata={
        "description": "what to search: an activity (plombier), a business name, a French phone number in any form "
                       "(reverse lookup, no location needed), or a pagesjaunes.fr results link (search or category page)"})
    location = StrippedString(load_default=None, validate=_max_length(MAX_LOCATION_LENGTH), metadata={
        "description": "where: a city (Lyon), a postcode (75011), a department (Rhône, 69), a region (Bretagne) or a "
                       "street address; required unless query is a phone number or a link"})
    page = PageField(max_page=config.PAGES_JAUNES_MAX_PAGE, metadata={
        "description": "results page, 20 businesses each; with sort=relevance ask the pages in order"})
    sort = DefaultedChoice(list(refs.SORTS), load_default=refs.DEFAULT_SORT, metadata={
        "description": "relevance (default), distance (nearest to the centre of the location first), rating "
                       "(best rated first) or reviews (most reviewed first)"})
    filter = StrippedString(load_default=None, validate=_max_length(MAX_FILTER_LENGTH), metadata={
        "description": "one of the filter chips the search offers (`filters` in its answer): the chip's name "
                       "(Manger maintenant) or its token"})

    @validates_schema
    def _place(self, data, **kwargs):
        query = data.get("query") or {}
        carries_place = bool(query.get("is_phone") or query.get("where") or query.get("path"))
        if data.get("location") and carries_place:
            raise ValidationError("Leave location out: a phone number is looked up without a place, and a results "
                                  "link names its own.", "location")
        if not data.get("location") and not carries_place:
            raise ValidationError("A search needs a location (a city, a postcode, a department, a region or an "
                                  "address), as on pagesjaunes.fr.", "location")


class BusinessSchema(BaseSchema):
    business = BusinessRefField(metadata={
        "description": "business id (8 digits, e.g. 58129129) or a pagesjaunes.fr business link"})


class BusinessReviewsSchema(BaseSchema):
    business = BusinessRefField(metadata={
        "description": "business id (8 digits, e.g. 58129129) or a pagesjaunes.fr business link"})
    page = PageField(max_page=MAX_REVIEW_PAGE, metadata={"description": "page of reviews, 20 each"})
    sort = DefaultedChoice(list(refs.REVIEW_SORTS), load_default=refs.DEFAULT_REVIEW_SORT, metadata={
        "description": "newest (default) or rating (highest rated first)"})
    rating = PositiveInt(max_value=5, metadata={"description": "only reviews with this many stars, 1 to 5"})
    topic = StrippedString(load_default=None, validate=_max_length(MAX_TOPIC_LENGTH), metadata={
        "description": "only reviews about one of the business's review topics, by its name (`topics` in the "
                       "answer, e.g. Qualité de la cuisine)"})


class BusinessesSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=MAX_SUGGESTION_QUERY, metadata={
        "description": "the start of an activity or of a business name (plomb)"})


class LocationsSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=MAX_SUGGESTION_QUERY, metadata={
        "description": "the start of a city, district or place name (lyo)"})
    limit = LimitField(default=MAX_LOCATION_SUGGESTIONS, max_size=MAX_LOCATION_SUGGESTIONS, metadata={
        "description": "how many places at most, 1 to 10"})


class CategoriesSuggestionsSchema(BaseSchema):
    query = QueryField(max_length=MAX_SUGGESTION_QUERY, metadata={
        "description": "the start of an activity name (plomb)"})
