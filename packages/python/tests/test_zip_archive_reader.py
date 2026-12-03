"""Tests for ZipArchiveReader — member resolution, extraction, result types.

Per ADR-0026, ZipArchiveReader accepts a seekable binary file-like
(SeekableBinaryReader Protocol) — never a path string. Test fixtures use
io.BytesIO; production callers pass an AsyncFileAdapter directly.
"""

import io
import json
import zipfile
from collections import Counter

import pytest
import pandas as pd
from port.helpers.archive_set import ArchiveSet
from port.helpers.extraction_helpers import (
    ZipArchiveReader,
    member_matches,
    JsonExtractionResult,
    CsvExtractionResult,
    RawExtractionResult,
)


def _build_archive(*entries: tuple[str, str | bytes]) -> io.BytesIO:
    """Build an in-memory zip with the given (name, content) entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries:
            zf.writestr(name, content)
    buf.seek(0)
    return buf


@pytest.fixture
def sample_zip():
    """Build a fresh in-memory archive with known structure for testing.

    Returns (archive, members). The archive is a BytesIO satisfying
    SeekableBinaryReader. Each test gets its own fresh BytesIO so seek
    positions don't leak between tests.
    """
    archive = _build_archive(
        ("data/following.json", json.dumps({"relationships_following": []})),
        ("data/nested/following.json", json.dumps({"other": "data"})),
        ("data/foo_following.json", json.dumps({"wrong": "file"})),
        ("ratings.csv", "Title,Rating\nMovie A,5\nMovie B,3\n"),
        ("Bookmarks.html", "<html><body><a href='http://example.com'>Example</a></body></html>"),
        ("post_comments_1.json", json.dumps([{"comment": "one"}])),
        ("post_comments_2.json", json.dumps([{"comment": "two"}])),
    )
    members = [
        "data/following.json", "data/nested/following.json",
        "data/foo_following.json", "ratings.csv", "Bookmarks.html",
        "post_comments_1.json", "post_comments_2.json",
    ]
    return archive, members


class TestResolveMember:
    def test_exact_match(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("data/following.json") == "data/following.json"

    def test_suffix_match_unique(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("ratings.csv") == "ratings.csv"

    def test_suffix_match_path_boundary(self, sample_zip):
        """foo_following.json must NOT match following.json."""
        archive, members = sample_zip
        filtered = [m for m in members if m != "data/nested/following.json"]
        reader = ZipArchiveReader(archive, filtered, Counter())
        result = reader.resolve_member("following.json")
        assert result == "data/following.json"

    def test_no_match_returns_none(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("nonexistent.json") is None

    def test_ambiguous_match_returns_none_and_counts_error(self, sample_zip):
        """Multiple path-boundary matches → None + AmbiguousMemberMatch."""
        archive, members = sample_zip
        errors = Counter()
        reader = ZipArchiveReader(archive, members, errors)
        result = reader.resolve_member("following.json")
        assert result is None
        # The key names the *requested* name, never a member path: the counter
        # reaches the host log, so nothing from the participant's archive may
        # ride along in it.
        assert errors["AmbiguousMemberMatch(following.json)"] == 1
        assert not any("data/" in key for key in errors)

    def test_exact_match_wins_over_suffix(self):
        """When a file exists at top level AND nested, exact match wins."""
        archive = _build_archive(
            ("ratings.csv", "a,b\n1,2\n"),
            ("data/ratings.csv", "c,d\n3,4\n"),
        )
        members = ["ratings.csv", "data/ratings.csv"]
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("ratings.csv") == "ratings.csv"

    # Meta exports delivered through Google Drive spell an apostrophe in a
    # member name as an underscore (who_you_ve_followed.json); device
    # downloads keep the apostrophe. Extractors ask for the apostrophe form.
    def test_apostrophe_in_request_matches_underscore_member(self):
        archive = _build_archive(("connections/followers/who_you_ve_followed.json", "{}"))
        members = ["connections/followers/who_you_ve_followed.json"]
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("who_you've_followed.json") == members[0]
        assert reader.resolve_member("connections/followers/who_you've_followed.json") == members[0]

    def test_apostrophe_member_still_matches_apostrophe_request(self):
        archive = _build_archive(("connections/followers/who_you've_followed.json", "{}"))
        members = ["connections/followers/who_you've_followed.json"]
        reader = ZipArchiveReader(archive, members, Counter())
        assert reader.resolve_member("who_you've_followed.json") == members[0]

    def test_apostrophe_normalization_keeps_ambiguity_rule(self):
        """One spelling per part of a set is still two members → ambiguous."""
        archive = _build_archive(
            ("a/who_you've_followed.json", "{}"),
            ("b/who_you_ve_followed.json", "{}"),
        )
        members = ["a/who_you've_followed.json", "b/who_you_ve_followed.json"]
        errors = Counter()
        reader = ZipArchiveReader(archive, members, errors)
        assert reader.resolve_member("who_you've_followed.json") is None
        assert errors["AmbiguousMemberMatch(who_you've_followed.json)"] == 1

    def test_apostrophe_normalization_is_not_a_stem_match(self):
        """Dropping the apostrophe outright (who_youve_followed) is a different
        name and must not match — the rule is one substitution, not fuzziness."""
        archive = _build_archive(("who_youve_followed.json", "{}"))
        reader = ZipArchiveReader(archive, ["who_youve_followed.json"], Counter())
        assert reader.resolve_member("who_you've_followed.json") is None


@pytest.mark.parametrize(
    "member, name, expected",
    [
        ("a/b/c.json", "c.json", True),
        ("c.json", "c.json", True),
        ("x/who_you_ve_followed.json", "who_you've_followed.json", True),
        ("xc.json", "c.json", False),
        ("x/who_you've_followed.json", "who_you_ve_followed.json", False),
    ],
)
def test_member_matches_boundary_and_apostrophe(member, name, expected):
    assert member_matches(member, name) is expected


def test_resolve_member_precedence_unchanged():
    errors = Counter()
    members = ["c.json", "a/c.json", "b/c.json"]
    reader = ZipArchiveReader(_build_archive(*[(m, "{}") for m in members]), members, errors)
    assert reader.resolve_member("c.json") == "c.json"
    assert not errors

    errors = Counter()
    members = ["x/who_you've_followed.json", "x/who_you_ve_followed.json"]
    reader = ZipArchiveReader(_build_archive(*[(m, "{}") for m in members]), members, errors)
    assert reader.resolve_member("who_you've_followed.json") is None
    assert errors["AmbiguousMemberMatch(who_you've_followed.json)"] == 1


class TestJsonExtraction:
    def test_found(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        result = reader.json("data/following.json")
        assert result.found is True
        assert result.data == {"relationships_following": []}
        assert result.member_path == "data/following.json"

    def test_not_found(self, sample_zip):
        archive, members = sample_zip
        errors = Counter()
        reader = ZipArchiveReader(archive, members, errors)
        result = reader.json("nonexistent.json")
        assert result.found is False
        assert result.data == {}
        assert result.member_path is None
        assert errors.get("FileNotFoundInZipError", 0) == 0

    def test_malformed_json(self):
        archive = _build_archive(("bad.json", "not valid json {{{"))
        errors = Counter()
        reader = ZipArchiveReader(archive, ["bad.json"], errors)
        result = reader.json("bad.json")
        assert result.found is True
        assert result.data == {}
        assert errors["JSONDecodeError"] > 0


class TestCsvExtraction:
    def test_found(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        result = reader.csv("ratings.csv")
        assert result.found is True
        assert isinstance(result.data, pd.DataFrame)
        assert len(result.data) == 2

    def test_not_found(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        result = reader.csv("nonexistent.csv")
        assert result.found is False
        assert result.data.empty


class TestRawExtraction:
    def test_found(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        result = reader.raw("Bookmarks.html")
        assert result.found is True
        assert b"Example" in result.data.getvalue()

    def test_not_found(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        result = reader.raw("nonexistent.html")
        assert result.found is False
        assert result.data.getvalue() == b""


class TestJsonAll:
    def test_matches_multiple(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        results = reader.json_all(r"post_comments_\d+\.json$")
        assert len(results) == 2
        assert all(r.found for r in results)

    def test_sorted_lexicographically(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        results = reader.json_all(r"post_comments_\d+\.json$")
        paths = [r.member_path for r in results]
        assert paths == sorted(paths)

    def test_no_matches(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        results = reader.json_all(r"nonexistent_\d+\.json$")
        assert results == []


def _named_part(name: str, entries: list[tuple[str, str | bytes]]) -> io.BytesIO:
    """Build an in-memory zip part with a `.name` attribute, as ArchiveSet expects."""
    buf = _build_archive(*entries)
    buf.name = name
    return buf


class TestArchiveSetSource:
    """ZipArchiveReader accepts an ArchiveSet (ArchiveSource) in place of a
    single SeekableBinaryReader, resolving members across parts."""

    def test_json_and_raw_resolve_members_from_both_parts(self):
        part1 = _named_part("a-1.zip", [("data/following.json", json.dumps({"a": 1}))])
        part2 = _named_part("a-2.zip", [("Bookmarks.html", "<html>hi</html>")])
        archive = ArchiveSet([part1, part2])
        reader = ZipArchiveReader(archive, archive.members, Counter())

        json_result = reader.json("data/following.json")
        assert json_result.found is True
        assert json_result.data == {"a": 1}

        raw_result = reader.raw("Bookmarks.html")
        assert raw_result.found is True
        assert b"hi" in raw_result.data.getvalue()

    def test_duplicate_members_across_parts_merged_into_errors(self):
        part1 = _named_part("a-1.zip", [("Takeout/archive_browser.html", "ONE")])
        part2 = _named_part("a-2.zip", [("Takeout/archive_browser.html", "TWO")])
        archive = ArchiveSet([part1, part2])
        errors = Counter()
        reader = ZipArchiveReader(archive, archive.members, errors)
        assert errors["DuplicateMemberAcrossParts"] == 1
        result = reader.raw("Takeout/archive_browser.html")
        assert result.data.getvalue() == b"ONE"

    def test_member_size_resolves_like_a_read(self):
        archive_set = ArchiveSet([_named_part("takeout-001.zip", [("Takeout/Chrome/History.json", "[]")])])
        errors: Counter = Counter()
        reader = ZipArchiveReader(archive_set, archive_set.members, errors)
        assert reader.member_size("Chrome/History.json") == 2
        assert reader.member_size("Chrome/Absent.json") is None
        assert errors == Counter()


class TestMemberGuardIntegration:
    """An oversized member is a counted error, not an exception escaping
    through ZipArchiveReader's public methods."""

    def test_oversized_member_counted_not_raised(self, monkeypatch):
        import port.helpers.archive_set as archive_set_mod

        monkeypatch.setattr(archive_set_mod, "MAX_MEMBER_UNCOMPRESSED_BYTES", 4)
        part = _named_part("a-1.zip", [("big.json", json.dumps({"k": "v" * 20}))])
        archive = ArchiveSet([part])
        errors = Counter()
        reader = ZipArchiveReader(archive, archive.members, errors)

        result = reader.json("big.json")

        assert result.found is True
        assert result.data == {}
        assert errors["MemberTooLargeError"] == 1


def _make_reader(entries: list[tuple[str, str | bytes]]) -> ZipArchiveReader:
    """Build a ZipArchiveReader over a fresh in-memory archive with the given entries."""
    archive = _build_archive(*entries)
    members = [name for name, _ in entries]
    return ZipArchiveReader(archive, members, Counter())


class TestOpenMember:
    def test_open_member_yields_stream_for_resolved_member(self):
        reader = _make_reader([("Takeout/data/file.txt", b"content")])
        with reader.open_member("file.txt") as stream:
            assert stream is not None
            assert stream.read() == b"content"

    def test_open_member_yields_none_when_unresolvable(self):
        reader = _make_reader([("Takeout/data/file.txt", b"content")])
        with reader.open_member("missing.txt") as stream:
            assert stream is None


class TestMultipleReads:
    """Successive ZipFile contexts on the same archive object work
    (mirrors AsyncFileAdapter reuse across member accesses).
    """

    def test_multiple_reads_from_same_archive(self, sample_zip):
        archive, members = sample_zip
        reader = ZipArchiveReader(archive, members, Counter())
        r1 = reader.json("data/following.json")
        r2 = reader.csv("ratings.csv")
        assert r1.found and r2.found


class TestRawAll:
    """raw_all mirrors json_all for raw members: pattern-matched, sorted, and
    read through the same guarded path as raw()."""

    def test_matches_sorted_lexicographically(self):
        reader = _make_reader([
            ("x/post_comments_2.html", b"<p>two</p>"),
            ("x/post_comments_10.html", b"<p>ten</p>"),
            ("x/post_comments_1.html", b"<p>one</p>"),
            ("x/post_comments.json", b"{}"),
        ])
        results = reader.raw_all(r"(^|/)post_comments_\d+\.html$")
        assert [r.member_path for r in results] == [
            "x/post_comments_1.html", "x/post_comments_10.html", "x/post_comments_2.html",
        ]
        assert all(r.found for r in results)
        assert [r.data.read() for r in results] == [b"<p>one</p>", b"<p>ten</p>", b"<p>two</p>"]

    def test_no_matches_returns_empty_list(self):
        reader = _make_reader([("x/post_comments.json", b"{}")])
        assert reader.raw_all(r"\.html$") == []

    def test_oversized_member_counted_not_raised(self, monkeypatch):
        import port.helpers.archive_set as archive_set_mod

        monkeypatch.setattr(archive_set_mod, "MAX_MEMBER_UNCOMPRESSED_BYTES", 4)
        part = _named_part("a-1.zip", [("likes_1.html", "<p>" + "x" * 40 + "</p>")])
        archive = ArchiveSet([part])
        errors = Counter()
        reader = ZipArchiveReader(archive, archive.members, errors)

        results = reader.raw_all(r"likes_\d+\.html$")

        assert len(results) == 1
        assert results[0].found is True
        assert results[0].data.read() == b""
        assert errors["MemberTooLargeError"] == 1


_CHUNKY_ELEMENT = {"k": "v" * 50, "nested": {"list": [1, 2, {"x": "]}[{\\\""}]}}


def _chunky_payload(count: int = 20) -> bytes:
    return json.dumps([{**_CHUNKY_ELEMENT, "n": i} for i in range(count)]).encode()


class _CountingStream(io.BytesIO):
    """A BytesIO that records the size argument of every read call."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.read_sizes: list[int] = []

    def read(self, size: int | None = -1) -> bytes:
        self.read_sizes.append(-1 if size is None else size)
        return super().read(size)


class TestIterJsonArray:
    def test_iter_json_array_yields_elements_in_order(self):
        from port.helpers.extraction_helpers import iter_json_array

        stream = io.BytesIO(b'[{"a": 1}, {"a": 2}, 3, "x", [4]]')
        assert list(iter_json_array(stream)) == [{"a": 1}, {"a": 2}, 3, "x", [4]]

    @pytest.mark.parametrize("chunk_size", (1, 2, 7, 64))
    def test_iter_json_array_across_chunk_boundaries(self, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        payload = _chunky_payload()
        assert list(iter_json_array(io.BytesIO(payload), chunk_size)) == json.loads(payload)

    @pytest.mark.parametrize("chunk_size", (1, 2, 3))
    def test_iter_json_array_numbers_split_across_chunks(self, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        stream = io.BytesIO(b"[1, 23, 456, true, 7.5, null]")
        assert list(iter_json_array(stream, chunk_size)) == [1, 23, 456, True, 7.5, None]

    @pytest.mark.parametrize("payload", (b"[1 2]", b"[1, ]", b"[1,"))
    def test_iter_json_array_missing_separator_or_trailing_comma_raises(self, payload):
        from port.helpers.extraction_helpers import iter_json_array

        seen = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(io.BytesIO(payload)):
                seen.append(item)
        assert seen == [1]

    def test_iter_json_array_one_large_element_is_read_in_growing_steps(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = json.dumps({"blob": "x" * (2 * 1024 * 1024)}).encode()
        stream = _CountingStream(payload)
        records = list(iter_json_array(stream, chunk_size=1024))
        assert len(records) == 1
        assert len(records[0]["blob"]) == 2 * 1024 * 1024
        assert len(stream.read_sizes) < 40
        assert -1 not in stream.read_sizes

    def test_iter_json_array_keeps_multibyte_characters_whole(self):
        from port.helpers.extraction_helpers import iter_json_array

        stream = io.BytesIO('[{"name": "Café ☆ 日本"}]'.encode())
        assert list(iter_json_array(stream, chunk_size=1)) == [{"name": "Café ☆ 日本"}]

    def test_iter_json_array_skips_a_byte_order_mark_and_whitespace(self):
        from port.helpers.extraction_helpers import iter_json_array

        stream = io.BytesIO(b'\xef\xbb\xbf \n[ {"a": 1} ,\n {"a": 2} ]\n')
        assert list(iter_json_array(stream)) == [{"a": 1}, {"a": 2}]

    @pytest.mark.parametrize("payload", (b"[]", b"", b"  \n"))
    def test_iter_json_array_of_an_empty_array_or_stream_yields_nothing(self, payload):
        from port.helpers.extraction_helpers import iter_json_array

        assert list(iter_json_array(io.BytesIO(payload))) == []

    def test_iter_json_array_top_level_object_is_one_record(self):
        from port.helpers.extraction_helpers import iter_json_array

        assert list(iter_json_array(io.BytesIO(b'{"label_values": []}'))) == [{"label_values": []}]

    def test_iter_json_array_truncated_input_raises_after_the_complete_elements(self):
        from port.helpers.extraction_helpers import iter_json_array

        collected = []
        with pytest.raises(ValueError):
            for item in iter_json_array(io.BytesIO(b'[{"a": 1}, {"a": 2')):
                collected.append(item)
        assert collected == [{"a": 1}]

    def test_iter_json_array_reads_no_further_than_it_must(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = _chunky_payload(200)
        stream = io.BytesIO(payload)
        iterator = iter_json_array(stream, chunk_size=64)
        next(iterator)
        assert stream.tell() < len(payload) // 2

    @staticmethod
    def _tail() -> str:
        return ", ".join(json.dumps({"n": i, "k": "v" * 50}) for i in range(20000))

    def test_iter_json_array_malformed_element_is_reported_within_the_limit(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = ('[{"a": 1}, {"a": 2 x}, ' + self._tail() + "]").encode()
        stream = _CountingStream(payload)
        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(stream, chunk_size=64, max_element_chars=4096):
                collected.append(item)
        assert collected == [{"a": 1}]
        assert stream.tell() < 2 * 4096
        assert max(stream.read_sizes) <= 4096
        assert -1 not in stream.read_sizes

    def test_iter_json_array_number_followed_by_junk_is_reported_within_the_limit(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = ("[1, 2x, " + self._tail() + "]").encode()
        stream = _CountingStream(payload)
        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(stream, chunk_size=64, max_element_chars=4096):
                collected.append(item)
        assert collected == [1]
        assert stream.tell() < 2 * 4096

    def test_iter_json_array_element_over_the_limit_is_refused(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = json.dumps([{"a": 1}, {"big": "x" * 10000}, {"a": 3}]).encode()
        stream = _CountingStream(payload)
        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(stream, chunk_size=64, max_element_chars=4096):
                collected.append(item)
        assert collected == [{"a": 1}]
        assert stream.tell() < 2 * 4096

    @pytest.mark.parametrize("chunk_size", (1, 64, 5000))
    def test_iter_json_array_element_under_the_limit_is_read(self, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        payload = json.dumps([{"a": 1}, {"big": "x" * 3000}, {"a": 3}]).encode()
        stream = io.BytesIO(payload)
        assert list(iter_json_array(stream, chunk_size, max_element_chars=4096)) == json.loads(payload)

    def test_iter_json_array_top_level_object_over_the_limit_is_refused(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = json.dumps({"big": "x" * 10000}).encode()
        stream = _CountingStream(payload)
        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(stream, chunk_size=64, max_element_chars=4096):
                collected.append(item)
        assert collected == []
        assert stream.tell() < 2 * 4096

    def test_iter_json_array_default_limit(self):
        import port.helpers.extraction_helpers as eh

        assert eh.MAX_JSON_ELEMENT_CHARS == 4 * 1024 * 1024

    @pytest.mark.parametrize("chunk_size", (1, 2, 64))
    def test_iter_json_array_trailing_data_after_the_array_raises(self, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(io.BytesIO(b'[{"a": 1}, {"a": 2}] x'), chunk_size):
                collected.append(item)
        assert collected == [{"a": 1}, {"a": 2}]

    def test_iter_json_array_trailing_data_after_an_empty_array_raises(self):
        from port.helpers.extraction_helpers import iter_json_array

        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(io.BytesIO(b"[]garbage")):
                collected.append(item)
        assert collected == []

    @pytest.mark.parametrize("chunk_size", (1, 64))
    def test_iter_json_array_second_top_level_value_raises(self, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        collected = []
        with pytest.raises(json.JSONDecodeError):
            for item in iter_json_array(io.BytesIO(b'{"a": 1}{"a": 2}'), chunk_size):
                collected.append(item)
        assert collected == [{"a": 1}]

    @pytest.mark.parametrize("chunk_size", (1, 64))
    @pytest.mark.parametrize(
        "payload, expected",
        (
            (b'[{"a": 1}]\n\n  \t\r\n', [{"a": 1}]),
            (b'{"a": 1}\n', [{"a": 1}]),
            (b"[] \n", []),
        ),
    )
    def test_iter_json_array_trailing_whitespace_is_not_an_error(self, payload, expected, chunk_size):
        from port.helpers.extraction_helpers import iter_json_array

        assert list(iter_json_array(io.BytesIO(payload), chunk_size)) == expected

    def test_iter_json_array_long_trailing_whitespace_is_read_in_bounded_steps(self):
        from port.helpers.extraction_helpers import iter_json_array

        payload = b'[{"a": 1}]' + b" \n" * 100000
        stream = _CountingStream(payload)
        assert list(iter_json_array(stream, chunk_size=64)) == [{"a": 1}]
        assert max(stream.read_sizes) <= 64
        assert -1 not in stream.read_sizes
        assert stream.tell() == len(payload)


class TestJsonRecords:
    def test_json_records_member_with_trailing_data_keeps_its_records_and_counts_once(self):
        reader = _make_reader([("a.json", b'[{"a": 1}, {"a": 2}]garbage')])
        assert list(reader.json_records("a.json")) == [{"a": 1}, {"a": 2}]
        assert reader.errors == Counter({"JSONDecodeError": 1})

    def test_json_records_member_with_a_malformed_record_keeps_earlier_records_and_counts_once(self):
        reader = _make_reader([("a.json", b'[{"a": 1}, {"a": 2 x}, {"a": 3}]')])
        assert list(reader.json_records("a.json")) == [{"a": 1}]
        assert reader.errors == Counter({"JSONDecodeError": 1})

    def test_json_records_missing_member_yields_nothing_and_counts_nothing(self):
        errors = Counter()
        archive = _build_archive(("a.json", b"[1]"))
        reader = ZipArchiveReader(archive, ["a.json"], errors)
        assert list(reader.json_records("missing.json")) == []
        assert errors == Counter()

    def test_json_records_resolves_a_suffix_and_the_apostrophe_spelling(self):
        reader = _make_reader([("x/who_you_ve_followed.json", b'[{"a": 1}]')])
        assert list(reader.json_records("who_you've_followed.json")) == [{"a": 1}]

    def test_json_records_broken_member_counts_once_and_keeps_earlier_records(self):
        reader = _make_reader([("a.json", b'[{"a": 1}, {')])
        assert list(reader.json_records("a.json")) == [{"a": 1}]
        assert reader.errors == Counter({"JSONDecodeError": 1})

    def test_json_records_all_reads_members_in_path_order(self):
        reader = _make_reader([
            ("p/likes_2.json", b'[{"n": 2}]'),
            ("p/likes_1.json", b'[{"n": 1}]'),
        ])
        assert list(reader.json_records_all(r"(^|/)likes_\d+\.json$")) == [{"n": 1}, {"n": 2}]

    def test_json_records_all_goes_on_after_a_broken_member(self):
        reader = _make_reader([
            ("p/likes_1.json", b'[{"n": 1}, {"n"'),
            ("p/likes_2.json", b'[{"n": 2}]'),
        ])
        records = list(reader.json_records_all(r"(^|/)likes_\d+\.json$"))
        assert records == [{"n": 1}, {"n": 2}]
        assert reader.errors == Counter({"JSONDecodeError": 1})

    def test_json_records_over_an_archive_set(self):
        part1 = _named_part("a-1.zip", [("x/other.json", b"[]")])
        part2 = _named_part("a-2.zip", [("x/likes_1.json", b'[{"n": 1}]')])
        archive = ArchiveSet([part1, part2])
        reader = ZipArchiveReader(archive, archive.members, Counter())
        assert list(reader.json_records("likes_1.json")) == [{"n": 1}]
