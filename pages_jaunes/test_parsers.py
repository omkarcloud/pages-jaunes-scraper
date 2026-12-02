"""Offline tests for the PagesJaunes parsers, reference resolvers and value helpers.

Fixtures: pages_jaunes/fixtures/ (captured 2026-12-02 through fetch.py; the
"no answer", error and challenge pages and the two results pages with
stations, closed businesses and a service area on 2026-11-28).
"""
import gzip
import json
from pathlib import Path

import pytest

from pages_jaunes import parsers, refs

FIXTURES = Path(__file__).parent / "fixtures"


def raw(name):
    path = FIXTURES / name
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return handle.read()
    return path.read_text(encoding="utf-8")


def results(name, with_map=True):
    parsed = parsers.parse_results(raw(f"results_{name}.html.gz"))
    if with_map:
        parsers.merge_map(parsed["rows"], parsers.parse_map(raw(f"results_{name}_map.xml.gz")))
    return parsed


def business(name):
    return parsers.parse_business(raw(f"business_{name}.html.gz"))


# ---- value helpers -------------------------------------------------------------------

def test_french_number_reads_spaced_thousands_and_decimal_commas():
    assert parsers.french_number("2 475") == 2475 and parsers.french_number("16 046") == 16046
    assert parsers.french_number("4,8") == 4.8 and parsers.french_number("5") == 5
    assert parsers.french_number("avis") is None and parsers.french_number(None) is None


def test_price_reads_euros_however_the_site_writes_them():
    assert parsers.price("98 €") == 98 and parsers.price("80.0 €") == 80 and parsers.price("28,00€") == 28
    assert parsers.price("12,50 €") == 12.5 and parsers.price("sur devis") is None and parsers.price(None) is None


def test_clock_turns_french_hours_into_iso_clock_times():
    assert parsers.clock("12h00") == "12:00" and parsers.clock(" 9h ") == "09:00" and parsers.clock("19h45") == "19:45"
    assert parsers.clock("Fermé") is None and parsers.clock("99h00") is None


def test_split_address_cuts_at_the_postcode():
    assert parsers.split_address("12 rue Royale 69001 Lyon") == {
        "address": "12 rue Royale 69001 Lyon", "street": "12 rue Royale", "postal_code": "69001", "city": "Lyon"}
    assert parsers.split_address("42 quai Jean Charles Rey 98000 Principauté de Monaco")["city"] == "Principauté de Monaco"
    assert parsers.split_address("lieu-dit Sauzee")["postal_code"] is None
    assert parsers.split_address(None) == {"address": None, "street": None, "postal_code": None, "city": None}


def test_pjlb_decodes_the_hidden_link():
    node = parsers.tree('<a data-pjlb=\'{"url":"L3Byb3MvMDQzODc2NzIjem9uZUhvcmFpcmVz","ucod":"b64u8"}\' href="#">x</a>')
    assert parsers.pjlb(node) == "/pros/04387672#zoneHoraires"
    assert parsers.link_of(node) == "https://www.pagesjaunes.fr/pros/04387672#zoneHoraires"
    assert parsers.pjlb(parsers.tree("<a href='#'>x</a>")) is None
    script = parsers.tree('<a data-pjlb=\'{"url":"amF2YXNjcmlwdDo=","ucod":"b64u8"}\' href="#">x</a>')
    assert parsers.link_of(script) is None                     # "javascript:" leads nowhere


def test_own_website_prefers_the_host_that_carries_the_name():
    sites = ["https://fr.gaultmillau.com/fr/restaurant/la-mere-brazier-restaurant", "http://www.lamerebrazier.fr/?x=1"]
    assert parsers.own_website("La Mère Brazier", sites) == sites[1]
    assert parsers.own_website("Chez Paul", sites) == sites[0]          # no host matches: the first one listed
    assert parsers.own_website("La Mère Brazier", []) is None


# ---- results pages -------------------------------------------------------------------

def test_results_page_totals_paging_and_links():
    parsed = results("plombier_paris")
    assert parsed["heading"] == "Plombier à Paris" and parsed["sort"] == "PERTINENCE-ASC"
    assert parsed["page"] == 1 and parsed["total_pages"] == 24 and parsed["total_count"] == 480
    assert len(parsed["rows"]) == 20 and len({row["id"] for row in parsed["rows"]}) == 20
    assert parsed["next_query"].startswith("quoiqui=plombier&ou=Paris&") and parsed["next_query"].endswith("&page=2")
    assert "contexte=" in parsed["next_query"] and "contexte=" in parsed["map_query"]
    assert parsed["map_query"].endswith("&carte=1") and "univers=pagesjaunes" in parsed["map_query"]


def test_results_row_fields():
    row = results("plombier_paris")["rows"][0]
    assert row["id"] == "64770852" and row["name"] == "Gustave Express"
    assert row["link"] == "https://www.pagesjaunes.fr/pros/64770852"
    assert row["categories"] == ["plombiers", "dépannage plomberie"]
    assert row["location"] == {"address": "61 rue Lyon 75012 Paris", "street": "61 rue Lyon", "postal_code": "75012",
                               "city": "Paris", "latitude": 48.85056, "longitude": 2.37013, "service_area": None,
                               "distance_km": None}
    assert row["phone"] == "06 26 29 94 51" and row["phones"] == ["06 26 29 94 51"]
    assert row["rating"] == 5.0 and row["review_count"] == 6
    assert row["partner_rating"] == {"source": "Google", "rating": 5.0, "review_count": 7}
    assert row["review_highlight"]["review_id"] == "6a673b3b180dd75f3319374e"
    assert row["open_status"] == "24h/24" and row["photo_count"] == 16
    assert row["is_premium_listing"] is True and row["is_sponsored"] is True and row["is_owner_edited"] is True
    assert "plombier 24/24" in row["tags"] and row["description"].startswith("Pour une intervention")
    assert row["thumbnail"].startswith("https://www.pagesjaunes.fr/media/")


def test_every_results_row_gets_its_phone_and_coordinates_from_the_map_call():
    for name in ("plombier_paris", "plombier_paris_page_2", "medecin_lyon", "hotel_nice_by_rating",
                 "category_lyon_restaurants", "restaurant_lyon", "restaurant_lyon_filter_japonais"):
        rows = results(name)["rows"]
        assert len(rows) == 20
        assert all(row["location"]["latitude"] and row["location"]["longitude"] for row in rows), name
        assert all(row["phone"] and row["phone"] == row["phones"][0] for row in rows), name
        assert all(row["location"]["postal_code"] and row["location"]["city"] for row in rows), name


def test_results_without_the_map_call_keep_the_keys_empty():
    row = results("plombier_paris", with_map=False)["rows"][0]
    assert row["phone"] is None and row["phones"] == [] and row["location"]["latitude"] is None
    assert row["categories"] == ["plombiers"] and row["open_status"] is None


def test_results_page_two_is_another_page():
    first, second = results("plombier_paris"), results("plombier_paris_page_2")
    assert second["page"] == 2 and "&page=3&" in second["next_query"] and "contexte=" in second["next_query"]
    assert not {row["id"] for row in first["rows"]} & {row["id"] for row in second["rows"]}


def test_results_rows_carry_websites_news_and_actions():
    rows = results("plombier_paris")["rows"] + results("plombier_paris_page_2")["rows"]
    websites = [row["website"] for row in rows if row["website"]]
    assert websites and all(site.startswith("http") and "pagesjaunes.fr" not in site for site in websites)
    assert any(row["news"] and row["news"][0]["type"] in ("event", "news", "promotion") for row in rows)
    actions = [action for row in rows for action in row["actions"]]
    assert actions and all(action["name"] and action["link"].startswith("http") for action in actions)
    assert any("super pro" in row["badges"] for row in rows)


def test_results_of_a_health_search():
    parsed = results("medecin_lyon")
    assert parsed["heading"] == "Médecin généraliste à Lyon" and parsed["total_pages"] == 52
    assert parsed["rows"][0]["name"] == "Denis Gaisnon" and parsed["rows"][0]["categories"] == ["Médecin généraliste"]
    assert any(row["has_online_booking"] for row in parsed["rows"])
    assert [chip["name"] for chip in parsed["filters"]][:2] == ["SOS médecin", "Prendre rendez-vous"]


def test_results_of_a_name_search_and_a_phone_lookup_are_one_page():
    by_name = results("name_atie_bat")
    assert by_name["total_count"] == 3 and by_name["total_pages"] == 1 and by_name["next_query"] is None
    assert by_name["sort"] is None and by_name["filters"] == [] and by_name["map_query"]
    by_phone = results("phone_0143553428")
    assert by_phone["heading"] == "0143553428" and [row["id"] for row in by_phone["rows"]] == ["58129129"]
    assert by_phone["rows"][0]["phone"] == "01 43 55 34 28"


def test_results_sorted_and_of_a_category_page():
    by_rating = results("hotel_nice_by_rating")
    assert by_rating["sort"] == "NOTE_GLOBALE-DESC" and "tri=NOTE_GLOBALE-DESC" in by_rating["next_query"]
    assert any(row["closure_note"] for row in by_rating["rows"])
    category = results("category_lyon_restaurants")
    assert category["heading"] == "Restaurants à Lyon (69)" and category["total_count"] > 2000
    assert category["next_query"].startswith("quoiqui=restaurants&ou=lyon-69&")


def test_filter_chips_and_what_was_chosen():
    plain = results("restaurant_lyon")
    names = [chip["name"] for chip in plain["filters"]]
    assert names[:3] == ["Réserver une table", "Manger maintenant", "Un type de cuisine"] and len(names) == 8
    assert plain["applied_filters"] == [] and all(chip["token"] and not chip["is_selected"] for chip in plain["filters"])
    opened = results("restaurant_lyon_filter_cuisine", with_map=False)
    assert opened["applied_filters"] == ["Un type de cuisine"]
    asked = [chip for chip in opened["filters"] if chip["question"]]
    assert asked[0]["question"] == "Quel type de cuisine ?" and "Japonais" in [chip["name"] for chip in asked]
    assert [chip["name"] for chip in opened["filters"] if chip["is_selected"]] == ["Un type de cuisine"]
    chosen = results("restaurant_lyon_filter_japonais")
    assert chosen["applied_filters"] == ["Un type de cuisine", "Japonais"]
    assert chosen["total_count"] == 191 and chosen["total_pages"] == 10 and chosen["heading"] == "Restaurant à Lyon"
    assert "pq=" in chosen["next_query"] and "pq=" in chosen["map_query"]


def test_rows_of_stations_closed_businesses_and_businesses_from_elsewhere():
    stores = results("carrefour_marseille_by_rating", with_map=False)["rows"]
    station = next(row for row in stores if row["fuel_prices"])
    assert station["fuel_prices"][0] == {"name": "Gazole", "price": 2.099, "currency": "EUR", "updated_date": "2026-12-01"}
    closed = next(row for row in stores if row["closure_note"])
    assert closed["closure_note"] == "Fermé définitivement" and closed["is_permanently_closed"] is True
    plumbers = results("plombier_75011", with_map=False)["rows"]
    visiting = next(row for row in plumbers if row["location"]["service_area"])
    assert visiting["location"]["service_area"] == "Paris 11" and visiting["location"]["distance_km"] == 8.1
    assert {"event", "news"} <= {item["type"] for row in plumbers for item in row["news"]}
    assert all(row["fuel_prices"] == [] and row["closure_note"] is None for row in plumbers)


@pytest.mark.parametrize("name", ["no_result", "unknown_place", "no_place", "past_end"])
def test_a_no_answer_page_has_no_rows(name):
    parsed = parsers.parse_results(raw(f"results_{name}.html.gz"))
    assert parsed["rows"] == [] and parsed["total_pages"] == 0 and parsed["next_query"] is None


def test_map_answer_alone():
    on_map = parsers.parse_map(raw("results_plombier_paris_map.xml.gz"))
    assert len(on_map) == 20
    assert on_map["02436878"]["phones"] == ["01 43 58 40 00", "01 43 58 20 50", "06 61 98 40 00"]
    assert on_map["02436878"]["rating"] == 4.2 and on_map["02436878"]["review_count"] == 17
    assert on_map["64770852"]["latitude"] == 48.85056 and on_map["64770852"]["open_status"] == "24h/24"
    assert parsers.parse_map("") == {} and parsers.parse_map("<changes></changes>") == {}


def test_a_category_with_a_comma_in_its_name_survives_the_map_merge():
    row = results("carrefour_marseille_by_rating", with_map=False)["rows"][0]
    assert row["categories"] == ["supermarchés, hypermarchés"]
    on_map = parsers.parse_map('<changes><update id="list-bi"><![CDATA[<div id="bi-0" class="teaser bloc bi-%s">'
                               '<span class="activite">supermarchés, hypermarchés, stations-service</span></div>]]></update>'
                               '</changes>' % row["id"])
    assert parsers.merge_map([row], on_map)[0]["categories"] == ["supermarchés, hypermarchés", "stations-service"]


# ---- business pages ------------------------------------------------------------------

def test_business_restaurant():
    record = business("51500742_restaurant")
    assert record["id"] == "51500742" and record["name"] == "La Mère Brazier"
    assert record["link"] == "https://www.pagesjaunes.fr/pros/51500742"
    assert record["categories"] == ["Restaurants gastronomiques", "Restaurants"] and record["badges"] == ["meilleures notes"]
    assert record["location"] == {"address": "12 rue Royale 69001 Lyon", "street": "12 rue Royale", "postal_code": "69001",
                                  "city": "Lyon", "country": "FR", "latitude": 45.771441, "longitude": 4.837213}
    assert record["phone"] == "04 78 23 17 20" and record["phone_international"] == "+33 4 78 23 17 20"
    assert record["phones"] == [{"type": "Téléphone", "number": "04 78 23 17 20"}]
    assert record["website"] == "http://www.lamerebrazier.fr/?utm_id=mybusinessorganic" and len(record["websites"]) == 2
    assert {"network": "instagram", "link": "https://www.instagram.com/lamerebrazier/"} in record["social"]
    assert record["actions"] == [{"name": "Réserver", "link": "https://ib.guestonline.fr/instabook/bookings/32qPtue"}]
    assert record["rating"] == 5.0 and record["review_count"] == 8
    assert record["rating_distribution"][0] == {"stars": 5, "count": 8} and len(record["rating_distribution"]) == 5
    assert [row["source"] for row in record["partner_ratings"]] == ["Facebook", "TheFork"]
    assert record["partner_ratings"][1]["rating"] == 4.8 and record["partner_ratings"][1]["review_count"] == 134
    assert record["listed_review_count"] == 18
    assert record["listed_reviews_by_rating"] == [{"stars": 5, "count": 17}, {"stars": 4, "count": 1}]
    assert record["payment_methods"] == ["CB", "Mastercard", "American Express", "Visa", "Chèque", "Espèces"]
    assert "\n" in record["description"] and record["description"].startswith("L’établissement de la Mère Brazier")
    assert record["photo_count"] == 5 and len(record["photos"]) == 5 and record["logo"].endswith(".jpg")
    assert record["updated_date"] == "2026-11-24" and record["is_owner_edited"] is True


def test_business_hours():
    hours = business("51500742_restaurant")["opening_hours"]
    assert [day["day"] for day in hours] == ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    assert hours[0] == {"day": "monday", "is_closed": False, "note": None,
                        "periods": [{"opens": "12:00", "closes": "13:15"}, {"opens": "19:45", "closes": "21:15"}]}
    assert hours[5]["is_closed"] is True and hours[5]["periods"] == []
    doctor = business("04384057_doctor")
    assert doctor["hours_updated_date"] == "2026-11-06" and doctor["opening_hours"][0]["periods"][0]["opens"] == "08:00"


def test_business_menu_and_review_topics():
    record = business("51500742_restaurant")
    menu = record["menu"]
    assert menu["set_menus"][0] == {"name": "Menu du déjeuner (entrée, plat, dessert)", "price": 98, "currency": "EUR"}
    assert len(menu["dishes"]) == 9 and menu["dishes"][0]["course"] == "Entrée" and menu["dishes"][-1]["price"] == 30
    assert menu["source"] == "TheFork" and menu["source_link"].startswith("https://thefork.fr/")
    topics = record["review_topics"]
    assert [topic["name"] for topic in topics] == ["Recommande", "Qualité de la cuisine", "Ambiance, cadre",
                                                  "Accueil, Qualité du service"]
    assert topics[2] == {"name": "Ambiance, cadre", "mention_count": 5, "positive_count": 4, "neutral_count": 1,
                         "negative_count": 0,
                         "quote": {"text": "Établissement superbe.", "author": "Patrick M", "date": "2026-11-18"}}
    assert record["review_filters"]["topics"][1] == {"name": "Qualité de la cuisine", "token": "QUALITE CUISINE", "count": 10}
    assert business("58129129_plumber")["menu"] is None


def test_business_legal_block():
    legal = business("51500742_restaurant")["legal"]
    assert legal == {"siret": "34282175800022", "siren": "342821758", "naf_code": "5610A",
                     "legal_form": "SAS, société par actions simplifiée", "creation_date": "1987-09-26",
                     "establishment_type": "Siège", "establishment_headcount": "20 à 49 salariés",
                     "company_headcount": "20 à 49 salariés", "other_names": ["MATHIEU VIANNAY LA MERE BRAZIER"],
                     "other_details": []}
    store = business("05998212_store")
    assert store["legal"]["establishment_type"] == "Etablissement secondaire"
    assert store["legal_notices"][0]["date"] == "2025-11-06" and store["legal_notices"][0]["source"].startswith("BODACC")


def test_business_plumber_offerings_and_facts():
    record = business("58129129_plumber")
    by_name = {group["name"]: group["values"] for group in record["offerings"]}
    assert set(by_name) == {"Prestations", "Produits", "Marques"} and len(by_name["Prestations"]) == 70
    assert "GROHE" in by_name["Marques"] and "wc" in by_name["Produits"]
    assert record["facts"] == [{"name": "Clientèle", "values": ["professionnels", "particuliers"]}]
    assert record["categories"][0] == "Plombiers" and len(record["categories"]) == 6
    assert record["partner_ratings"] == [{"source": "Google", "rating": 4.8, "review_count": 105,
                                          "link": "https://maps.google.com/maps?cid=8801431733224198267"}]
    assert len(record["listed_in"]) == 9 and record["listed_in"][0]["link"].startswith("https://www.pagesjaunes.fr/")


def test_business_doctor_fees_and_hotel_facts():
    doctor = business("04384057_doctor")
    assert doctor["fees"] == [{"name": None, "amount": 28, "currency": "EUR"}]
    assert doctor["payment_methods"] == ["Espèces", "Chèque"] and doctor["website"] is None
    hotel = business("03255177_hotel")
    assert hotel["facts"][0] == {"name": "Catégorie de l'hôtel", "values": ["hôtel 5 étoiles"]}
    assert [fact["name"] for fact in hotel["facts"]].count("Ambiance") == 1           # it stands twice on the page
    assert {"name": "Nombre de chambres", "values": ["128"]} in hotel["facts"]
    assert hotel["rating"] is None and hotel["reviews"] == [] and hotel["review_filters"]["total"] is None
    assert hotel["website"] == "http://www.spa-splendid.com" and len(hotel["partner_ratings"]) == 3
    station = hotel["nearby_charging_stations"][0]
    assert station["distance_m"] == 68 and station["is_open_access"] is False
    assert station["connectors"][0] == {"name": "Type 2 (22.08kW)", "count": 4}


def test_business_sparse_page_keeps_every_key():
    sparse, full = business("55953313_sparse"), business("51500742_restaurant")
    assert set(sparse) == set(full)
    assert sparse["description"] is None and sparse["website"] is None and sparse["websites"] == []
    assert sparse["rating"] is None and sparse["review_count"] == 1 and sparse["payment_methods"] == []
    assert sparse["offerings"] == [] and sparse["menu"] is None and sparse["photos"] == [] and sparse["logo"] is None
    assert sparse["legal"]["siret"] == "80950831000012" and len(sparse["legal_notices"]) == 3
    assert sparse["legal_notices"][0]["details"][-2] == {"name": "Date de clôture des comptes", "value": "31 décembre 2024",
                                                        "section": "Comptes annuels et rapports"}


def test_business_not_found_page_parses_to_an_empty_record():
    record = parsers.parse_business(raw("business_not_found.html.gz"), "99999999")
    assert record["name"] is None and record["reviews"] == [] and record["legal"] is None


def test_business_page_reviews_are_the_first_page_of_the_review_call():
    on_page = business("58129129_plumber")["reviews"]
    from_call = parsers.parse_reviews(raw("reviews_58129129.xml.gz"))["reviews"]
    assert len(on_page) == 20 and [review["id"] for review in on_page] == [review["id"] for review in from_call]


# ---- reviews -------------------------------------------------------------------------

def test_review_fields():
    answer = parsers.parse_reviews(raw("reviews_58129129.xml.gz"))
    assert answer["remaining"] == 17 and answer["total"] == 37 and len(answer["reviews"]) == 20
    titled = next(review for review in answer["reviews"] if review["id"] == "60da0b0ed8803130f9536677")
    assert titled == {
        "id": "60da0b0ed8803130f9536677", "title": "Super service serrurerie",
        "text": "Très réactif et intervention rapide\nUn personnel engagé et généreux.\nJe vous conseille fortement",
        "rating": 5.0, "date": "2021-06-28", "experience_date": "2021-06-28", "is_experience_proven": False,
        "category": "Plombiers", "positive_points": None, "negative_points": None, "criteria": [], "likes_count": 2,
        "source": "PagesJaunes", "source_link": None, "author": {"name": "seko", "profile_link": None},
        "owner_reply": {"text": "Merci pour votre note, notre but est de pouvoir satisfaire nos clients😉",
                        "date": "2021-06-28"},
    }
    first = answer["reviews"][0]
    assert first["author"]["profile_link"].startswith("https://www.pagesjaunes.fr/utilisateur/profil-public/")
    with_points = [review for review in answer["reviews"] if review["positive_points"]]
    assert with_points and with_points[0]["criteria"][0] == {"name": "Accueil/service", "rating": 5}
    older = parsers.parse_reviews(raw("reviews_58129129_offset_20.xml.gz"))["reviews"]
    assert len([review for review in older if review["negative_points"]]) == 2


def test_reviews_of_a_partner_and_a_review_without_text():
    answer = parsers.parse_reviews(raw("reviews_51500742.xml.gz"))
    first = answer["reviews"][0]
    assert first["source"] == "TheFork" and first["source_link"] is None      # the call leaves the partner's link out
    on_page = business("51500742_restaurant")["reviews"][0]
    assert on_page["id"] == first["id"] and on_page["source_link"].startswith("https://thefork.fr/")
    assert first["is_experience_proven"] is True and first["date"] == "2026-11-18" and first["author"]["name"] == "Patrick M"
    assert answer["remaining"] is None and len(answer["reviews"]) == 18
    doctor = business("04384057_doctor")["reviews"]
    assert doctor[0]["text"] is None and doctor[0]["rating"] == 5.0          # "Avis déposé sans commentaire"


def test_reviews_filtered_sorted_and_paged():
    assert [review["rating"] for review in parsers.parse_reviews(raw("reviews_51500742_rating_4.xml"))["reviews"]] == [4.0]
    assert len(parsers.parse_reviews(raw("reviews_51500742_topic_cuisine.xml.gz"))["reviews"]) == 10
    second = parsers.parse_reviews(raw("reviews_58129129_offset_20.xml.gz"))
    assert len(second["reviews"]) == 17 and second["remaining"] is None
    first = parsers.parse_reviews(raw("reviews_58129129.xml.gz"))
    assert not {review["id"] for review in first["reviews"]} & {review["id"] for review in second["reviews"]}
    by_rating = parsers.parse_reviews(raw("reviews_58129129_by_rating.xml.gz"))["reviews"]
    assert [review["id"] for review in by_rating] != [review["id"] for review in first["reviews"]]


@pytest.mark.parametrize("name", ["reviews_none_03255177.xml", "reviews_past_end_58129129.xml",
                                  "reviews_unknown_topic_58129129.xml"])
def test_reviews_answers_without_a_review(name):
    assert parsers.parse_reviews(raw(name))["reviews"] == []


# ---- suggestions ---------------------------------------------------------------------

def test_business_suggestions():
    parsed = parsers.parse_business_suggestions(json.loads(raw("suggestions_what_plomb.json")))
    assert parsed["keywords"][:2] == ["plombiers", "plombier chauffagiste"]
    assert parsed["businesses"][0] == {
        "name": "LM Plomberie", "category": "plombiers", "address": "66 rue Borde 13008 Marseille",
        "latitude": 43.279235, "longitude": 5.392518, "phones": ["0766883226"],
        "thumbnail": parsed["businesses"][0]["thumbnail"]}
    assert parsers.parse_business_suggestions(json.loads(raw("suggestions_what_none.json"))) == {"keywords": [], "businesses": []}
    assert parsers.parse_business_suggestions(None) == {"keywords": [], "businesses": []}


def test_location_and_category_suggestions():
    places = parsers.parse_location_suggestions(json.loads(raw("suggestions_where_saint.json")))
    assert len(places) == 10 and places[0]["name"] == "Saint Etienne (42000)" and places[0]["slug"] == "saint-etienne-42"
    assert places[0]["id"] == "L04221800" and places[0]["type"] == "localite" and places[0]["latitude"] == 45.439654
    assert parsers.parse_location_suggestions(json.loads(raw("suggestions_where_none.json"))) == []
    categories = parsers.parse_category_suggestions(json.loads(raw("suggestions_activity_plomb.json")))
    assert categories[0] == {"id": "629620", "name": "plombiers", "code": "30208000"} and len(categories) == 3
    assert parsers.parse_category_suggestions(json.loads(raw("suggestions_activity_none.json"))) == []


# ---- reference resolvers -------------------------------------------------------------

def test_resolve_business_accepts_an_id_and_every_link_form():
    for value in ("58129129", " 58129129 ", "https://www.pagesjaunes.fr/pros/58129129",
                  "https://www.pagesjaunes.fr/pros/58129129#zoneHoraires", "www.pagesjaunes.fr/pros/58129129?id_avis=1",
                  "https://www.pagesjaunes.fr/pros/detail?code_etablissement=58129129",
                  "https://www.pagesjaunes.fr/carte/58129129?code_localite=L07505600"):
        assert refs.resolve_business(value) == "58129129", value
    assert refs.resolve_business("4387672") == "04387672"              # the leading zero a spreadsheet dropped
    for value in ("abc", "123", "123456789", "https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants",
                  "https://example.com/pros/58129129", ""):
        with pytest.raises(ValueError):
            refs.resolve_business(value)


def test_phone_query_rewrites_a_number_into_the_form_the_site_reads():
    for value in ("0143553428", "01 43 55 34 28", "01.43.55.34.28", "+33 1 43 55 34 28", "+33143553428",
                  "0033 1 43 55 34 28", "+33 (0)1 43 55 34 28"):
        assert refs.phone_query(value) == "0143553428", value
    assert refs.phone_query("plombier") is None and refs.phone_query("75011") is None and refs.phone_query("3938") is None


def test_resolve_query_reads_text_phones_and_links():
    assert refs.resolve_query("plombier") == {"what": "plombier"}
    assert refs.resolve_query("+33 1 43 55 34 28") == {"what": "0143553428", "is_phone": True}
    assert refs.resolve_query("https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui=m%C3%A9decin&ou=Lyon&page=3") == {
        "what": "médecin", "where": "Lyon"}
    assert refs.resolve_query("https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui=0143553428") == {
        "what": "0143553428", "is_phone": True}
    assert refs.resolve_query("https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants") == {"path": "/annuaire/lyon-69/restaurants"}
    assert refs.resolve_query("www.pagesjaunes.fr/annuaire/departement/rhone-69/restaurants/") == {
        "path": "/annuaire/departement/rhone-69/restaurants"}
    assert refs.resolve_query("https://www.pagesjaunes.fr/annuaire/region/bretagne/plombiers") == {
        "path": "/annuaire/region/bretagne/plombiers"}
    for value in ("https://example.com/annuaire/lyon-69/restaurants", "https://www.pagesjaunes.fr/pros/58129129",
                  "https://www.pagesjaunes.fr/annuaire/chercherlespros?ou=Lyon", "", "x" * 201,
                  "https://www.pagesjaunes.fr/annuaire/departement/rhone-69",      # a department's index: no activity
                  "https://www.pagesjaunes.fr/annuaire/region/bretagne", "https://www.pagesjaunes.fr/annuaire/lyon-69"):
        with pytest.raises(ValueError):
            refs.resolve_query(value)


def test_folded_compares_labels_without_accents_or_case():
    assert refs.folded("Qualité de la cuisine") == refs.folded("qualite  de la CUISINE")
    assert refs.folded("Une urgence ! Ca fuit, c'est bouché !") == "une urgence ca fuit c est bouche"
