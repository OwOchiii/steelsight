from urllib.parse import parse_qs, urlparse

from steelsight.web import access


def token():
    url = access.launch_url("http://127.0.0.1:8765")
    return parse_qs(urlparse(url).query)[access.QUERY_PARAM][0]


def test_launch_url_carries_a_token_that_validates():
    url = access.launch_url("http://127.0.0.1:8765/")
    assert url.startswith("http://127.0.0.1:8765/?launch=")
    assert len(token()) >= 32 and access.is_valid(token())


def test_missing_or_wrong_tokens_are_refused():
    assert not access.is_valid(None)
    assert not access.is_valid("")
    assert not access.is_valid(token() + "x")
    assert not access.is_valid("wrong-non-ascii-é")


def test_launch_url_can_open_another_page():
    url = access.launch_url("http://127.0.0.1:8765", "/gate?kiosk=1")
    q = parse_qs(urlparse(url).query)
    assert access.is_valid(q[access.QUERY_PARAM][0])
    assert access.safe_next(q[access.NEXT_PARAM][0]) == "/gate?kiosk=1"


def test_next_page_stays_inside_the_app():
    for bad in (None, "", "gate", "//evil.example", "https://evil.example", "/\\evil", "/a\r\nb"):
        assert access.safe_next(bad) == "/"
