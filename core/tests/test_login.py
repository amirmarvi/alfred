from alfredo.login import ERROR_RE, TOKEN_RE, URL_RE, clean, newest_claude, redact


def test_finds_the_link_in_both_formats_only_when_complete():
    for url in ["https://claude.ai/oauth/authorize?abc123", "https://claude.com/cai/oauth/authorize?code=true&client_id=x"]:
        assert URL_RE.search(f"sign in\r\n{url}\r\n").group(0) == url
        assert URL_RE.search(f"sign in\r\n{url}") is None  # still printing
    assert URL_RE.search("https://evil.example/oauth/authorize?x \n") is None


def test_finds_the_token_only_when_complete():
    tok = "sk-ant-oat01-" + "A1_-" * 20
    assert TOKEN_RE.search(f"Your token:\r\n\r\n{tok}\r\n").group(0) == tok
    assert TOKEN_RE.search(f"Your token: {tok[:30]}") is None


def test_clean_turns_cursor_moves_into_spaces():
    assert clean("Paste\x1b[1Ccode\x1b[2Chere\x1b[0m") == "Paste code  here"


def test_redact_hides_codes_links_and_tokens():
    tok = "sk-ant-oat01-" + "B" * 80
    out = redact(f"https://claude.ai/oauth/authorize?abcdef\r\n{tok}\r\nabcdefghijklmnopqrstuvwxyz0123#statestatestate")
    assert tok not in out and "abcdef" not in out and "statestate" not in out


def test_error_line_is_found():
    assert ERROR_RE.search("\r ✘OAuth error: That code wasn't accepted. It may be incomplete\r\n").group(1).startswith("That code")
    assert ERROR_RE.search(" OAuth error: Request failed with status code 400\r").group(1) == "Request failed with status code 400"
