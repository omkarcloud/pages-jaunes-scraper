"""Configuration for the Pages Jaunes Scraper. Everything can be set with an environment
variable.

    PORT                 port the API listens on (default 8000)
    PAGES_JAUNES_PROXY   proxy URL for every request, e.g. http://user:pass@host:port.
                         Pages Jaunes refuses many connections: set a residential proxy
                         (French addresses pass best). Unset, requests go out from your
                         own connection.
    CACHE                0 fetches anew on every call (default 1: an answer is kept in memory for
                         a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

PAGES_JAUNES_PROXY = os.environ.get("PAGES_JAUNES_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
MAX_RETRIES = 3
PAGES_JAUNES_BLOCK_COOLDOWN = 900
PAGES_JAUNES_DIRECT_REFUSALS = 2
PAGES_JAUNES_EXIT = PAGES_JAUNES_PROXY      # the exit every session leaves through: your proxy, or direct
PAGES_JAUNES_FALLBACK_EXITS = ()
PAGES_JAUNES_MAX_COLD_JUMP = 20
PAGES_JAUNES_MAX_PAGE = 500
RETRY_BACKOFF = 2
