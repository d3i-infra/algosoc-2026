"""Unit tests for the Facebook "Ads you clicked" table, on made-up inputs (ADR-0014).

The table reads each record by label, in both the JSON export and its HTML
twin, so a record that lacks the ad library link or that writes the ``URL``
row after other links still lands its values in the right columns.
"""
import io
import json
import textwrap
import zipfile
from collections import Counter
from types import SimpleNamespace

import port.platforms.facebook as facebook
from port.helpers.extraction_helpers import ZipArchiveReader
from port.helpers.validate import DDPFiletype


def _reader(*entries: tuple[str, str], errors: Counter | None = None) -> ZipArchiveReader:
    """In-memory archive reader. Pass the same ``errors`` Counter you hand the
    extractor: ``extraction()`` shares one counter between reader and
    extractors, so reader-side counts (ambiguous lookups, oversized members)
    are only visible to a test that does the same."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries:
            zf.writestr(name, content)
    buf.seek(0)
    return ZipArchiveReader(buf, [name for name, _ in entries], errors if errors is not None else Counter())


_HTML_VALIDATION = SimpleNamespace(current_ddp_category=SimpleNamespace(ddp_filetype=DDPFiletype.HTML))


def _table_config(fn) -> dict:
    """The ``Table config::`` block of *fn*'s docstring, as the generator reads it."""
    block = fn.__doc__.split("Table config::", 1)[1]
    return json.loads(textwrap.dedent(block))


_JSON = "export/ads_information/advertisers_you've_interacted_with.json"
_HTML = "export/ads_information/advertisers_you've_interacted_with.html"
_LIBRARY = "https://www.facebook.com/ads/library/?id=111"
_REEL = "https://www.facebook.com/reel/1/"
_POST = "https://www.facebook.com/shop/posts/2"
_T1, _T2 = 1700000000, 1700086400
_D1, _D2 = "2023-11-14 23:13:20", "2023-11-15 23:13:20"


def _record(ts, action, title, url, library=None):
    lvs = [{"label": "Action", "value": action}, {"label": "Title", "value": title}]
    if library:
        lvs.append({"label": "Ad library public URL", "value": library, "href": library})
    lvs.append({"label": "URL", "value": url, "href": url})
    return {"timestamp": ts, "media": [], "label_values": lvs, "fbid": "1"}


def _value_row(label, value):
    return f'<tr><td class="_a6_q">{label}</td><td class="_2piu _a6_r">{value}</td></tr>'


def _link_row(label, href):
    return f'<tr><td colspan="2" class="_a6_q">{label}<div><a target="_blank" href="{href}">{href}</a></div></td></tr>'


def _section(rows, when):
    return ('<section class="_3-95 _a6-g"><div class="_2pi8 _2pic _a6-p"><section class="_3-95 _a6-g">'
            f'<div class="_2pi8 _2pic _a6-p"><table style="table-layout: fixed;">{rows}</table></div></section></div>'
            f'<footer class="_3-94 _a6-o"><div class="_a72d">{when}</div></footer></section>')


def _page(*sections):
    return '<html><body><div class="_li"><main class="_a706">' + "".join(sections) + '</main></div></body></html>'


def _rows(df):
    return [tuple(r) for r in df.itertuples(index=False)]


def test_json_rows_by_label():
    errors = Counter()
    data = [_record(_T1, "Clicked ad", "An ad", _REEL, _LIBRARY), _record(_T2, "Clicked ad", "Another ad", _POST)]
    reader = _reader((_JSON, json.dumps(data)), errors=errors)

    df = facebook.advertisers_youve_interacted_with_to_df(reader, errors)

    assert not errors
    assert list(df.columns) == ["Action", "Title", "URL", "Ad library URL", "Timestamp"]
    assert _rows(df) == [
        ("Clicked ad", "Another ad", _POST, "", _D2),
        ("Clicked ad", "An ad", _REEL, _LIBRARY, _D1),
    ]


def test_single_record_written_as_an_object():
    errors = Counter()
    reader = _reader((_JSON, json.dumps(_record(_T1, "Clicked ad", "An ad", _REEL, _LIBRARY))), errors=errors)

    df = facebook.advertisers_youve_interacted_with_to_df(reader, errors)

    assert not errors
    assert _rows(df) == [("Clicked ad", "An ad", _REEL, _LIBRARY, _D1)]


def test_html_url_is_the_url_row_not_the_first_link():
    errors = Counter()
    rows = (
        _value_row("Action", "Clicked ad")
        + _value_row("Title", "An ad")
        + _link_row("Ad library public URL", _LIBRARY)
        + _link_row("URL", _REEL)
    )
    reader = _reader((_HTML, _page(_section(rows, "Nov 14, 2023 10:13:20 pm"))), errors=errors)

    df = facebook.advertisers_youve_interacted_with_to_df(reader, errors, _HTML_VALIDATION)

    assert not errors
    assert _rows(df) == [("Clicked ad", "An ad", _REEL, _LIBRARY, "2023-11-14 22:13:20")]


def test_html_record_without_a_library_link():
    errors = Counter()
    rows = _value_row("Action", "Clicked ad") + _value_row("Title", "An ad") + _link_row("URL", _POST)
    reader = _reader((_HTML, _page(_section(rows, "Nov 14, 2023 10:13:20 pm"))), errors=errors)

    df = facebook.advertisers_youve_interacted_with_to_df(reader, errors, _HTML_VALIDATION)

    assert not errors
    assert df.iloc[0]["Ad library URL"] == ""
    assert df.iloc[0]["URL"] == _POST


def test_missing_file_is_an_empty_frame_and_no_error():
    errors = Counter()
    reader = _reader(errors=errors)

    assert facebook.advertisers_youve_interacted_with_to_df(reader, errors).empty
    assert facebook.advertisers_youve_interacted_with_to_df(reader, errors, _HTML_VALIDATION).empty
    assert not errors


def test_columns_match_the_docstring_headers():
    errors = Counter()
    headers = _table_config(facebook.advertisers_youve_interacted_with_to_df)["headers"]
    reader = _reader((_JSON, json.dumps([_record(_T1, "Clicked ad", "An ad", _REEL, _LIBRARY)])), errors=errors)

    df = facebook.advertisers_youve_interacted_with_to_df(reader, errors)

    assert list(df.columns) == list(headers)
    assert headers["Ad library URL"] == {"en": "Ad library URL", "nl": "URL in ad library"}
