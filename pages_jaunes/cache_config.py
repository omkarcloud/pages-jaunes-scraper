"""Cache TTL per /pages-jaunes/* endpoint (cache.py, keyed on the validated
params). A listing is edited by its owner now and then (the page prints
"Mis à jour le …", days to weeks old); what moves faster is on the results
page: the line that says whether a business is open right now.
"""
from datetime import timedelta

# One row per results page (and per composed search answer): it carries each
# business's "open until 19h00" line, which is stale within the hour.
SEARCH_CACHE = timedelta(hours=1)
# The link that opens the next results page, kept in this process: the
# site's tokens still opened the same page 4 days later (2026-12-02); a day
# keeps a list from drifting far from what the site shows now.
LINK_CACHE = timedelta(hours=24)
# One row per business id: the parsed page (details and page 1 of its
# reviews are slices of it). Owners update a listing days apart.
BUSINESS_CACHE = timedelta(hours=12)
# A page of reviews: a business gets a new review days or weeks apart.
REVIEWS_CACHE = timedelta(hours=12)
# The search box's suggestions: activity names and places do not move.
SUGGESTIONS_CACHE = timedelta(days=7)
