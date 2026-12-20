import contextlib
import copy
import io
import http.client
import json
import socket
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import registry


FIXTURE = Path(__file__).parent / "fixtures" / "example.json"
PUBLIC = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.215.14", 443))


def example():
    return json.loads(FIXTURE.read_bytes())


class CardTests(unittest.TestCase):
    def test_accepts_fixture_and_optional_fields(self):
        card = example()
        registry.validate_card(card, "sample-city")
        card.pop("credits")
        card["airports"][0].pop("iata")
        registry.validate_card(card)

    def test_rejects_bad_schema(self):
        for key, value in {
            "version": True,
            "id": "Sample",
            "name": "\u202efake",
            "engine": "DEADBEEF",
            "credits": "x" * 241,
            "extra": False,
            "airports": [],
        }.items():
            with self.subTest(key=key):
                card = example()
                card[key] = value
                with self.assertRaises(registry.Invalid):
                    registry.validate_card(card)
        with self.assertRaises(registry.Invalid):
            registry.validate_card(example(), "wrong-filename")

    def test_rejects_invalid_coordinates_and_codes(self):
        for key, value in [
            ("lon", float("nan")), ("lat", float("inf")), ("lon", True), ("lon", 181),
            ("lat", -91), ("lat", "43.1"), ("icao", "zzAA"), ("iata", "zaa"),
        ]:
            with self.subTest(key=key, value=value):
                card = example()
                card["airports"][0][key] = value
                with self.assertRaises(registry.Invalid):
                    registry.validate_card(card)

    def test_rejects_duplicate_airports_only_within_one_city(self):
        card = example()
        other = dict(card, id="other", play="https://games.example.com/other/")
        self.assertIn(b'"id": "other"', registry.index({card["id"]: card, other["id"]: other}))
        card["airports"].append(card["airports"][0])
        with self.assertRaises(registry.Invalid):
            registry.validate_card(card)

    def test_rejects_duplicate_json_keys(self):
        with self.assertRaises(registry.Invalid):
            registry.parse_card(b'{"airports":[{"icao":"ZZAA","icao":"ZZAB"}]}')

    def test_rejects_noncanonical_play_urls(self):
        for url in [
            "http://example.org/", "https://EXAMPLE.org/", "https://user@example.org/",
            "https://example.org:443/", "https://example.org/a", "https://example.org/?",
            "https://example.org/#", "https://example.org//", "https://example.org/a/../",
            "https://example.org/%2E/", "https://example.org/\\/", "https://127.0.0.1/",
            "https://xn--bad-label.example.org/", "https://127.0.0.0x1/", "https://[::1]/", "https://example.local/",
        ]:
            with self.subTest(url=url), self.assertRaises(registry.Invalid):
                registry.https_url(url, play=True)


class IndexTests(unittest.TestCase):
    def test_empty_and_sorted_index(self):
        self.assertEqual(json.loads(registry.index({})), {"version": 1, "cities": []})
        first = dict(example(), id="aaa", play="https://example.org/aaa/")
        second = dict(example(), id="bbb", play="https://example.org/bbb/")
        data = registry.index({"bbb": second, "aaa": first})
        self.assertEqual(json.loads(data)["cities"], [first, second])
        self.assertTrue(data.endswith(b"\n"))

    def test_rejects_duplicate_play_and_oversize_index(self):
        card = example()
        with self.assertRaises(registry.Invalid):
            registry.index({"sample-city": card, "another": dict(card, id="another")})
        with patch.object(registry, "MAX_INDEX", 15), self.assertRaises(registry.Invalid):
            registry.index({"sample-city": card})

    def test_rejects_symlink_and_nested_entry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cities = root / "cities"
            cities.mkdir()
            (cities / "sample-city.json").symlink_to(FIXTURE.resolve())
            with self.assertRaises(registry.Invalid):
                registry.local_cards(root)
            (cities / "sample-city.json").unlink()
            (cities / "nested").mkdir()
            with self.assertRaises(registry.Invalid):
                registry.local_cards(root)

    def test_git_requires_a_regular_city_blob(self):
        for record in [b"120000 blob bdfa\tcities/sample-city.json\0",
                       b"040000 tree bdfa\tcities/nested\0",
                       b"100755 blob bdfa\tcities/sample-city.json\0",
                       b"100644 blob bdfa\tcities/../x.json\0"]:
            with self.subTest(record=record), patch.object(registry, "git", return_value=record):
                with self.assertRaises(registry.Invalid):
                    registry.committed_cards("a" * 40)

    def test_checks_only_added_and_changed_cards(self):
        card = example()
        added = dict(card, id="new-city")
        changed = dict(card, id="edited-city")
        before = {"sample-city": card, "edited-city": changed, "removed-city": card}
        after = {"sample-city": copy.deepcopy(card), "new-city": added,
                 "edited-city": dict(changed, name="Edited City")}
        with patch.object(registry, "reputation_domains", return_value=set()) as reputation:
            with patch.object(registry.subprocess, "run") as verify:
                registry.verify_changed(before, after)
        reputation.assert_called_once_with()
        checked = [json.loads(call.kwargs["input"])["id"] for call in verify.call_args_list]
        self.assertEqual(checked, ["edited-city", "new-city"])


class FetchTests(unittest.TestCase):
    def test_rejects_mixed_public_and_nonpublic_dns_answers(self):
        for address in ["127.0.0.1", "169.254.169.254", "10.0.0.20", "100.64.1.1", "224.1.1.1"]:
            private = PUBLIC[:4] + ((address, 443),)
            with self.subTest(address=address), patch.object(registry.socket, "getaddrinfo", return_value=[PUBLIC, private]):
                with self.assertRaises(registry.Invalid):
                    registry.public_addresses("example.org")

    def test_rejects_ipv4_mapped_ipv6_dns_answers(self):
        for address in ("::ffff:127.0.0.1", "::ffff:93.184.215.14"):
            endpoint = (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443, 0, 0))
            with self.subTest(address=address), patch.object(registry.socket, "getaddrinfo", return_value=[endpoint]):
                with self.assertRaises(registry.Invalid):
                    registry.public_addresses("example.org")

    def test_dns_lookup_is_absolute_and_connection_uses_pinned_address(self):
        with patch.object(registry.socket, "getaddrinfo", return_value=[PUBLIC]) as lookup:
            addresses = registry.public_addresses("example.org")
        self.assertEqual(lookup.call_args.args[0], "example.org.")
        connection = registry.PinnedHTTPS("example.org", addresses)
        connection.tls_context = Mock()
        with patch.object(registry.socket, "socket") as make_socket:
            connection.connect()
        make_socket.return_value.connect.assert_called_once_with(PUBLIC[4])
        connection.tls_context.wrap_socket.assert_called_once_with(make_socket.return_value,
                                                                  server_hostname="example.org")

    def test_rejects_redirect_mismatched_mime_and_oversized_body(self):
        for status, media, body in [(301, "text/html", b"<h1>Moved</h1>"),
                                     (200, "text/plain", b"x"),
                                     (200, "text/html", b"x" * 21)]:
            reply = Mock(spec=http.client.HTTPResponse)
            reply.status = status
            reply.headers = Message()
            reply.headers["Content-Type"] = media
            reply.read.return_value = body
            with self.subTest(status=status, media=media), patch.object(registry, "PinnedHTTPS") as connection:
                connection.return_value.getresponse.return_value = reply
                with self.assertRaises(registry.Invalid):
                    registry.fetch("example.org", "/", [PUBLIC], {"text/html"}, 20)
                connection.return_value.close.assert_called_once()

    def test_full_hosted_card_must_match(self):
        card = example()
        for hosted in [card, dict(card, name="Different city")]:
            with patch.object(registry, "public_addresses", return_value=[PUBLIC]) as resolve:
                with patch.object(registry, "fetch", side_effect=[b'<meta name="tyaicoon-city" content="1">', json.dumps(hosted).encode()]) as fetch:
                    if hosted == card:
                        registry.verify_card(card)
                    else:
                        with self.assertRaises(registry.Invalid):
                            registry.verify_card(card)
                resolve.assert_called_once_with("games.example.com")
            paths = [call.args[1] for call in fetch.call_args_list]
            self.assertEqual(paths, ["/sample-city/", "/sample-city/city.json"])

    def test_requires_an_html_opt_in_marker(self):
        for html in [b"<html>", b'<!-- <meta name="tyaicoon-city" content="1"> -->']:
            with patch.object(registry, "public_addresses", return_value=[PUBLIC]):
                with patch.object(registry, "fetch", return_value=html) as fetch:
                    with self.assertRaisesRegex(registry.Invalid, "opt-in marker"):
                        registry.verify_card(example())
                    self.assertEqual(fetch.call_count, 1)


    def test_rejects_sensitive_html_without_requesting_the_manifest(self):
        for snippet in [
            '<input type="PASSWORD">', '<input autocomplete="new-password">',
            '<input autocomplete="section-donation cc-number">', '<input name="card-number">',
            '<meta http-equiv=" Refresh " content="0;url=https://another.example/">',
            '<form action="//another.example/">', '<form action="https:///another.example/">',
            '<button formaction="https://another.example/">',
            '<base href="https://another.example/">', '<iframe srcdoc="inline"></iframe>',
        ]:
            with self.subTest(snippet=snippet):
                card = example()
                html = ('<meta name="tyaicoon-city" content="1">' + snippet).encode()
                with patch.object(registry, "public_addresses", return_value=[PUBLIC]):
                    with patch.object(registry, "fetch", return_value=html) as fetch:
                        with self.assertRaises(registry.Invalid):
                            registry.verify_card(card)
                        self.assertEqual(fetch.call_count, 1)

    def test_allows_same_origin_and_relative_form_targets(self):
        page = registry.CityPage(example()["play"])
        page.feed('<form action="/apply"><button formaction="search"></button></form>')
        page.feed('<form action="https://games.example.com:443/apply"></form>')
        page.close()


class ReputationTests(unittest.TestCase):
    def test_matches_exact_domains_and_ancestors_only(self):
        blocked = registry.parse_denylist(b"# description\nblocked.example\nmalware.example\n")
        for host in ["blocked.example", "deep.blocked.example", "a.b.malware.example"]:
            self.assertTrue(registry.blocked_host(host, blocked))
        for host in ["notblocked.example", "blocked.example.other.example", "example"]:
            self.assertFalse(registry.blocked_host(host, blocked))

    def test_rejects_invalid_or_empty_feed(self):
        for data in [b"", b"# comment\n", b"<html>failure</html>", b"good.example\nbad line",
                     b"127.0.0.1\n", b"\xff"]:
            with self.subTest(data=data), self.assertRaises(registry.Invalid):
                registry.parse_denylist(data)

    def test_blocked_city_never_reaches_network_verifier(self):
        with patch.object(registry, "run_worker") as worker:
            with self.assertRaisesRegex(registry.Invalid, "denylist"):
                registry.check_candidate(example(), {"example.com"})
        worker.assert_not_called()

    def test_unchanged_cards_do_not_download_feed_in_pull_requests(self):
        cards = {"sample-city": example()}
        with patch.object(registry, "reputation_domains") as feed:
            registry.verify_changed(cards, copy.deepcopy(cards))
        feed.assert_not_called()

    def test_publish_suspends_failed_candidates_and_reports_freshness(self):
        card = example()
        blocked = dict(card, id="blocked-city", play="https://bad.example/")
        with tempfile.TemporaryDirectory() as temporary, contextlib.redirect_stdout(io.StringIO()):
            root = Path(temporary)
            with patch.object(registry, "reputation_domains", return_value={"bad.example"}):
                with patch.object(registry, "run_worker") as worker:
                    registry.publish_index(root, {"sample-city": card, "blocked-city": blocked})
            worker.assert_called_once()
            snapshot = json.loads((root / "index.json").read_bytes())
        self.assertEqual(snapshot["cities"], [card])
        self.assertRegex(snapshot["checkedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_empty_registry_publishes_without_a_network_request(self):
        with tempfile.TemporaryDirectory() as temporary, contextlib.redirect_stdout(io.StringIO()):
            root = Path(temporary)
            with patch.object(registry, "reputation_domains") as reputation:
                registry.publish_index(root, {})
            reputation.assert_not_called()
            self.assertEqual(json.loads((root / "index.json").read_bytes())["cities"], [])

    def test_failed_feed_preserves_previous_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            published = root / "index.json"
            published.write_bytes(b"previous")
            with patch.object(registry, "reputation_domains", side_effect=registry.Invalid("feed unavailable")):
                with self.assertRaises(registry.Invalid):
                    registry.publish_index(root, {"sample-city": example()})
            self.assertEqual(published.read_bytes(), b"previous")
