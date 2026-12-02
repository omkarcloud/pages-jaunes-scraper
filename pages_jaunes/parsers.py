"""HTML / XML / JSON -> clean dicts for every /pages-jaunes/* endpoint.

Pure functions, no I/O. Fixtures (pages_jaunes/fixtures/, captured through
fetch.py on 2026-12-02; the "no answer", error and challenge pages,
results_carrefour_marseille_by_rating and results_plombier_75011 by the
research on 2026-11-28):

  results_*.html.gz          a results page (/annuaire/chercherlespros, or a category page)
  results_*_map.xml.gz       the map call for the same page (pins + phone numbers)
  business_*.html.gz         a business page (/pros/<id>)
  reviews_*.xml[.gz]         the review call
  suggestions_*.json         the search box's suggestions

What the pages look like (www.pagesjaunes.fr):

  * Links a visitor clicks are not in `href`: a `data-pjlb` attribute holds
    {"url": "<base64>", "ucod": "b64u8"}. pjlb() decodes one.
  * A results page is a list of <li id="bi-<8 digits>">. A row has no phone
    and no coordinates; the map call has both, for the same rows when it is
    sent the page's own map link (parse_results gives it as `map_query`).
  * The link of the next page (`next_query`) carries the `contexte` token
    the paging needs (fetch.py, "Paging").
  * A business page repeats part of itself as ld+json (coordinates, the
    phone in international form, photos); the rest is HTML only: the legal
    block (SIRET, NAF), websites, the review filters, menus, services.
  * The data calls answer XML: <changes><update id=..><![CDATA[ html or
    json ]]></update>...</changes>.
  * Dates are French text ("Le 18 novembre 2026"), prices "98 €" or "28,00€".
"""
import base64
import html as html_lib
import json
import re
from urllib.parse import urlsplit

from lxml import html as lxml_html

from pages_jaunes.refs import SITE, absolute, business_link
from scraper_utils.dates import day_first_date, french_date
from scraper_utils.text import clean, html_to_text
from scraper_utils.values import as_dict, as_list, first_int, g, num, rating as to_rating

_WS_RE = re.compile(r"\s+")
_BUSINESS_ID_RE = re.compile(r"(?<![0-9])([0-9]{8})(?![0-9])")
_POSTCODE_RE = re.compile(r"^(.*?)\s*\b([0-9]{5})\s+(.+)$")
_CHANGE_RE = re.compile(r"<(\w+) id=\"([^\"]+)\"><!\[CDATA\[(.*?)\]\]></\1>", re.S)
_TIME_RE = re.compile(r"([0-9]{1,2})\s*h\s*([0-9]{2})?")
_PRICE_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*€")
_PAGE_RE = re.compile(r"Page\s*([0-9]+)\s*/\s*([0-9]+)")
_DAYS = {"lundi": "monday", "mardi": "tuesday", "mercredi": "wednesday", "jeudi": "thursday", "vendredi": "friday",
         "samedi": "saturday", "dimanche": "sunday"}
_LD_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# the class a link of the "Sites et réseaux sociaux" list carries -> the network's name
_NETWORKS = {"FACEBOOK": "facebook", "INSTAGRAM": "instagram", "TWITTER": "x", "YOUTUBE": "youtube",
             "LINKEDIN": "linkedin", "PINTEREST": "pinterest", "TIKTOK": "tiktok", "SNAPCHAT": "snapchat",
             "TRIPADVISOR": "tripadvisor", "VIADEO": "viadeo", "DAILYMOTION": "dailymotion", "WHATSAPP": "whatsapp"}
_SITE_CLASS = "SITE_EXTERNE"
# the label of a legal-block line -> its key
_LEGAL_KEYS = {
    "siret": "siret", "code naf": "naf_code", "typologie de l'etablissement": "establishment_type",
    "effectif de l'etablissement": "establishment_headcount", "siren": "siren", "forme juridique": "legal_form",
    "creation d'entreprise": "creation_date", "effectif de l'entreprise": "company_headcount",
    "autres denominations": "other_names", "capital social": "share_capital", "chiffre d'affaires": "revenue",
    "numero de tva": "vat_number", "tva intracommunautaire": "vat_number",
}
NO_COMMENT = "Avis déposé sans commentaire"     # what a review without a text shows
_HIGHLIGHT_KINDS = (("bi-event", "event"), ("bi-actuality", "news"), ("bi-promotion", "promotion"))


# ---- small helpers -------------------------------------------------------------------

def tree(markup):
    """HTML text -> an lxml root (never raises; nothing -> an empty <div>)."""
    try:
        return lxml_html.fromstring(markup if markup and markup.strip() else "<div></div>")
    except Exception:
        return lxml_html.fromstring("<div></div>")


def text_of(node):
    """The text a visitor reads in a node, whitespace collapsed; None for nothing."""
    if node is None:
        return None
    value = node if isinstance(node, str) else node.text_content()
    value = _WS_RE.sub(" ", value.replace("\xa0", " ")).strip()
    return value or None


def _has_class(name):
    return f'contains(concat(" ", normalize-space(@class), " "), " {name} ")'


def first(node, path):
    found = node.xpath(path) if node is not None else []
    return found[0] if found else None


def classes(node):
    return set((node.get("class") or "").split()) if node is not None else set()


def pjlb(node):
    """The link a `data-pjlb` attribute hides ({"url": base64}); None when the
    node has none or it does not decode."""
    raw = node.get("data-pjlb") if node is not None else None
    if not raw:
        return None
    try:
        value = json.loads(raw)["url"].replace("\\/", "/")
        return base64.b64decode(value + "=" * (-len(value) % 4)).decode("utf-8", "replace") or None
    except Exception:
        return None


def link_of(node):
    """Where a link leads: its data-pjlb, else its href; a full link, or None
    for a script link, an anchor or nothing."""
    if node is None:
        return None
    return absolute(pjlb(node) or node.get("href"))


def french_number(value):
    """'2 475' / '16 046' / '1,5' -> 2475 / 16046 / 1.5; None for no number."""
    if value is None:
        return None
    text = re.sub(r"[\s \xa0]", "", str(value)).replace(",", ".")
    found = re.search(r"-?[0-9]+(?:\.[0-9]+)?", text)
    if not found:
        return None
    number = float(found.group(0))
    return int(number) if number.is_integer() else number


def price(value):
    """'98 €' / '80.0 €' / '28,00€' -> 98 / 80 / 28 (euros); None for no price."""
    found = _PRICE_RE.search(str(value or "").replace("\xa0", " "))
    return french_number(found.group(1)) if found else None


def clock(value):
    """'12h00' / '9h' / '19h45' -> '12:00' / '09:00' / '19:45'; None for anything else."""
    found = _TIME_RE.search(str(value or ""))
    if not found:
        return None
    hour, minute = int(found.group(1)), int(found.group(2) or 0)
    return f"{hour:02d}:{minute:02d}" if hour <= 24 and minute < 60 else None


def split_address(value):
    """'12 rue Royale 69001 Lyon' -> {"address", "street", "postal_code", "city"}."""
    full = text_of(value) if value is not None else None
    if not full:
        return {"address": None, "street": None, "postal_code": None, "city": None}
    found = _POSTCODE_RE.match(full)
    if not found:
        return {"address": full, "street": None, "postal_code": None, "city": None}
    return {"address": full, "street": found.group(1).strip(" ,") or None, "postal_code": found.group(2),
            "city": found.group(3).strip() or None}


def changes(xml_text):
    """A data call's answer -> {block id: its CDATA text} (the last one wins for a repeated id)."""
    return {block_id: body for _, block_id, body in _CHANGE_RE.findall(xml_text or "")}


def ld_json(root):
    """Every ld+json object of a page, lists flattened."""
    found = []
    for script in root.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text or "")
        except ValueError:
            continue
        found.extend(item for item in (data if isinstance(data, list) else [data]) if isinstance(item, dict))
    return found


def _query(link):
    return urlsplit(link).query if link else None


# ---- results pages -------------------------------------------------------------------

def parse_results(page):
    """A results page -> {"heading", "total_count", "page", "total_pages",
    "sort", "rows", "filters", "applied_filters", "next_query", "map_query"}.
    `next_query` and `map_query` are raw query strings, as the page wrote
    them."""
    root = tree(page)
    rows = [parse_result_row(item) for item in root.xpath('//li[starts-with(@id, "bi-")]')]
    rows = [row for row in rows if row]
    counter = text_of(first(root, f'//*[{_has_class("pagination-compteur")}]')) or ""
    paging = _PAGE_RE.search(counter)
    current = int(paging.group(1)) if paging else 1
    heading = text_of(first(root, "//h1"))
    total = french_number(text_of(first(root, '//*[@id="SEL-nbresultat"]')))
    if total is None and heading:
        found = re.search(r"Retrouvez les\s*([0-9\s ]+)\s*résultats", heading)      # a filtered page says it in its h1
        total = french_number(found.group(1)) if found else None
    if heading and heading.startswith("Retrouvez les"):
        title = text_of(first(root, "//title")) or ""
        heading = re.sub(r"\s*-\s*PagesJaunes\s*$", "", re.sub(r"^Résultats\s*:\s*", "", title)) or None
    selected = first(root, '//select[@name="tri"]/option[@selected]')
    next_query, map_query = None, None
    for anchor in root.xpath("//a[@data-pjlb]"):
        link = pjlb(anchor) or ""
        if link.startswith("/carte/recherche?") and map_query is None:
            map_query = _query(link)
        elif link.startswith("/annuaire/chercherlespros?") and "link_pagination" in classes(anchor):
            number = re.search(r"[?&]page=([0-9]+)", link)
            if number and int(number.group(1)) == current + 1:
                next_query = _query(link)
    return {
        "heading": heading,
        "total_count": total if total is not None else (len(rows) if rows and not paging else None),
        "page": current,
        "total_pages": int(paging.group(2)) if paging else (1 if rows else 0),
        "sort": selected.get("value") if selected is not None else None,
        "rows": rows,
        "filters": parse_filters(root),
        "applied_filters": parse_applied_filters(root),
        "next_query": next_query,
        "map_query": map_query,
    }


def parse_filters(root):
    """The chips of a results page's "Vous cherchez … pour :" dialogue ->
    [{"name", "token", "question", "is_selected"}]. `token` is the chip's
    `pq` value, as the page wrote it (percent-encoded). The choices the
    dialogue asks for next come first, with their question; then the
    first-level chips."""
    chips, seen = [], set()

    def add(anchor, question, selected):
        found = re.search(r"[?&]pq=([^&]+)", pjlb(anchor) or "")
        name = text_of(first(anchor, f'.//*[{_has_class("value")}]'))
        if not found or not name or "pq-reset" in classes(anchor) or found.group(1) in seen:
            return
        seen.add(found.group(1))
        chips.append({"name": name, "token": found.group(1), "question": question, "is_selected": selected})

    dialogue = first(root, f'//*[{_has_class("pq-container")}]')
    if dialogue is not None:
        question = text_of(first(dialogue, f'.//*[{_has_class("bulle-last-question")}]'))
        for anchor in dialogue.xpath(f'.//*[@id="container-dialogue-niveau"]//li[{_has_class("pq-item")}]//a[@data-pjlb]'):
            add(anchor, question, False)
    for anchor in root.xpath(f'//*[@id="pq-aside-container"]//li[{_has_class("pq-item")}]//a[@data-pjlb]'):
        add(anchor, None, "pq-level-actif" in classes(anchor))
    return chips


def parse_applied_filters(root):
    """The chips already chosen on a results page, in order (['Un type de cuisine', 'Japonais']); [] for none."""
    dialogue = first(root, f'//*[{_has_class("pq-container")}]')
    if dialogue is None:
        return []
    chosen = [text_of(first(dialogue, f'.//*[{_has_class("pq-btn-recap")}]//*[{_has_class("value")}]'))]
    chosen += [text_of(node) for node in dialogue.xpath(f'.//*[{_has_class("pq-bulle-inverse")}]//*[{_has_class("value")}]')]
    return [name for name in chosen if name]


def parse_result_row(item):
    """One <li id="bi-…"> of a results page -> a row (no phone, no coordinates: the map call has them)."""
    found = _BUSINESS_ID_RE.search(item.get("id") or "")
    name = text_of(first(item, f'.//*[{_has_class("bi-denomination-title")}]'))
    if not found or not name:
        return None
    row_classes = classes(item)
    activity = text_of(first(item, f'.//*[{_has_class("bi-activity-unit")}]')) or ""
    more = re.search(r"\+\s*([0-9]+)\s*$", activity)
    category = activity[:more.start()].strip() if more else activity
    address_link = first(item, f'.//a[{_has_class("bi-adresse-link")}]')
    address = None
    if address_link is not None:
        parts = [address_link.text or ""]
        for child in address_link:
            if "matched" in classes(child):
                parts.append(child.text_content())
            parts.append(child.tail or "")
        address = text_of(" ".join(parts))
    partner = first(item, f'.//*[{_has_class("avis-partenaire")}]')
    closure = first(item, f'.//*[{_has_class("bi-suspect_cessation")} or {_has_class("bi-permanently-closed")}]')
    area = first(item, f'.//*[{_has_class("bi-ext-zv")}]')
    distance = first(item, f'.//*[{_has_class("tag-full")}]/*[{_has_class("value")}]')
    highlight = first(item, f'.//a[{_has_class("bi-avis")}]')
    thumbnail = first(item, f'.//*[{_has_class("bi-visual")}]//img')
    photos = text_of(first(item, f'.//*[{_has_class("gallerie-btn-photos")}]'))
    actions = []
    for anchor in item.xpath(f'.//*[{_has_class("bi-ctas")}]//a[@data-pjlb]'):
        target = link_of(anchor)
        label = text_of(anchor)
        if target and label and not target.startswith(SITE) and {"name": label, "link": target} not in actions:
            actions.append({"name": label, "link": target})
    news = []
    for css, kind in _HIGHLIGHT_KINDS:
        for anchor in item.xpath(f'.//a[{_has_class(css)}]'):
            value = text_of(first(anchor, f'.//*[{_has_class("value")}]'))
            if value:
                news.append({"type": kind, "text": value})
    return {
        "id": found.group(1),
        "name": name,
        "link": business_link(found.group(1)),
        "categories": [category] if category else [],
        "badges": [text_of(badge).lower() for badge in item.xpath(f'.//*[{_has_class("bi-badge")}]') if text_of(badge)],
        "description": text_of(first(item, f'.//*[{_has_class("bi-description")}]')),
        "tags": [text_of(tag) for tag in item.xpath(f'.//li[{_has_class("bi-tag")}]') if text_of(tag)],
        "location": {
            **split_address(address),
            "latitude": None,
            "longitude": None,
            "service_area": re.sub(r"^Couvre\s+", "", text_of(area)) if area is not None and text_of(area) else None,
            "distance_km": _distance_km(text_of(distance)),
        },
        "phone": None,
        "phones": [],
        "website": link_of(first(item, f'.//a[{_has_class("bi-website")}]')),
        "rating": to_rating(french_number(text_of(first(item, f'.//*[{_has_class("note_moyenne")}]')))),
        "review_count": first_int(text_of(first(item, f'.//*[{_has_class("bi-rating")}]'))),
        "partner_rating": _partner_rating(partner),
        "review_highlight": _review_highlight(highlight),
        "news": news,
        "fuel_prices": _fuel_prices(first(item, f'.//a[{_has_class("bi-fuel")}]')),
        "actions": actions,
        "thumbnail": absolute(thumbnail.get("src")) if thumbnail is not None else None,
        "photo_count": first_int(photos),
        "open_status": None,
        "closure_note": text_of(closure),
        "is_permanently_closed": closure is not None and "bi-permanently-closed" in classes(closure),
        "is_owner_edited": bool(item.xpath(f'.//*[{_has_class("icon-certification-plein")}]')),
        "is_premium_listing": "bi-propay" in row_classes,
        "is_sponsored": bool(item.xpath(f'.//*[{_has_class("bi-ranke")}]')),
        "has_online_booking": "bi-with-calendar" in row_classes or bool(item.xpath(f'.//*[{_has_class("bi-calendar-container")}]')),
    }


def _distance_km(value):
    """'5,5 km de Lyon' / '850 m de Lyon' -> 5.5 / 0.85."""
    found = re.search(r"([0-9]+(?:[.,][0-9]+)?)\s*(km|m)\b", value or "")
    if not found:
        return None
    amount = float(found.group(1).replace(",", "."))
    return round(amount / 1000, 3) if found.group(2) == "m" else amount


def _partner_rating(node):
    """'4.6 sur Tripadvisor (33 avis)' -> {"source", "rating", "review_count"}."""
    if node is None:
        return None
    strongs = node.xpath(".//strong | .//button")
    source = next((text_of(el) for el in strongs if "buttonScrollTo" in classes(el)), None)
    value = text_of(first(node, f'.//strong[{_has_class("txt_l")}]'))
    if not source and not value:
        return None
    return {"source": source, "rating": to_rating(french_number(value)),
            "review_count": first_int(text_of(first(node, f'.//*[{_has_class("avis-partenaire-nb")}]')))}


def _review_highlight(anchor):
    """The review teaser of a row -> {"summary", "quote", "review_id"}."""
    if anchor is None:
        return None
    summary = text_of(first(anchor, f'.//*[{_has_class("nb-positifs")}]'))
    quote = text_of(first(anchor, f'.//*[{_has_class("qualites")}]'))
    review = re.search(r"id_avis=([0-9a-f]{24})", pjlb(anchor) or "")
    if not summary and not quote:
        return None
    return {"summary": summary, "quote": quote, "review_id": review.group(1) if review else None}


def _fuel_prices(anchor):
    """A station's price teaser -> [{"name", "price", "currency", "updated_date"}]."""
    if anchor is None:
        return []
    dates = {}
    cells = [text_of(cell) for cell in anchor.xpath(f'.//*[{_has_class("bloc-hover")}]/*')]
    for name, written in zip(cells[0::2], cells[1::2]):
        dates[name] = day_first_date(written or "")
    out = []
    for block in anchor.xpath(f'.//li[{_has_class("bloc-fuel")}]'):
        name = text_of(first(block, ".//strong"))
        amount = num(text_of(first(block, ".//div")))
        if name:
            out.append({"name": name, "price": amount, "currency": "EUR" if amount is not None else None,
                        "updated_date": dates.get(name)})
    return out


def parse_map(xml_text):
    """The map call's answer -> {business id: {"latitude", "longitude",
    "phones", "categories", "open_status", "rating", "review_count"}}."""
    blocks = changes(xml_text)
    found = {}
    try:
        pins = as_list(json.loads(blocks.get("searchByCoordinates") or "{}").get("listePastilles"))
    except ValueError:
        pins = []
    for pin in pins:
        match = _BUSINESS_ID_RE.search(str(as_dict(pin).get("identifiant") or ""))
        if not match:
            continue
        position = as_list(pin.get("coordinates"))
        status = re.search(r"id='contenuChaud'[^>]*>(.*?)</p>", pin.get("texte_marker") or "", re.S)
        found[match.group(1)] = {
            "latitude": num(position[0]) if len(position) == 2 else None,
            "longitude": num(position[1]) if len(position) == 2 else None,
            "phones": [], "categories": [],
            "open_status": clean(re.sub(r"<[^>]+>", " ", status.group(1))) if status else None,
            "rating": None, "review_count": None,
        }
    for block in tree(blocks.get("list-bi")).xpath(f'//*[{_has_class("teaser")}]'):
        match = next((_BUSINESS_ID_RE.search(name[3:]) for name in classes(block) if name.startswith("bi-")), None)
        if not match:
            continue
        row = found.setdefault(match.group(1), {"latitude": None, "longitude": None, "phones": [], "categories": [],
                                                "open_status": None, "rating": None, "review_count": None})
        for number in block.xpath(f'.//*[{_has_class("num")}]'):
            value = text_of(number.get("title") or number.text_content())
            if value and value not in row["phones"]:
                row["phones"].append(value)
        activity = text_of(first(block, f'.//*[{_has_class("activite")}]'))
        row["categories"] = [part.strip() for part in activity.split(",") if part.strip()] if activity else []
        row["open_status"] = row["open_status"] or text_of(first(block, f'.//*[{_has_class("horaires")}]'))
        row["rating"] = to_rating(french_number(text_of(first(block, f'.//*[{_has_class("bi-note")}]//strong'))))
        row["review_count"] = first_int(text_of(first(block, f'.//*[{_has_class("nb_avis")}]')))
    return found


def merge_map(rows, on_map):
    """Fill each row's phone, coordinates, full category list and open status from the map call (by id)."""
    for row in rows:
        extra = on_map.get(row["id"])
        if not extra:
            continue
        row["location"]["latitude"], row["location"]["longitude"] = extra["latitude"], extra["longitude"]
        row["phones"] = extra["phones"]
        row["phone"] = extra["phones"][0] if extra["phones"] else None
        if extra["categories"]:
            row["categories"] = _whole_names(extra["categories"], row["categories"])
        row["open_status"] = extra["open_status"]
        if row["rating"] is None:
            row["rating"], row["review_count"] = extra["rating"], extra["review_count"]
    return rows


def _whole_names(parts, names):
    """The map call writes a business's categories as one comma-joined line,
    so a category whose own name has a comma ('supermarchés, hypermarchés')
    comes out of parse_map cut in two: put back together each one the
    results page named whole (`names`)."""
    out = list(parts)
    for name in names:
        cut = [part.strip() for part in name.split(",") if part.strip()]
        if len(cut) < 2:
            continue
        for start in range(len(out) - len(cut) + 1):
            if out[start:start + len(cut)] == cut:
                out[start:start + len(cut)] = [name]
                break
    return out


# ---- reviews -------------------------------------------------------------------------

def parse_review(item, default_source="PagesJaunes"):
    """One <li id="Avis-…"> (a business page and the review call write the same item) -> a review."""
    found = re.search(r"Avis-([0-9a-f]{24})", item.get("id") or "")
    if not found:
        return None
    profile = pjlb(first(item, f'.//a[{_has_class("lien-utilisateur")}]')) or ""
    experience = text_of(first(item, f'.//*[{_has_class("experience")}]'))
    topic = text_of(first(item, f'.//small[{_has_class("rubrique")}]'))
    source = text_of(first(item, f'.//*[{_has_class("avis-partenaires")}]//span/span'))
    likes = text_of(first(item, f'.//button[{_has_class("btn-review-likes")}]//*[{_has_class("value")}]'))
    reply = first(item, f'.//*[{_has_class("reponse-pro")}]')
    partner_link = link_of(first(item, f'.//*[{_has_class("abus-form")}]//*[{_has_class("avis-partenaire-link")}]//a'))
    return {
        "id": found.group(1),
        "title": text_of(first(item, f'.//*[{_has_class("infos-commentaires")}]//*[{_has_class("titre")}]')),
        "text": _comment(first(item, f'.//*[{_has_class("infos-commentaires")}]//blockquote')),
        "rating": to_rating(french_number(text_of(first(item, f'.//*[{_has_class("fd-note")}]//strong')))),
        "date": french_date(text_of(first(item, f'.//small[{_has_class("date")}]')) or ""),
        "experience_date": french_date(experience or ""),
        "is_experience_proven": bool(experience and "prouvée" in experience),
        "category": re.sub(r"^au sujet de\s+", "", topic) if topic else None,
        "positive_points": _points(item, "plus"),
        "negative_points": _points(item, "moins"),
        "criteria": _criteria(item),
        "likes_count": first_int(likes) or 0,
        "source": source or default_source,
        "source_link": partner_link if source else None,
        "author": {
            "name": text_of(first(item, f'.//*[{_has_class("pseudo")}]')),
            "profile_link": absolute(profile) if profile.startswith("/utilisateur/") else None,
        },
        "owner_reply": {
            "text": _block_text(first(reply, ".//blockquote")),
            "date": french_date(text_of(first(reply, f'.//*[{_has_class("info")}]')) or ""),
        } if reply is not None and first(reply, ".//blockquote") is not None else None,
    }


def _points(item, kind):
    """A review's "Les points positifs" / "négatifs" text; None when it has none."""
    block = first(item, f'.//*[{_has_class("plus-moins")}]/*[{_has_class(kind)}]')
    if block is None:
        return None
    return text_of(" ".join(text_of(node) or "" for node in block.xpath("./p") if "h5" not in classes(node)))


def _criteria(item):
    """The marks a review gives per criterion -> [{"name", "rating"}]."""
    out = []
    for line in item.xpath(f'.//*[{_has_class("criteres")}]//dl'):
        name = text_of(first(line, ".//dt"))
        mark = re.search(r"([0-9](?:[.,][0-9])?)\s*/\s*5", text_of(first(line, ".//dd")) or "")
        if name:
            out.append({"name": name, "rating": french_number(mark.group(1)) if mark else None})
    return out


def _block_text(node):
    """A comment's or a description's text with its line breaks kept; None for nothing."""
    if node is None:
        return None
    value = html_to_text(lxml_html.tostring(node, encoding="unicode", with_tail=False))
    return value.replace("\xa0", " ").strip() or None if value else None


def _comment(node):
    """A review's text; None for the line the site prints under a rating left without one."""
    value = _block_text(node)
    return None if value == NO_COMMENT else value


def parse_reviews(xml_text):
    """The review call's answer -> {"reviews": [...], "remaining": how many
    more the site would load after these (None when it does not say),
    "total": how many match in all (None when it does not say)}."""
    blocks = changes(xml_text)
    reviews = [parse_review(item) for item in tree(blocks.get("liste-contributions")).xpath('//li[starts-with(@id, "Avis-")]')]
    more = re.search(r"\(([0-9]+)\s*/\s*([0-9]+)\)", html_lib.unescape(blocks.get("contributions") or blocks.get("bouton-plus-contributions") or ""))
    return {
        "reviews": [review for review in reviews if review],
        "remaining": int(more.group(1)) if more else None,
        "total": int(more.group(2)) if more else None,
    }


# ---- a business page -----------------------------------------------------------------

def parse_business(page, business=None):
    """A business page -> the full record (api.py slices it for details and reviews)."""
    root = tree(page)
    data = next((item for item in ld_json(root) if "address" in item or "telephone" in item or "geo" in item), {})
    canonical = first(root, '//link[@rel="canonical"]')
    found = _BUSINESS_ID_RE.search((canonical.get("href") if canonical is not None else "") or str(data.get("url") or ""))
    business = business or (found.group(1) if found else None)
    header = first(root, '//*[@id="teaser-header"]')
    name = text_of(first(header, ".//h1")) or clean(data.get("name"))
    address = split_address(first(header, f'.//a[{_has_class("address")}]'))
    partner_ratings = _partner_ratings(root)
    contact = first(root, '//*[@id="blocCoordonnees"]')
    websites, social = _sites(contact)
    main_site = link_of(first(header, f'.//*[{_has_class("lvs-container")}]//a'))
    if not websites and main_site and not _network_of(main_site):
        websites = [main_site]
    phones = _phones(contact) or _phones(header)
    photos = [absolute(img.get("src")) for img in root.xpath('//*[@id="photosVideos"]//a//img') if img.get("src")]
    ld_photos = [clean(as_dict(photo).get("url")) for photo in as_list(data.get("photos")) if as_dict(photo).get("url")]
    logo = first(header, f'.//figure[{_has_class("header-visuel")}]//img')
    updated = text_of(first(root, f'//*[{_has_class("maj-date")}]'))
    hours_updated = text_of(first(root, f'//*[{_has_class("last-maj-horaire")}]'))
    facts, payment_methods, fees = _facts(root)
    review_filters = _review_filters(root)
    reviews = [parse_review(item) for item in root.xpath('//*[@id="blocAvis"]//li[starts-with(@id, "Avis-")]')]
    closure = first(header, f'.//*[{_has_class("bi-suspect_cessation")} or {_has_class("bi-permanently-closed")}]')
    return {
        "id": business,
        "name": name,
        "link": business_link(business) if business else None,
        "categories": _categories(root),
        "badges": _unique(text_of(badge).lower() for badge in root.xpath(
            f'//*[@id="teaser-header" or @id="header-qui-sticke"]//*[{_has_class("bi-badge")}]') if text_of(badge)),
        "description": _block_text(first(root, f'//*[@id="teaser-description"]//*[{_has_class("description")}]'))
        or clean(data.get("description")),
        "location": {
            **address,
            "country": clean(g(data, "address", "addressCountry")) or "FR",
            "latitude": num(g(data, "geo", "latitude")),
            "longitude": num(g(data, "geo", "longitude")),
        },
        "phone": phones[0]["number"] if phones else None,
        "phone_international": clean(data.get("telephone")),
        "phones": phones,
        "website": own_website(name, websites),
        "websites": websites,
        "social": social,
        "actions": _actions(header),
        "rating": to_rating(french_number(text_of(first(header, f'.//*[{_has_class("note_moyenne")}]')))),
        "review_count": first_int(text_of(first(header, f'.//*[{_has_class("bi-rating")}]'))),
        "rating_distribution": _rating_distribution(root),
        "partner_ratings": partner_ratings,
        "listed_review_count": review_filters["total"],
        "listed_reviews_by_rating": review_filters["ratings"],
        "review_topics": _review_topics(root, review_filters["topics"]),
        "opening_hours": _opening_hours(root, data),
        "hours_updated_date": french_date(hours_updated or ""),
        "payment_methods": payment_methods,
        "fees": fees,
        "facts": facts,
        "offerings": _offerings(root),
        "menu": _menu(root),
        "legal": _legal(root),
        "legal_notices": _legal_notices(root),
        "logo": absolute(logo.get("src")) if logo is not None else None,
        "photos": _unique(ld_photos or photos),
        "photo_count": first_int(text_of(first(root, f'//*[@id="photosVideos"]//*[{_has_class("richM-nb")}]'))) or len(ld_photos or photos),
        "listed_in": _listed_in(root),
        "nearby_charging_stations": _charging_stations(root),
        "closure_note": text_of(closure),
        "is_owner_edited": bool(header is not None and header.xpath(f'.//*[{_has_class("icon-certification-plein")}]')),
        "updated_date": french_date(updated or ""),
        "updated_ago": re.sub(r"^Mis à jour\s+", "", updated).rstrip(". ") if updated and not french_date(updated) else None,
        "review_filters": review_filters,
        "reviews": [review for review in reviews if review],
    }


def _unique(values):
    out = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


def _categories(root):
    """The business's activities, the main one first."""
    out = []
    for node in root.xpath(f'//*[@id="zoneMultiactivite"]//*[{_has_class("activite")}]'):
        value = text_of(node)
        if value and value not in out:
            out.append(value)
    if not out:
        for node in root.xpath(f'//*[@id="teaser-header"]//*[{_has_class("zone-activites")}]//*[{_has_class("activite")}]'):
            value = text_of(node)
            if value and value not in out:
                out.append(value)
    return out


def _network_of(link):
    host = (urlsplit(link).netloc or "").lower()
    for domain, network in (("facebook.com", "facebook"), ("instagram.com", "instagram"), ("twitter.com", "x"),
                            ("x.com", "x"), ("youtube.com", "youtube"), ("linkedin.com", "linkedin"),
                            ("tiktok.com", "tiktok"), ("pinterest.", "pinterest")):
        if host == domain or host.endswith("." + domain) or (domain.endswith(".") and domain in host):
            return network
    return None


def _sites(contact):
    """The "Sites et réseaux sociaux" list -> (websites, [{"network", "link"}])."""
    websites, social = [], []
    if contact is None:
        return websites, social
    for anchor in contact.xpath(f'.//*[{_has_class("bloc-info-sites-reseaux")}]//li//a[@data-pjlb]'):
        link = link_of(anchor)
        if not link or link.startswith(SITE):
            continue
        kind = next((name for name in classes(anchor) if name.isupper()), None)
        network = _NETWORKS.get(kind) or (None if kind == _SITE_CLASS else _network_of(link)) or (
            kind.lower() if kind and kind != _SITE_CLASS else None)
        if network:
            if {"network": network, "link": link} not in social:
                social.append({"network": network, "link": link})
        elif link not in websites:
            websites.append(link)
    return websites, social


def own_website(name, websites):
    """Which of a business's listed websites is its own: the first whose
    host carries a word of the business's name ('La Mère Brazier' ->
    www.lamerebrazier.fr, not the guide that lists it), else the first."""
    if not websites:
        return None
    words = [word for word in re.findall(r"[a-z0-9]+", _fold(name)) if len(word) >= 4]
    for link in websites:
        host = re.sub(r"[^a-z0-9]", "", _fold(urlsplit(link).netloc))
        if any(word in host for word in words):
            return link
    return websites[0]


def _fold(value):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in text if not unicodedata.combining(ch)).lower()


def _phones(block):
    """The numbers of a contact block -> [{"type", "number"}] (type as the site labels it)."""
    out = []
    if block is None:
        return out
    for holder in block.xpath(f'.//*[{_has_class("coord-numero")}]'):
        label = first(holder, ".//span[@title]")
        kind = (label.get("title") if label is not None else None) or "Téléphone"
        parts = [holder.text or ""] + [child.tail or "" for child in holder]
        number = text_of(" ".join(parts))
        if number and re.search(r"[0-9]{2}", number) and not any(phone["number"] == number for phone in out):
            out.append({"type": kind, "number": number})
    return out


def _actions(header):
    """The header's buttons that lead off the site (book, quote) -> [{"name", "link"}]."""
    out = []
    if header is None:
        return out
    for anchor in header.xpath(f'.//*[{_has_class("teaser-zone-cta")}]//a[@data-pjlb]'):
        link, label = link_of(anchor), text_of(anchor)
        if link and label and not link.startswith(SITE) and {"name": label, "link": link} not in out:
            out.append({"name": label, "link": link})
    return out


def _rating_distribution(root):
    """"Répartition des notes PagesJaunes" -> [{"stars", "count"}], 5 first."""
    out = []
    for line in root.xpath(f'//*[@id="zone-notes-avis"]//li[{_has_class("progress-rating")}]'):
        stars = first_int(line.text or "")
        count = first_int(text_of(first(line, f'.//*[{_has_class("avis-count")}]')))
        if stars:
            out.append({"stars": stars, "count": count or 0})
    return out


def _partner_ratings(root):
    """The ratings other sites give -> [{"source", "rating", "review_count", "link"}]."""
    out = []
    for line in root.xpath(f'//*[@id="zone-notes-avis"]//li[{_has_class("avis-partenaire-li")}]'):
        label = text_of(first(line, ".//a/span")) or text_of(first(line, ".//a")) or ""
        found = re.search(r"sur\s+(.+?)\s*\(\s*([0-9\s ]+)\s*avis\s*\)", label)
        out.append({
            "source": found.group(1) if found else (re.sub(r"^sur\s+", "", label) or None),
            "rating": to_rating(french_number(text_of(first(line, f'.//*[{_has_class("avis-partenaire-note")}]')))),
            "review_count": french_number(found.group(2)) if found else None,
            "link": link_of(first(line, ".//a[@data-pjlb]")),
        })
    return [row for row in out if row["source"]]


def _review_filters(root):
    """The filter form above a business's reviews -> {"total", "ratings":
    [{"stars", "count"}], "topics": [{"name", "token", "count"}]}. `token`
    is the value the review call takes."""
    ratings, topics = [], []
    form = first(root, '//*[@id="bloc-filtre-avis"]')
    if form is None:
        return {"total": None, "ratings": ratings, "topics": topics}
    for field in form.xpath('.//input[@name="avis[note]"]'):
        label = first(form, f'.//label[@for="{field.get("id")}"]')
        ratings.append({"stars": first_int(field.get("value")),
                        "count": first_int(text_of(first(label, './/span[starts-with(@id, "nb-avis-note")]'))) or 0})
    for field in form.xpath('.//input[@name="avis[qualite_asa]"]'):
        label = first(form, f'.//label[@for="{field.get("id")}"]')
        value = first(label, f'.//*[{_has_class("value")}]')
        name = (text_of(value.text or "") or "").rstrip(" (") or None if value is not None else None
        topics.append({"name": name, "token": field.get("value"),
                       "count": first_int(text_of(first(label, './/span[starts-with(@id, "nb-avis-qualite")]'))) or 0})
    ratings.sort(key=lambda row: -(row["stars"] or 0))
    return {"total": sum(row["count"] for row in ratings) if ratings else None, "ratings": ratings,
            "topics": [topic for topic in topics if topic["name"] and topic["token"]]}


def _review_topics(root, filter_topics):
    """"Les qualités citées dans les avis" -> [{"name", "mention_count",
    "positive_count", "neutral_count", "negative_count", "quote"}]."""
    counts = {topic["name"]: topic["count"] for topic in filter_topics}
    out = []
    for block in root.xpath(f'//*[{_has_class("zone-asa")}]//*[{_has_class("asa-bloc")}]'):
        name = text_of(first(block, f'.//*[{_has_class("asa-title")}]'))
        if not name:
            continue

        def bar(kind):
            gauge = first(block, f'.//*[{_has_class("asa-bar-" + kind)}]/progress')
            return first_int(gauge.get("value") or "") or 0 if gauge is not None else 0

        about = text_of(first(block, f'.//*[{_has_class("asa-content-bloc-infos")}]')) or ""
        written = re.search(r"^(.*?)\s+le\s+([0-9]{1,2}/[0-9]{1,2}/[0-9]{4})$", about)
        quote = text_of(first(block, f'.//*[{_has_class("asa-content-bloc-avis")}]'))
        out.append({
            "name": name,
            "mention_count": counts.get(name, first_int(text_of(first(block, f'.//*[{_has_class("asa-bar-total")}]')))),
            "positive_count": bar("positif"),
            "neutral_count": bar("neutre"),
            "negative_count": bar("negatif"),
            "quote": {"text": quote, "author": written.group(1) if written else (about or None),
                      "date": day_first_date(written.group(2)) if written else None} if quote else None,
        })
    return out


def _opening_hours(root, data):
    """The week's hours -> [{"day", "is_closed", "periods": [{"opens",
    "closes"}]}] from the page's table, else from its ld+json."""
    out = []
    for line in root.xpath(f'//*[@id="zoneHoraires"]//table[{_has_class("liste-horaires-principaux")}]//tr'):
        day = _DAYS.get(_fold(text_of(first(line, ".//th")) or ""))
        if not day:
            continue
        periods = []
        for slot in line.xpath(f'.//*[{_has_class("horaire")}]'):
            ends = [clock(part) for part in (text_of(slot) or "").split("-")]
            if len(ends) == 2 and all(ends):
                periods.append({"opens": ends[0], "closes": ends[1]})
        note = None if periods else text_of(first(line, ".//td"))
        if note and re.search(r"24\s*h\s*/\s*24", note):
            periods, note = [{"opens": "00:00", "closes": "24:00"}], None
        out.append({"day": day, "is_closed": not periods, "periods": periods,
                    "note": note if note and note != "Fermé" else None})
    if out:
        return out
    by_day = {}
    for spec in as_list(data.get("openingHoursSpecification")):
        spec = as_dict(spec)
        days = spec.get("dayOfWeek")
        for name in days if isinstance(days, list) else [days]:
            day = str(name or "").rsplit("/", 1)[-1].lower()
            if day in _LD_DAYS and spec.get("opens") and spec.get("closes"):
                by_day.setdefault(day, []).append({"opens": str(spec["opens"])[:5], "closes": str(spec["closes"])[:5]})
    if not by_day:
        return []
    return [{"day": day, "is_closed": day not in by_day, "periods": by_day.get(day, []), "note": None} for day in _LD_DAYS]


def _list_values(block):
    """The values a labelled block lists: its <li> texts (a logo's alt when it has no text), else its own text."""
    values = []
    for item in block.xpath(".//li"):
        value = text_of(item) or (first(item, ".//img") is not None and text_of(first(item, ".//img").get("alt") or "")) or None
        if value and value not in values:
            values.append(value)
    if values:
        return values
    for node in block.xpath("./div//span | ./div/p | ./ul/span"):
        value = text_of(node)
        if value and value not in values:
            values.append(value)
    return values


def _facts(root):
    """The labelled blocks under the description and in "À propos" ->
    ([{"name", "values"}], payment methods, fees). Payment methods and a
    practitioner's fees are lifted out into fields of their own."""
    facts, payments, fees = [], [], []
    blocks = root.xpath(f'//*[@id="teaser-description"]//*[{_has_class("bloc-infos-teaser")}]/*[starts-with(@class, "bloc-info-")]')
    blocks += root.xpath(f'//*[@id="zoneHoraires"]//*[{_has_class("zone-a-propos")}]/*[starts-with(@class, "zone-info-")]')
    for block in blocks:
        name = text_of(first(block, "./h3 | ./h4"))
        values = _list_values(block)
        if not name or not values:
            continue
        kinds = classes(block)
        if "zone-info-moyen-paiement" in kinds:
            payments = values
        elif "bloc-info-honoraires" in kinds:
            for item in block.xpath(".//li"):
                amount = price(text_of(first(item, f'.//*[{_has_class("prix")}]')) or text_of(item))
                label = text_of(" ".join([item.text or ""] + [child.tail or "" for child in item]))
                fees.append({"name": label, "amount": amount, "currency": "EUR" if amount is not None else None})
        elif {"name": name, "values": values} not in facts:      # a hotel's "Ambiance" stands in both places
            facts.append({"name": name, "values": values})
    return facts, payments, fees


def _offerings(root):
    """"Prestations", "Produits", "Marques" and the other lists of what the
    business offers -> [{"name", "values"}]."""
    out = []
    zone = first(root, f'//*[{_has_class("zone-produits-presta-services-marques")}]')
    if zone is None:
        return out
    for block in zone.xpath(f'.//*[{_has_class("ligne")}]'):
        groups = block.xpath("./div[h3]")
        for group in groups or [block]:
            name = text_of(first(group, "./h3 | ./h2"))
            values = _unique(text_of(item) for item in group.xpath(".//ul/li"))
            if name and values:
                out.append({"name": name, "values": values})
    return out


def _menu(root):
    """A restaurant's "Formules" and "Suggestions du chef" -> {"set_menus":
    [{"name", "price", "currency"}], "dishes": [{"course", "name", "price",
    "currency"}], "source", "source_link"}; None when the page has neither."""
    zone = first(root, '//*[@id="zone-specifique"]')
    if zone is None:
        return None
    set_menus, dishes = [], []
    for line in zone.xpath(f'.//*[{_has_class("formule")}]'):
        name = text_of(first(line, ".//p"))
        amount = price(text_of(first(line, f'.//*[{_has_class("tarif-formule")}]')))
        if name:
            set_menus.append({"name": name.rstrip(" :"), "price": amount, "currency": "EUR" if amount is not None else None})
    course = None
    for node in zone.xpath(f'.//*[{_has_class("zone-info-suggestion")}]//dl/*'):
        if node.tag == "dt":
            course = text_of(node)
            continue
        name = text_of(first(node, f'.//*[{_has_class("description-mets")}]'))
        amount = price(text_of(first(node, f'.//*[{_has_class("tarif-mets")}]')))
        if name:
            dishes.append({"course": course, "name": name, "price": amount, "currency": "EUR" if amount is not None else None})
    if not set_menus and not dishes:
        return None
    partner = first(zone, f'.//a[{_has_class("lien-suggestionchef-lafourchette")}]')
    return {"set_menus": set_menus, "dishes": dishes,
            "source": re.sub(r"^En partenariat avec\s+", "", text_of(partner)) if partner is not None and text_of(partner) else None,
            "source_link": link_of(partner)}


def _legal(root):
    """"Informations financières et juridiques" -> the company record; None when the page has no such block."""
    zone = first(root, '//*[@id="end-zoneB2B"]')
    if zone is None:
        return None
    record = {"siret": None, "siren": None, "naf_code": None, "legal_form": None, "creation_date": None,
              "establishment_type": None, "establishment_headcount": None, "company_headcount": None,
              "other_names": [], "other_details": []}
    for term in zone.xpath(".//dl/dt"):
        definition = term.getnext()
        if definition is None or definition.tag != "dd":
            continue
        label = text_of(term)
        values = [text_of(node) for node in definition.xpath(".//strong")] or [text_of(definition)]
        values = [value for value in values if value]
        key = _LEGAL_KEYS.get(_fold(label or "").replace("’", "'"))
        if not label or not values:
            continue
        if key == "other_names":
            record[key] = values
        elif key == "creation_date":
            record[key] = french_date(values[0]) or values[0]
        elif key in record:
            record[key] = values[0]
        else:
            record["other_details"].append({"name": label, "value": " ; ".join(values)})
    return record


def _legal_notices(root):
    """"Annonces légales de l'entreprise" (BODACC) -> [{"date", "title", "details": [{"name", "value"}], "source"}]."""
    out = []
    for block in root.xpath(f'//*[@id="bloc_annonces"]//*[{_has_class("table-jrdqs-lgls")}]'):
        heading = text_of(first(block, ".//h3")) or ""
        written, _, title = heading.partition(" - ")
        details, section = [], None
        for node in block:
            if node.tag in ("h3", "h4") and node is not first(block, ".//h3"):
                section = text_of(node)
            elif node.tag == "strong":
                value = node.getnext()
                if value is not None and "valeur" in classes(value):
                    details.append({"name": (text_of(node) or "").rstrip(" :"), "value": text_of(value), "section": section})
        out.append({"date": french_date(written) if title else None, "title": title or heading or None, "details": details,
                    "source": text_of(first(block, f'.//*[{_has_class("source")}]'))})
    return out


def _listed_in(root):
    """The directory pages the business is listed on -> [{"name", "link"}]."""
    out = []
    for anchor in root.xpath(f'//*[@id="blocMaillage"]//*[{_has_class("ariane-container")}]//a[{_has_class("ariane-link")}]'):
        name, link = text_of(anchor), absolute(anchor.get("href"))
        if name and link and {"name": name, "link": link} not in out:
            out.append({"name": name, "link": link})
    return out


def _charging_stations(root):
    """"Bornes de recharge à proximité" -> [{"name", "distance_m", "address",
    "speed", "is_open_access", "connectors": [{"name", "count"}], "phone"}]."""
    out = []
    for block in root.xpath(f'//*[@id="zone-borne-electriques"]//details[{_has_class("borne-wrapper")}]'):
        summary = first(block, "./summary")
        place = first(block, f'.//*[{_has_class("borne-content")}]/div')
        address = None
        if place is not None:
            address = text_of(" ".join([place.text or ""] + [child.tail or "" for child in place if child.tag == "i"]))
        distance = text_of(first(block, f'.//*[{_has_class("borne-label-distance")}]')) or ""
        metres = _distance_km(distance.strip("() "))
        access = text_of(first(block, f'.//*[{_has_class("acces-desktop")}]')) or ""
        connectors = []
        for node in block.xpath(f'.//*[{_has_class("borne-connector")}]/span'):
            name = text_of((node.text or "").rsplit(":", 1)[0])
            if name:
                connectors.append({"name": name, "count": first_int(text_of(first(node, ".//strong")))})
        out.append({
            "name": text_of(first(block, f'.//*[{_has_class("borne-label-title")}]')),
            "distance_m": int(round(metres * 1000)) if metres is not None else None,
            "address": address,
            "speed": summary.get("title") if summary is not None else None,
            "is_open_access": True if "Oui" in access else False if "Non" in access else None,
            "connectors": connectors,
            "phone": text_of(first(block, f'.//*[{_has_class("borne-tel")}]//a')),
        })
    return [row for row in out if row["name"]]


# ---- suggestions ---------------------------------------------------------------------

def _position(value):
    """'45.767182,4.833307' -> (45.767182, 4.833307); (None, None) for anything else."""
    parts = str(value or "").split(",")
    if len(parts) != 2:
        return None, None
    return num(parts[0]), num(parts[1])


def parse_business_suggestions(payload):
    """The "what or who" box -> {"keywords": [...], "businesses": [{"name",
    "category", "address", "latitude", "longitude", "phones", "thumbnail"}]}.
    The site gives a suggested business no id: its phone is the way to it
    (a search for the number is its reverse lookup)."""
    keywords, businesses = [], []
    for hit in as_list(as_dict(payload).get("hits")):
        hit = as_dict(hit)
        label = clean(g(hit, "label", "value"))
        if not label:
            continue
        if hit.get("type") == "ETAB":
            latitude, longitude = _position(hit.get("latLng"))
            businesses.append({
                "name": label,
                "category": clean(g(hit, "activity", "value")),
                "address": clean(g(hit, "address", "label")),
                "latitude": latitude,
                "longitude": longitude,
                "phones": [clean(number) for number in as_list(hit.get("nums")) if clean(number)],
                "thumbnail": clean(hit.get("thumbnail")),
            })
        elif label not in keywords:
            keywords.append(label)
    return {"keywords": keywords, "businesses": businesses}


def parse_location_suggestions(payload):
    """The "where" box -> [{"id", "name", "slug", "type", "department_code", "latitude", "longitude"}]."""
    out = []
    for hit in as_list(as_dict(payload).get("hits")):
        hit = as_dict(hit)
        name = clean(g(hit, "label", "value"))
        if not name:
            continue
        latitude, longitude = _position(hit.get("latLng"))
        out.append({
            "id": clean(hit.get("id")),
            "name": name,
            "slug": clean(hit.get("slug")),
            "type": clean(hit.get("type")),
            "department_code": clean(g(hit, "referentiel", "zipCode")),
            "latitude": latitude,
            "longitude": longitude,
        })
    return out


def parse_category_suggestions(payload):
    """The activity list -> [{"id", "name", "code"}] (id = the site's AN8 code, code = its AN9 code)."""
    out = []
    for hit in as_list(as_dict(payload).get("hits")):
        hit = as_dict(hit)
        name = clean(hit.get("libelle")) or clean(g(hit, "label", "value"))
        if name:
            out.append({"id": clean(hit.get("code_AN8")) or clean(hit.get("id")), "name": name, "code": clean(hit.get("code_AN9"))})
    return out
