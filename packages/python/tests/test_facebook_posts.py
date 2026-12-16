"""Unit tests for the Facebook "Your posts and check-ins" table, on made-up inputs (ADR-0014).

The posts file is a list of posts. Whatever the file holds, the table must
come back and the extractor must never raise.
"""
import io
import json
import zipfile
from collections import Counter

import pandas as pd

import port.platforms.facebook as facebook
from port.helpers.extraction_helpers import ZipArchiveReader

_MEMBER = "export/your_facebook_activity/posts/your_posts__check_ins__photos_and_videos_1.json"
_MEMBER_2 = "export/your_facebook_activity/posts/your_posts__check_ins__photos_and_videos_2.json"
_T1, _T2 = 1700000000, 1700086400
_D1, _D2 = "2023-11-14 23:13:20", "2023-11-15 23:13:20"
_TITLE = "Pat Example updated their status."
_URL = "https://example.org/shared-article"


def _post(ts, text, title=_TITLE, url=None) -> dict:
    record = {"timestamp": ts, "data": [{"post": text}], "title": title}
    if url:
        record["attachments"] = [{"data": [{"external_context": {"url": url}}]}]
    return record


def _extract(*entries: tuple[str, str]) -> tuple[pd.DataFrame, Counter]:
    """Run the extractor over an in-memory archive of (member name, content)
    pairs. Reader and extractor share one counter, as in ``extraction()``."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries:
            zf.writestr(name, content)
    buf.seek(0)
    errors: Counter = Counter()
    reader = ZipArchiveReader(buf, [name for name, _ in entries], errors)
    return facebook.your_posts_check_ins_to_df(reader, errors, validation=None), errors


def _rows(df: pd.DataFrame) -> list[list]:
    return df.values.tolist()


def test_a_list_of_posts_gives_one_row_each_newest_first():
    df, errors = _extract((_MEMBER, json.dumps([_post(_T1, "First post"), _post(_T2, "Second post", url=_URL)])))
    assert list(df.columns) == ["Title", "Post", "URL", "Timestamp"]
    assert _rows(df) == [[_TITLE, "Second post", _URL, _D2], [_TITLE, "First post", "", _D1]]
    assert errors == Counter()


def test_dict_entry_without_post_keys_keeps_todays_row():
    df, errors = _extract((_MEMBER, json.dumps([_post(_T1, "First post"), {}])))
    assert _rows(df) == [[_TITLE, "First post", "", _D1], ["", "", "", ""]]
    assert errors == Counter()


def test_absent_file_gives_an_empty_table_and_no_error():
    df, errors = _extract(("export/your_facebook_activity/posts/album/0.json", "{}"))
    assert df.empty
    assert errors == Counter()


def test_a_failure_while_reading_gives_an_empty_table_not_a_crash(monkeypatch):
    def _boom(self, pattern):
        raise RuntimeError("boom")

    monkeypatch.setattr(ZipArchiveReader, "json_all", _boom)
    df, errors = _extract((_MEMBER, json.dumps([_post(_T1, "First post")])))
    assert df.empty
    assert errors == Counter({"RuntimeError": 1})
