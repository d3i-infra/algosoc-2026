"""Unit tests for the Facebook "Posts you liked" table, on made-up inputs (ADR-0014).

The numbered files hold the sentence of each like; the unnumbered file holds
who and what was liked. A like present in both is one row, matched on its
timestamp, and the rows of both files are read one record at a time.
"""
import io
import json
import textwrap
import zipfile
from collections import Counter
from types import SimpleNamespace

import pytest

import port.platforms.facebook as facebook
from port.helpers.extraction_helpers import ZipArchiveReader
from port.helpers.validate import DDPFiletype


def _reader(*entries: tuple[str, str], errors: Counter | None = None) -> ZipArchiveReader:
    """In-memory archive reader. Pass the same ``errors`` Counter you hand the
    extractor: ``extraction()`` shares one counter between reader and
    extractors, so reader-side counts are only visible to a test that does the same."""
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


_NUMBERED = "export/your_facebook_activity/comments_and_reactions/likes_and_reactions_1.json"
_NUMBERED_2 = "export/your_facebook_activity/comments_and_reactions/likes_and_reactions_2.json"
_UNNUMBERED = "export/your_facebook_activity/comments_and_reactions/likes_and_reactions.json"
_NUMBERED_HTML = "export/your_facebook_activity/comments_and_reactions/likes_and_reactions_1.html"
_T1, _T2, _T3 = 1700000000, 1700086400, 1700172800
_D1, _D2, _D3 = "2023-11-14 23:13:20", "2023-11-15 23:13:20", "2023-11-16 23:13:20"
_W1, _W2 = "Nov 14, 2023 10:13:20 pm", "Nov 15, 2023 10:13:20 pm"   # HTML display times
_H1, _H2 = "2023-11-14 22:13:20", "2023-11-15 22:13:20"             # as the HTML path donates them
_URL1 = "https://www.facebook.com/sam.sample/posts/pfbid1"
_URL2 = "https://www.facebook.com/groups/123/permalink/456/"
_EVENT_URL = "https://www.facebook.com/events/9/"
_SENTENCE = "Pat Example liked Sam Sample's post."
_OTHER_SENTENCE = "Pat Example liked Kim Other's photo."


def _numbered(ts, sentence=_SENTENCE, reaction="LIKE"):
    record = {"data": [{"reaction": {"reaction": reaction, "actor": "Pat Example"}}], "title": sentence}
    if ts is not None:
        record["timestamp"] = ts
    return record


def _nested(title, name, *more):
    """An Owner / Author / Group block; *more* is further entries beside the Name."""
    return {"title": title, "dict": [{"title": "", "dict": [{"label": "Name", "value": name}, *more]}]}


def _unnumbered(ts, url, *who, reaction="Like"):
    """*who* is label/value entries or _nested(...) blocks, as the file writes them after the URL.
    With reaction=None the entry is written as the export writes it: the label with no value."""
    first = {"label": "Reaction", "value": reaction} if reaction else {"label": "Reaction"}
    return {"media": [], "timestamp": ts, "label_values": [first, {"label": "URL", "value": url, "href": url}, *who]}


def _name(value):
    return {"label": "Name", "value": value}


def _page(*sections):
    return '<html><body><div class="_li"><main class="_a706">' + "".join(sections) + '</main></div></body></html>'


def _numbered_like_html(sentence, icon, when):
    return (f'<section class="_a6-g" aria-labelledby="y"><h2 class="_2ph_ _a6-h _a6-i" id="y">{sentence}</h2>'
            f'<div class="_2ph_ _a6-p"><div><div class="_2pin"><div><span><img src="icons/{icon}.png"/></span></div></div></div></div>'
            f'<footer class="_3-94 _a6-o"><a target="_blank" href="https://www.facebook.com/x/l/?l=1&amp;s=2">'
            f'<div class="_a72d">{when}</div></a></footer></section>')


def _rows(df):
    return list(df.itertuples(index=False, name=None))


def _extract(numbered=(), unnumbered=None, *, raw_unnumbered=None):
    """Run the JSON path on made-up files; returns (frame, errors)."""
    errors: Counter = Counter()
    entries = []
    for name, content in numbered:
        entries.append((name, content if isinstance(content, str) else json.dumps(content)))
    if raw_unnumbered is not None:
        entries.append((_UNNUMBERED, raw_unnumbered))
    elif unnumbered is not None:
        entries.append((_UNNUMBERED, json.dumps(unnumbered)))
    reader = _reader(*entries, errors=errors)
    return facebook.likes_and_reactions_to_df(reader, errors), errors


def test_numbered_only_keeps_todays_rows_with_empty_new_columns():
    df, errors = _extract([(_NUMBERED, [_numbered(_T1), _numbered(_T2, "Pat Example liked a photo.", "SORRY")])])
    assert not errors
    assert _rows(df) == [
        ("Pat Example liked a photo.", "Sad", "", "", "", "", _D2),
        (_SENTENCE, "Like", "", "", "", "", _D1),
    ]


def test_unnumbered_only():
    df, errors = _extract(unnumbered=[
        _unnumbered(_T1, _URL1, _name("Sam Sample")),
        _unnumbered(_T2, _URL2, _nested("Group", "Some Group"), _nested("Author", "Alex Author")),
    ])
    assert not errors
    assert _rows(df) == [
        ("", "Like", "Alex Author", "Some Group", _URL2, "", _D2),
        ("", "Like", "Sam Sample", "", _URL1, "", _D1),
    ]


def test_owner_is_the_name():
    df, errors = _extract(unnumbered=[_unnumbered(_T1, _URL1, _nested("Owner", "Sam Sample"), reaction="Love")])
    assert not errors
    assert _rows(df) == [("", "Love", "Sam Sample", "", _URL1, "", _D1)]


def test_same_like_in_both_files_is_one_merged_row():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1), _numbered(_T3, _OTHER_SENTENCE)])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"))],
    )
    assert not errors
    assert _rows(df) == [
        (_OTHER_SENTENCE, "Like", "", "", "", "", _D3),
        (_SENTENCE, "Like", "Sam Sample", "", _URL1, "", _D1),
    ]


def test_numbered_reaction_fills_a_missing_one():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1, reaction="LOVE")])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"), reaction=None)],
    )
    assert not errors
    assert _rows(df)[0][1] == "Love"


def test_unnumbered_reaction_wins_when_both_have_one():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1, reaction="LIKE")])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"), reaction="Haha")],
    )
    assert not errors
    assert _rows(df)[0][1] == "Haha"


def test_like_missing_from_the_numbered_files_keeps_an_empty_title():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1)])],
        [_unnumbered(_T2, _URL1, _name("Sam Sample"))],
    )
    assert not errors
    assert _rows(df) == [
        ("", "Like", "Sam Sample", "", _URL1, "", _D2),
        (_SENTENCE, "Like", "", "", "", "", _D1),
    ]


def test_two_numbered_likes_in_the_second_of_one_unnumbered_like_are_not_merged():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1, reaction="LOVE"), _numbered(_T1, _OTHER_SENTENCE)])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"), reaction=None)],
    )
    assert not errors
    rows = _rows(df)
    assert len(rows) == 1
    assert rows[0][0] == ""
    assert rows[0][1] == ""
    assert rows[0][4] == _URL1


def test_two_unnumbered_likes_in_one_second_stay_unmerged():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(_T1), _numbered(_T1, _OTHER_SENTENCE)])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample")), _unnumbered(_T1, _URL2, _name("Kim Other"))],
    )
    assert not errors
    rows = _rows(df)
    assert len(rows) == 2
    assert [r[0] for r in rows] == ["", ""]
    assert {r[4] for r in rows} == {_URL1, _URL2}


def test_timestamp_zero_is_still_a_key():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(0)])],
        [_unnumbered(0, _URL1, _name("Sam Sample"))],
    )
    assert not errors
    rows = _rows(df)
    assert len(rows) == 1
    assert rows[0][0] == _SENTENCE
    assert rows[0][4] == _URL1


def test_rows_without_a_timestamp_are_never_merged_or_dropped():
    df, errors = _extract(
        [(_NUMBERED, [_numbered(None), _numbered(None)])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"))],
    )
    assert not errors
    assert len(_rows(df)) == 3


def test_single_unnumbered_record_written_as_an_object():
    df, errors = _extract(unnumbered=_unnumbered(_T1, _URL1, _name("Sam Sample")))
    assert not errors
    assert len(_rows(df)) == 1


def test_unnumbered_like_without_a_reaction_has_an_empty_cell():
    df, errors = _extract(unnumbered=[_unnumbered(_T1, _URL1, _name("Sam Sample"), reaction=None)])
    assert not errors
    assert _rows(df)[0][1] == ""


def test_group_block_with_more_fields_gives_its_name():
    record = _unnumbered(
        _T1, _URL2,
        _nested("Group", "Some Event",
                {"label": "Start time", "timestamp_value": _T2},
                {"label": "Description", "value": "An event"},
                {"label": "URL", "value": _EVENT_URL, "href": _EVENT_URL}),
        _nested("Author", "Alex Author"),
    )
    df, errors = _extract(unnumbered=[record])
    assert not errors
    assert _rows(df) == [("", "Like", "Alex Author", "Some Event", _URL2, "", _D1)]


@pytest.mark.parametrize("extra, expected", [
    ([{"label": "Title", "value": "A headline about CafÃ©s"}], "A headline about Cafés"),
    ([{"label": "Title", "value": ""}, {"label": "Album title", "value": "An album"}], "An album"),
    ([{"label": "Album title", "value": "An album"}], "An album"),
    ([{"label": "Title", "value": "A headline"}, {"label": "Album title", "value": "An album"}], "A headline"),
    ([{"label": "Title", "value": ""}], ""),
    ([{"label": "Message", "value": "Hi"}, {"label": "Description", "value": "Text"}], ""),
])
def test_post_title_is_the_title_or_else_the_album_title(extra, expected):
    df, errors = _extract(unnumbered=[_unnumbered(_T1, _URL1, _name("Sam Sample"), *extra)])
    assert not errors
    row = _rows(df)[0]
    assert row[5] == expected
    assert row[0] == ""


def test_a_broken_numbered_file_does_not_drop_the_other_rows():
    df, errors = _extract(
        [(_NUMBERED, '[{"timestamp": '), (_NUMBERED_2, [_numbered(_T3, _OTHER_SENTENCE)])],
        [_unnumbered(_T1, _URL1, _name("Sam Sample"))],
    )
    assert len(_rows(df)) == 2
    assert errors == {"JSONDecodeError": 1}


def test_a_record_of_another_shape_is_skipped_and_counted():
    df, errors = _extract([(_NUMBERED, json.dumps([1, _numbered(_T1)]))])
    assert len(_rows(df)) == 1
    assert sum(errors.values()) == 1


@pytest.mark.parametrize("bad", [[1700000000], {"s": 1700000000}])
@pytest.mark.parametrize("side", ["unnumbered", "numbered"])
def test_a_record_whose_timestamp_is_a_list_or_an_object_is_skipped_and_counted(bad, side):
    unnumbered = [_unnumbered(_T1, _URL1, _name("Sam Sample"))]
    numbered = [_numbered(_T1)]
    if side == "unnumbered":
        extra = _unnumbered(_T2, _URL2, _name("Kim Other"))
        extra["timestamp"] = bad
        unnumbered.append(extra)
    else:
        extra = _numbered(_T2, _OTHER_SENTENCE)
        extra["timestamp"] = bad
        numbered.append(extra)
    df, errors = _extract([(_NUMBERED, numbered)], unnumbered)
    assert _rows(df) == [(_SENTENCE, "Like", "Sam Sample", "", _URL1, "", _D1)]
    assert errors == {"TypeError": 1}


def test_a_misshapen_unnumbered_record_is_skipped_and_counted():
    df, errors = _extract(raw_unnumbered=json.dumps([1, _unnumbered(_T1, _URL1, _name("Sam Sample"))]))
    assert _rows(df) == [("", "Like", "Sam Sample", "", _URL1, "", _D1)]
    assert sum(errors.values()) == 1


def test_mojibake_in_name_and_group_is_repaired():
    df, errors = _extract(unnumbered=[
        _unnumbered(_T1, _URL1, _name("CafÃ©")),
        _unnumbered(_T2, _URL2, _nested("Group", "CafÃ©")),
    ])
    assert not errors
    rows = {r[4]: r for r in _rows(df)}
    assert rows[_URL1][2] == "Café"
    assert rows[_URL2][3] == "Café"


@pytest.mark.parametrize("raw, expected", [
    ("LIKE", "Like"), ("Love", "Love"), ("HAHA", "Haha"), ("WOW", "Wow"), ("SORRY", "Sad"),
    ("Sad", "Sad"), ("ANGER", "Angry"), ("Angry", "Angry"), ("NONE", ""), ("CARE", "Care"), ("", ""),
])
def test_reaction_words(raw, expected):
    assert facebook._reaction_word(raw) == expected


def test_merge_takes_the_numbered_likes_one_at_a_time():
    row = [""] * 7
    seen = {}

    def numbered():
        yield (_T1, _SENTENCE, "Like", _D1)
        seen["title_after_first"] = row[0]
        yield (_T3, _OTHER_SENTENCE, "Like", _D3)

    out = facebook._merge_likes([(_T1, row)], numbered())
    assert seen["title_after_first"] == _SENTENCE
    assert len(out) == 2

    row2 = ["", "Like", "Sam Sample", "", _URL1, "", _D1]
    assert facebook._merge_likes([(_T1, row2)], iter(())) == [tuple(row2)]


def test_html_numbered_rows_use_the_same_words_and_columns():
    errors: Counter = Counter()
    reader = _reader(
        (_NUMBERED_HTML, _page(_numbered_like_html(_SENTENCE, "sorry", _W2),
                               _numbered_like_html(_SENTENCE, "none", _W1))),
        errors=errors,
    )
    df = facebook.likes_and_reactions_to_df(reader, errors, _HTML_VALIDATION)
    assert not errors
    assert _rows(df) == [
        (_SENTENCE, "Sad", "", "", "", "", _H2),
        (_SENTENCE, "", "", "", "", "", _H1),
    ]


def test_columns_match_the_docstring_headers():
    config = _table_config(facebook.likes_and_reactions_to_df)
    expected = facebook._LIKES_COLUMNS
    assert expected == ["Title", "Reaction", "Name", "Group", "URL", "Post title", "Timestamp"]
    assert list(config["headers"]) == expected
    assert config["headers"]["Group"] == {"en": "Group", "nl": "Groep"}
    assert config["headers"]["Post title"] == {"en": "Post title", "nl": "Titel van post"}

    json_df, _ = _extract([(_NUMBERED, [_numbered(_T1)])])
    assert list(json_df.columns) == expected

    errors: Counter = Counter()
    reader = _reader((_NUMBERED_HTML, _page(_numbered_like_html(_SENTENCE, "like", _W1))), errors=errors)
    html_df = facebook.likes_and_reactions_to_df(reader, errors, _HTML_VALIDATION)
    assert list(html_df.columns) == expected


def test_name_and_url_are_redacted_columns():
    assert "Name" in facebook.TEXT_COLUMNS
    assert "Group" in facebook.TEXT_COLUMNS
    assert "Post title" in facebook.TEXT_COLUMNS
    assert "URL" in facebook.LINK_COLUMNS


def test_inputs_declare_the_unnumbered_file():
    config = _table_config(facebook.likes_and_reactions_to_df)
    assert "comments_and_reactions/likes_and_reactions.json" in config["inputs"]


_UNNUMBERED_HTML = "export/your_facebook_activity/comments_and_reactions/likes_and_reactions.html"


def _value_row(label, value):
    return f'<tr><td class="_a6_q">{label}</td><td class="_2piu _a6_r">{value}</td></tr>'


def _link_row(label, href):
    return f'<tr><td colspan="2" class="_a6_q">{label}<div><a target="_blank" href="{href}">{href}</a></div></td></tr>'


def _nested_row(heading, name):
    return ('<tr><td colspan="2" class="_a6_q"><div><section class="_3-95 _a6-g" aria-labelledby="x">'
            f'<h2 class="_2ph_ _a6-h _a6-i" id="x">{heading}</h2><div class="_2pi8 _2pic _a6-p"><div>'
            '<div class="_2ph_ _a6_q">Name</div><div><div><section class="_3-95 _a6-g">'
            f'<div class="_2pi8 _2pic _a6-p">{name}</div></section></div></div></div></div></section></div></td></tr>')


def _nested_table_row(heading, name):
    """The second layout (the ten event blocks in the December export): the block is a
    table of rows, and it carries its own Name and URL rows."""
    return ('<tr><td colspan="2" class="_a6_q"><div><section class="_3-95 _a6-g" aria-labelledby="x">'
            f'<h2 class="_2ph_ _a6-h _a6-i" id="x">{heading}</h2><div class="_2pi8 _2pic _a6-p"><section class="_3-95 _a6-g">'
            '<div class="_2pi8 _2pic _a6-p"><table style="table-layout: fixed;"><tr><td colspan="2" class="_a6_q"><div>'
            '<section class="_3-95 _a6-g"><div class="_2pi8 _2pic _a6-p"><section class="_3-95 _a6-g">'
            '<div class="_2pi8 _2pic _a6-p"><table style="table-layout: fixed;">'
            + _value_row("Name", name) + _value_row("Start time", "Nov 20, 2023 8:00:00 pm")
            + _value_row("Description", "An event") + _link_row("URL", _EVENT_URL)
            + '</table></div></section></div></section></div></td></tr></table></div></section></div></section></div></td></tr>')


def _like_record_html(rows, when):
    return ('<section class="_3-95 _a6-g"><div class="_2pi8 _2pic _a6-p"><section class="_3-95 _a6-g">'
            f'<div class="_2pi8 _2pic _a6-p"><table style="table-layout: fixed;">{rows}</table></div></section></div>'
            f'<footer class="_3-94 _a6-o"><div class="_a72d">{when}</div></footer></section>')


_FLAT = _value_row("Reaction", "Like") + _link_row("URL", _URL1) + _value_row("Name", "Sam Sample")


def _html_rows(unnumbered=None, numbered=None):
    """Run the HTML path on made-up pages; returns (rows, errors)."""
    errors: Counter = Counter()
    entries = []
    if unnumbered is not None:
        entries.append((_UNNUMBERED_HTML, unnumbered))
    if numbered is not None:
        entries.append((_NUMBERED_HTML, numbered))
    df = facebook.likes_and_reactions_to_df(_reader(*entries, errors=errors), errors, _HTML_VALIDATION)
    return _rows(df), errors


def test_html_unnumbered_only():
    page = _page(
        _like_record_html(_FLAT, _W1),
        _like_record_html(_value_row("Reaction", "Love") + _link_row("URL", _URL2)
                          + _nested_row("Group", "Some Group") + _nested_row("Author", "Alex Author"), _W2),
    )
    rows, errors = _html_rows(unnumbered=page)
    assert not errors
    assert rows == [("", "Love", "Alex Author", "Some Group", _URL2, "", _H2),
                    ("", "Like", "Sam Sample", "", _URL1, "", _H1)]


def test_html_owner_is_the_name():
    rows, errors = _html_rows(unnumbered=_page(_like_record_html(
        _value_row("Reaction", "Like") + _link_row("URL", _URL1) + _nested_row("Owner", "Sam Sample"), _W1)))
    assert not errors
    assert rows == [("", "Like", "Sam Sample", "", _URL1, "", _H1)]


def test_html_same_like_in_both_pages_is_one_merged_row():
    rows, errors = _html_rows(
        unnumbered=_page(_like_record_html(_FLAT, _W1)),
        numbered=_page(_numbered_like_html(_SENTENCE, "like", _W1), _numbered_like_html(_OTHER_SENTENCE, "love", _W2)))
    assert not errors
    assert rows == [(_OTHER_SENTENCE, "Love", "", "", "", "", _H2),
                    (_SENTENCE, "Like", "Sam Sample", "", _URL1, "", _H1)]


def test_html_numbered_reaction_fills_a_missing_one():
    rows, errors = _html_rows(
        unnumbered=_page(_like_record_html(_link_row("URL", _URL1) + _value_row("Name", "Sam Sample"), _W1)),
        numbered=_page(_numbered_like_html(_SENTENCE, "love", _W1)))
    assert not errors
    assert rows == [(_SENTENCE, "Love", "Sam Sample", "", _URL1, "", _H1)]


def test_html_numbered_only_is_unchanged_in_rows():
    rows, errors = _html_rows(numbered=_page(_numbered_like_html(_SENTENCE, "like", _W1),
                                             _numbered_like_html(_OTHER_SENTENCE, "love", _W2)))
    assert not errors
    assert rows == [(_OTHER_SENTENCE, "Love", "", "", "", "", _H2),
                    (_SENTENCE, "Like", "", "", "", "", _H1)]


@pytest.mark.parametrize("extra, expected", [
    (_value_row("Title", "A headline"), "A headline"),
    (_value_row("Album title", "An album"), "An album"),
    ("", ""),
])
def test_html_post_title_is_the_title_or_else_the_album_title(extra, expected):
    rows, errors = _html_rows(unnumbered=_page(_like_record_html(_FLAT + extra, _W1)))
    assert not errors
    assert rows == [("", "Like", "Sam Sample", "", _URL1, expected, _H1)]


def test_html_group_written_as_a_nested_table():
    record = (_value_row("Reaction", "Like") + _link_row("URL", _URL2)
              + _nested_table_row("Group", "Some Event") + _nested_row("Author", "Alex Author"))
    rows, errors = _html_rows(unnumbered=_page(_like_record_html(record, _W1)))
    assert not errors
    assert rows == [("", "Like", "Alex Author", "Some Event", _URL2, "", _H1)]


def test_leaf_fields_default_still_reads_nested_rows():
    record = _value_row("Reaction", "Like") + _link_row("URL", _URL2) + _nested_table_row("Group", "Some Event")
    tree = facebook.etree.HTML(_page(_like_record_html(record, _W1)))
    section = tree.xpath("//section[contains(@class, '_a6-g') and not(ancestor::section)]")[0]
    values, _ = facebook._leaf_fields(section)
    assert "Start time" in values
    own_values, own_hrefs = facebook._leaf_fields(section, own_rows_only=True)
    assert "Start time" not in own_values
    assert own_hrefs == {"URL": _URL2}


def test_html_a_numbered_page_that_cannot_be_parsed_does_not_drop_the_other_rows():
    rows, errors = _html_rows(unnumbered=_page(_like_record_html(_FLAT, _W1)), numbered="")
    assert rows == [("", "Like", "Sam Sample", "", _URL1, "", _H1)]
    assert sum(errors.values()) == 1


def test_inputs_declare_the_unnumbered_page():
    config = _table_config(facebook.likes_and_reactions_to_df)
    assert "comments_and_reactions/likes_and_reactions.html" in config["inputs"]


def _numbered_page():
    return _page(_numbered_like_html(_SENTENCE, "like", _W1), _numbered_like_html(_OTHER_SENTENCE, "love", _W2))


def _html_extract_with_limit(monkeypatch, limit, unnumbered=None, numbered=None):
    """Run the HTML path with the unnumbered page's size limit set to *limit*;
    returns (frame, errors, the names ``reader.raw`` was asked for)."""
    monkeypatch.setattr(facebook, "_LIKES_HTML_MAX_BYTES", limit)
    errors: Counter = Counter()
    entries = []
    if unnumbered is not None:
        entries.append((_UNNUMBERED_HTML, unnumbered))
    if numbered is not None:
        entries.append((_NUMBERED_HTML, numbered))
    reader = _reader(*entries, errors=errors)
    asked: list[str] = []
    raw = reader.raw

    def recording_raw(filename):
        asked.append(filename)
        return raw(filename)

    monkeypatch.setattr(reader, "raw", recording_raw)
    df = facebook.likes_and_reactions_to_df(reader, errors, _HTML_VALIDATION)
    return df, errors, asked


def _asked_for_the_unnumbered_page(asked):
    return any(name.endswith("likes_and_reactions.html") for name in asked)


def test_html_unnumbered_page_over_the_limit_is_not_read(monkeypatch):
    unnumbered = _page(_like_record_html(_FLAT, _W1))
    df, errors, asked = _html_extract_with_limit(
        monkeypatch, len(unnumbered.encode()) - 1, unnumbered=unnumbered, numbered=_numbered_page())
    assert _rows(df) == [(_OTHER_SENTENCE, "Love", "", "", "", "", _H2),
                         (_SENTENCE, "Like", "", "", "", "", _H1)]
    assert errors == {"LikesHtmlPageTooLarge": 1}
    assert not _asked_for_the_unnumbered_page(asked)


def test_html_unnumbered_page_of_exactly_the_limit_is_read(monkeypatch):
    unnumbered = _page(_like_record_html(_FLAT, _W1))
    df, errors, _ = _html_extract_with_limit(
        monkeypatch, len(unnumbered.encode()), unnumbered=unnumbered, numbered=_numbered_page())
    assert not errors
    assert _rows(df) == [(_OTHER_SENTENCE, "Love", "", "", "", "", _H2),
                         (_SENTENCE, "Like", "Sam Sample", "", _URL1, "", _H1)]


def test_html_export_with_only_an_unnumbered_page_over_the_limit_gives_no_rows(monkeypatch):
    unnumbered = _page(_like_record_html(_FLAT, _W1))
    df, errors, _ = _html_extract_with_limit(monkeypatch, len(unnumbered.encode()) - 1, unnumbered=unnumbered)
    assert df.empty
    assert errors == {"LikesHtmlPageTooLarge": 1}


def test_html_missing_unnumbered_page_counts_nothing(monkeypatch):
    df, errors, asked = _html_extract_with_limit(monkeypatch, 1, numbered=_numbered_page())
    assert not errors
    assert _rows(df) == [(_OTHER_SENTENCE, "Love", "", "", "", "", _H2),
                         (_SENTENCE, "Like", "", "", "", "", _H1)]
    assert not _asked_for_the_unnumbered_page(asked)


def test_html_page_limit_default():
    assert facebook._LIKES_HTML_MAX_BYTES == 8 * 1024 * 1024


def test_json_likes_are_never_parsed_whole(monkeypatch):
    errors: Counter = Counter()
    reader = _reader(
        (_UNNUMBERED, json.dumps([_unnumbered(_T1, _URL1, _name("Sam Sample"))])),
        (_NUMBERED, json.dumps([_numbered(_T1)])),
        errors=errors,
    )

    def whole_file_read(*args, **kwargs):
        raise AssertionError("the likes files must be read record by record")

    monkeypatch.setattr(reader, "json", whole_file_read)
    monkeypatch.setattr(reader, "json_all", whole_file_read)
    df = facebook.likes_and_reactions_to_df(reader, errors)
    assert _rows(df) == [(_SENTENCE, "Like", "Sam Sample", "", _URL1, "", _D1)]
    assert not errors
