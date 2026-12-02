"""Use the scraper straight from Python, no server needed.

    python main.py

Each call validates its params with the same schema the API uses (so the
defaults apply) and returns the same JSON the API does, except that a list
keeps its `pagination` block instead of next / previous links. The results
are written to output/*.json.
"""
import json
import os

from pages_jaunes import api, schemas
from schema_fields import load_query

os.makedirs("output", exist_ok=True)


def run(schema_cls, impl, **params):
    data, error = load_query(schema_cls, {k: str(v) for k, v in params.items()})
    if error:
        raise ValueError(error)
    return impl(**data)


def save(name, data):
    path = os.path.join("output", name)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"saved {path}")


if __name__ == "__main__":
    # The Moulin Rouge's full profile: phones, website, socials, address with GPS,
    # opening hours, rating, its first 20 reviews and its SIRET / SIREN legal data.
    save("businesses_details.json", run(schemas.BusinessSchema, api.business_details, business='08612036'))

    # What the Pages Jaunes search box suggests for "starb": keywords, and Starbucks
    # locations with their address, phones and GPS.
    save("businesses_suggestions.json", run(schemas.BusinessesSuggestionsSchema, api.businesses_suggestions, query='starb'))

    # Page 1 of the restaurants in Paris (20 per page): name, phones, address, GPS,
    # rating, website, tags, plus the filter chips the search offers.
    save("businesses_search.json", run(schemas.BusinessesSearchSchema, api.businesses_search, query='restaurant', location='Paris'))
