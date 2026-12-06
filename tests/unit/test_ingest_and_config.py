from pathlib import Path

import pytest

from helpers import FakeResponse, FakeSession
from radar.config import Settings
from radar.http import PoliteFetcher
from radar.ingest.filings import (
    download_pdf,
    pdf_info,
    place_file,
    read_universe,
    sha256_file,
    target_name,
)

HEADER = "name,ticker,isin,sector,fiscal_year,doc_type,filing_url,local_path\n"


def test_read_universe(tmp_path: Path) -> None:
    p = tmp_path / "u.csv"
    p.write_text(
        HEADER + "Acme Ltd,ACME,INE000A01011,Real estate,FY2024-25,brsr,"
        "https://x.test/a.pdf,\nBeta Ltd,,,,,,,\n",
        encoding="utf-8",
    )
    rows = read_universe(p)
    assert rows[0].doc_type == "BRSR" and rows[0].isin == "INE000A01011"
    assert rows[1].filing_url is None and rows[1].ticker is None


@pytest.mark.parametrize(
    ("line", "msg"),
    [
        (",,,,,,,\n", "name is required"),
        ("A,,,,FY24,BRSR,,\n", "fiscal_year"),
        ("A,,,,FY2024-25,10K,,\n", "doc_type"),
    ],
)
def test_read_universe_errors(tmp_path: Path, line: str, msg: str) -> None:
    p = tmp_path / "u.csv"
    p.write_text(HEADER + line, encoding="utf-8")
    with pytest.raises(ValueError, match=msg):
        read_universe(p)
    p.write_text("ticker\nX\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        read_universe(p)


def test_place_file_never_overwrites_a_different_original(tmp_path: Path) -> None:
    filings = tmp_path / "filings"
    a, b = tmp_path / "a.pdf", tmp_path / "b.pdf"
    a.write_bytes(b"%PDF-1 aaa")
    b.write_bytes(b"%PDF-1 bbb")
    d1 = place_file(a, filings, "X_FY.pdf", sha256_file(a))
    d2 = place_file(a, filings, "X_FY.pdf", sha256_file(a))
    d3 = place_file(b, filings, "X_FY.pdf", sha256_file(b))
    assert d1 == d2 and d3 != d1
    assert d1.read_bytes() == b"%PDF-1 aaa" and d3.read_bytes() == b"%PDF-1 bbb"


def test_target_name_is_safe() -> None:
    from radar.ingest.filings import UniverseRow

    assert (
        target_name(UniverseRow(name="A/B Ltd", fiscal_year="FY2024-25")) == "A_B_Ltd_FY2024-25.pdf"
    )
    assert (
        target_name(UniverseRow(name="x", isin="INE1", fiscal_year="FY2024-25"))
        == "INE1_FY2024-25.pdf"
    )


def _fetcher(page: FakeResponse) -> PoliteFetcher:
    def handler(m, u, kw):
        return FakeResponse(404) if u.endswith("robots.txt") else page

    return PoliteFetcher("UA", min_interval=0, session=FakeSession(handler))  # type: ignore[arg-type]


def test_download_pdf_checks_magic(tmp_path: Path, fixture_pdf: Path) -> None:
    ok = download_pdf(
        _fetcher(FakeResponse(raw=fixture_pdf.read_bytes())), "https://x.test/a", tmp_path
    )
    assert ok.read_bytes()[:5] == b"%PDF-"
    with pytest.raises(ValueError, match="not a PDF"):
        download_pdf(
            _fetcher(FakeResponse(raw=b"<html>login</html>")), "https://x.test/a", tmp_path
        )
    with pytest.raises(ValueError, match="HTTP 403"):
        download_pdf(_fetcher(FakeResponse(403)), "https://x.test/a", tmp_path)
    leftovers = [p for p in tmp_path.iterdir() if p.suffix == ".part"]
    assert len(leftovers) == 1  # only the successful download remains (caller cleans it)


def test_pdf_info(fixture_pdf: Path) -> None:
    assert pdf_info(fixture_pdf) == (5, True)


def test_settings_inline_comments_and_secrets(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "LLM_PROVIDER=groq            # gemini | groq | ollama\n"
        "GROQ_API_KEY=abc123\nLLM_DAILY_REQUEST_LIMIT=500\n",
        encoding="utf-8",
    )
    st = Settings(_env_file=str(env))  # type: ignore[call-arg]
    assert st.llm_provider == "groq" and st.llm_daily_request_limit == 500
    assert st.groq_api_key is not None and st.groq_api_key.get_secret_value() == "abc123"
    assert "abc123" not in repr(st)
    assert "@" not in st.user_agent  # default UA carries no personal contact details


def test_env_example_has_no_secret_values() -> None:
    from radar.config import PROJECT_ROOT

    text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        if any(k in line for k in ("_KEY=", "_TOKEN=", "_APP_ID=")):
            assert line.split("=", 1)[1].strip() == "", line


def test_hubspot_token_prefers_service_key(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "HUBSPOT_PRIVATE_APP_TOKEN=old\nHUBSPOT_SERVICE_KEY=pat-na1-new\n", encoding="utf-8"
    )
    st = Settings(_env_file=str(env))  # type: ignore[call-arg]
    assert st.hubspot_token() == "pat-na1-new" and "pat-na1-new" not in repr(st)
    env.write_text("HUBSPOT_PRIVATE_APP_TOKEN=old\n", encoding="utf-8")
    assert Settings(_env_file=str(env)).hubspot_token() == "old"  # type: ignore[call-arg]
    env.write_text("", encoding="utf-8")
    assert Settings(_env_file=str(env)).hubspot_token() == ""  # type: ignore[call-arg]
    assert Settings(_env_file=str(env)).news_source == "bing"  # type: ignore[call-arg]
