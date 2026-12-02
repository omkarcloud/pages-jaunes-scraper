"""Offline tests for the PagesJaunes transport: how an answer is classified,
what each call sends, and the exit ladder. No network: the session is a fake."""
import gzip
from pathlib import Path

import pytest

import config
from pages_jaunes import fetch
from scraper_utils.testing import hosted_only

FIXTURES = Path(__file__).parent / "fixtures"


def raw(name):
    path = FIXTURES / name
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return handle.read()
    return path.read_text(encoding="utf-8")


class Answer:
    def __init__(self, status, text="", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}


class Session:
    """Answers each request from a queue of Answers (the last one repeats) and records what was sent."""

    def __init__(self, answers, step=0):
        self.answers, self.sent, self._pages_jaunes_step, self.closed = list(answers), [], step, False

    def _next(self, method, url, headers, **kwargs):
        self.sent.append((method, url, dict(headers or {})))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def get(self, url, headers=None, **kwargs):
        return self._next("GET", url, headers, **kwargs)

    def post(self, url, headers=None, **kwargs):
        return self._next("POST", url, headers, **kwargs)

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    fetch.reset_ladder()
    fetch._local.session = None
    yield
    fetch.reset_ladder()
    fetch._local.session = None


def serve(monkeypatch, *answers):
    """Every session the module builds is one fake that serves `answers`; returns the list of sessions built."""
    built = []

    def build(step):
        session = Session(answers if not built else answers[len(built[0].sent):] or answers[-1:], step)
        built.append(session)
        return session

    monkeypatch.setattr(fetch, "_build_session", build)
    return built


# ---- classify ------------------------------------------------------------------------

def test_classify_tells_the_sites_answers_apart():
    assert fetch.classify(200, {}, raw("results_plombier_paris.html.gz"), "x") == "ok"
    assert fetch.classify(200, {}, raw("results_no_place.html.gz"), "x") == "empty"          # "Oups…" with HTTP 200
    assert fetch.classify(404, {}, raw("results_no_result.html.gz"), "x") == "missing"
    assert fetch.classify(404, {}, raw("business_not_found.html.gz"), "x") == "missing"
    assert fetch.classify(200, {}, '{"nbHits":0,"hits":[]}', "x") == "ok"
    with pytest.raises(fetch.PagesJaunesBadRequest):
        fetch.classify(200, {}, raw("page_problem.html"), "x")                               # "Problème technique"
    with pytest.raises(fetch.PagesJaunesBlocked):
        fetch.classify(403, {"cf-mitigated": "challenge"}, raw("page_challenge.html"), "x")
    with pytest.raises(fetch.PagesJaunesBlocked):
        fetch.classify(429, {}, "", "x")
    with pytest.raises(fetch.PagesJaunesUpstreamError):
        fetch.classify(503, {}, "<html></html>", "x")


def test_titles_and_headings_of_the_sites_pages():
    assert fetch.page_title(raw("results_unknown_place.html.gz")) == fetch.TITLE_UNKNOWN_PLACE
    assert fetch.page_title(raw("results_no_place.html.gz")) == fetch.TITLE_UNKNOWN_PLACE
    assert fetch.page_title(raw("results_no_result.html.gz")).startswith("Aucun résultat pour la recherche")
    assert fetch.page_title(raw("results_past_end.html.gz")).startswith("Résultats : Restaurant à Lyon")
    assert fetch.first_heading(raw("page_problem.html")) == fetch.HEADING_ERROR
    assert fetch.first_heading(raw("results_no_result.html.gz")).startswith(fetch.HEADING_EMPTY)
    assert fetch.first_heading(raw("page_challenge.html")) == "Sécurité"
    assert fetch.first_heading("") == "" and fetch.page_title("") == ""


# ---- what each call sends ------------------------------------------------------------

def test_search_query_is_written_like_the_sites_own_links():
    assert fetch.search_query("médecin généraliste", "Lyon") == "quoiqui=m%C3%A9decin%20g%C3%A9n%C3%A9raliste&ou=Lyon"
    assert fetch.search_query("0143553428") == "quoiqui=0143553428"
    assert fetch.search_query("hotel", "Nice", tri="NOTE_GLOBALE-DESC") == "quoiqui=hotel&ou=Nice&tri=NOTE_GLOBALE-DESC"
    assert fetch.search_query("restaurant", "Lyon", pq="abc%2Bd/e%3D") == "pq=abc%2Bd/e%3D&quoiqui=restaurant&ou=Lyon"
    assert fetch.reviews_query(20, "date_publication", note=4, topic="QUALITE CUISINE") == (
        "offset=20&limit=20&avis%5Bnote%5D=4&avis%5Bqualite_asa%5D=QUALITE%20CUISINE&avis%5Btri%5D=date_publication")


def test_a_results_page_is_asked_like_a_page_load(monkeypatch):
    built = serve(monkeypatch, Answer(200, raw("results_plombier_paris.html.gz")))
    assert 'id="bi-' in fetch.fetch_results("quoiqui=plombier&ou=Paris")
    method, url, headers = built[0].sent[0]
    assert (method, url) == ("GET", "https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui=plombier&ou=Paris")
    assert headers == {"priority": "u=0, i", "upgrade-insecure-requests": "1"}
    fetch.fetch_results(path="/annuaire/lyon-69/restaurants?tri=DISTANCE-ASC")
    assert built[0].sent[1][1] == "https://www.pagesjaunes.fr/annuaire/lyon-69/restaurants?tri=DISTANCE-ASC"


def test_the_data_calls_send_what_the_sites_script_sends(monkeypatch):
    built = serve(monkeypatch, Answer(200, "<changes></changes>"))
    fetch.fetch_map("quoiqui=plombier&ou=Paris&contexte=T%3D&carte=1")
    method, url, headers = built[0].sent[0]
    assert (method, url) == ("POST", "https://www.pagesjaunes.fr/carte/ajax/search_elements?quoiqui=plombier&ou=Paris&contexte=T%3D&carte=1")
    assert headers["x-requested-with"] == "XMLHttpRequest" and headers["origin"] == "https://www.pagesjaunes.fr"
    assert headers["referer"] == "https://www.pagesjaunes.fr/carte/recherche?quoiqui=plombier&ou=Paris&contexte=T%3D&carte=1"
    assert headers["priority"] == "u=1, i" and headers["accept"].startswith("application/xml")
    fetch.fetch_reviews("58129129", 20, "note_globale", note=5)
    method, url, headers = built[0].sent[1]
    assert url == ("https://www.pagesjaunes.fr/pros/ajax/contributions/58129129?offset=20&limit=20&avis%5Bnote%5D=5"
                   "&avis%5Btri%5D=note_globale")
    assert headers["referer"] == "https://www.pagesjaunes.fr/pros/58129129" and "origin" not in headers


def test_suggestions_are_json(monkeypatch):
    built = serve(monkeypatch, Answer(200, '{"nbHits":1,"hits":[{"id":"x"}]}'))
    assert fetch.fetch_suggestions("where", "saint étienne", 10) == {"nbHits": 1, "hits": [{"id": "x"}]}
    method, url, headers = built[0].sent[0]
    assert url == "https://www.pagesjaunes.fr/autocomplete/search/where?query=saint%20%C3%A9tienne&profile=BROWSING&limit=10"
    assert headers["accept"].startswith("application/json") and headers["referer"] == "https://www.pagesjaunes.fr/"


def test_a_page_where_json_was_expected_is_a_block(monkeypatch):
    serve(monkeypatch, Answer(200, "<html><body>hello</body></html>"))
    with pytest.raises(fetch.PagesJaunesBlocked):
        fetch.fetch_suggestions("what", "plomb")


# ---- what the answers become ---------------------------------------------------------

def test_no_answer_pages_are_an_empty_list_not_an_error(monkeypatch):
    serve(monkeypatch, Answer(404, raw("results_no_result.html.gz")))
    assert fetch.fetch_results("quoiqui=zzqxjkvwq&ou=Paris", first_page=True) is None
    fetch._local.session = None
    serve(monkeypatch, Answer(404, raw("results_past_end.html.gz")))
    assert fetch.fetch_results("quoiqui=restaurant&ou=Lyon&page=125") is None


def test_an_unknown_place_is_not_found_on_the_first_page_only(monkeypatch):
    serve(monkeypatch, Answer(404, raw("results_unknown_place.html.gz")))
    with pytest.raises(fetch.PagesJaunesNotFound):
        fetch.fetch_results("quoiqui=plombier&ou=Zzqxjkvwq", first_page=True)
    assert fetch.fetch_results("quoiqui=plombier&ou=Zzqxjkvwq&page=3") is None


def test_unknown_business_is_not_found_and_never_retried(monkeypatch):
    built = serve(monkeypatch, Answer(404, raw("business_not_found.html.gz")))
    with pytest.raises(fetch.PagesJaunesNotFound):
        fetch.fetch_business("99999999")
    with pytest.raises(fetch.PagesJaunesNotFound):
        fetch.fetch_reviews("99999999")
    assert len(built) == 1 and len(built[0].sent) == 2


def test_the_problem_page_is_a_bad_request_and_never_retried(monkeypatch):
    built = serve(monkeypatch, Answer(200, raw("page_problem.html")))
    with pytest.raises(fetch.PagesJaunesBadRequest):
        fetch.fetch_reviews("58129129", 0, "bogus")
    assert len(built[0].sent) == 1


def test_a_business_page_must_be_a_business_page(monkeypatch):
    serve(monkeypatch, Answer(200, raw("business_58129129_plumber.html.gz")))
    assert 'id="teaser-header"' in fetch.fetch_business("58129129")
    fetch._local.session = None
    serve(monkeypatch, Answer(200, "<html><head><title>x</title></head><body></body></html>"))
    with pytest.raises(fetch.PagesJaunesUpstreamError):
        fetch.fetch_business("58129129")


# ---- retries and the exit ladder -----------------------------------------------------

def challenge():
    return Answer(403, raw("page_challenge.html"), {"cf-mitigated": "challenge"})


def test_a_challenge_is_retried_on_a_fresh_session(monkeypatch):
    steps = []

    def build(step):
        steps.append(step)
        return Session([challenge()] if len(steps) == 1 else [Answer(200, "<changes></changes>")], step)

    monkeypatch.setattr(fetch, "_build_session", build)
    assert fetch.fetch_map("quoiqui=x") == "<changes></changes>"
    assert steps == [0, 0]                      # one refusal says nothing: the retry stays on the configured exit


@hosted_only
def test_the_last_retry_of_a_call_borrows_the_fallback_exit(monkeypatch):
    monkeypatch.setattr(config, "PAGES_JAUNES_DIRECT_REFUSALS", 99)
    steps = []

    def build(step):
        steps.append(step)
        return Session([challenge()] if step == 0 else [Answer(200, "<changes></changes>")], step)

    monkeypatch.setattr(fetch, "_build_session", build)
    assert fetch.fetch_map("quoiqui=x") == "<changes></changes>"
    assert steps == [0, 0, 1] and fetch._held_step == 0        # borrowed for this call, the ladder did not move


@hosted_only
def test_two_challenges_in_a_row_move_every_session_to_the_fallback(monkeypatch):
    steps = []

    def build(step):
        steps.append(step)
        return Session([challenge()] if step == 0 else [Answer(200, "<changes></changes>")], step)

    monkeypatch.setattr(fetch, "_build_session", build)
    assert fetch.fetch_map("quoiqui=x") == "<changes></changes>"
    assert steps == [0, 0, 1] and fetch._held_step == 1 and fetch._hold_until > 0
    fetch.fetch_map("quoiqui=y")
    assert steps == [0, 0, 1]                   # the hold keeps the fallback session: nothing new is built
    fetch._local.session = None
    fetch.fetch_map("quoiqui=z")
    assert steps[-1] == 1                       # a new session starts on the fallback while the hold runs


@hosted_only
def test_the_hold_ends_and_the_own_exit_is_tried_again(monkeypatch):
    steps = []

    def build(step):
        steps.append(step)
        return Session([Answer(200, "<changes></changes>")], step)

    monkeypatch.setattr(fetch, "_build_session", build)
    fetch._held_step, fetch._hold_until = 1, 1.0             # a hold that ended long ago
    fetch.fetch_map("quoiqui=x")
    assert steps == [0]


def test_a_passed_call_ends_the_run_of_refusals(monkeypatch):
    answers = iter([challenge(), Answer(200, "<changes></changes>"), challenge(), Answer(200, "<changes></changes>")])
    monkeypatch.setattr(fetch, "_build_session", lambda step: Session([next(answers)], step))
    fetch.fetch_map("quoiqui=x")
    fetch._local.session = None
    fetch.fetch_map("quoiqui=y")
    assert fetch._held_step == 0 and fetch._refusals == 0     # refused, passed, refused, passed: never two in a row


def test_without_a_fallback_the_retries_stay_on_the_exit(monkeypatch):
    monkeypatch.setattr(config, "PAGES_JAUNES_FALLBACK_EXITS", ())
    steps = []

    def build(step):
        steps.append(step)
        return Session([challenge()], step)

    monkeypatch.setattr(fetch, "_build_session", build)
    with pytest.raises(fetch.PagesJaunesBlocked):
        fetch.fetch_map("quoiqui=x")
    assert steps == [0, 0, 0] and fetch._held_step == 0


def test_the_session_is_the_profile_the_site_lets_in(monkeypatch):
    asked = {}

    def exit_session(exit, impersonate="chrome", **kwargs):
        asked.update(exit=exit, impersonate=impersonate)
        return Session([Answer(200, "")])

    monkeypatch.setattr(fetch.egress, "exit_session", exit_session)
    session = fetch._build_session(0)
    assert asked == {"exit": config.PAGES_JAUNES_EXIT, "impersonate": "safari17_0"} and session._pages_jaunes_step == 0
