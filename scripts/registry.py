"""Validate city cards and build the public registry index."""

import argparse
import http.client
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit


CITY_ID = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
CARD_FILE = re.compile(rf"cities/({CITY_ID})\.json")
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DNS_TLD = r"(?:[a-z]{2,63}|xn--[a-z0-9](?:[a-z0-9-]{0,57}[a-z0-9])?)"
DNS_HOST = re.compile(rf"(?:{DNS_LABEL}\.)+{DNS_TLD}")
PLAY_PATH = re.compile(r"/(?:[A-Za-z0-9._~-]+/)*")
COMMIT = re.compile(r"[0-9a-f]{40}")
MAX_CARD = 64 * 1024
MAX_HTML = 1024 * 1024
MAX_URL = 2048
MAX_CARDS = 1000
MAX_INDEX = 2_000_000
INDEX_FILES = {1: "index.json", 2: "index-v2.json"}
GATEWAY_MODES = ("train", "bus", "ship")
GATEWAY_CODE = r"[A-Z0-9]+(?:-[A-Z0-9]+)*"
MAX_GATEWAYS = 128
MAX_FEED = 24 * 1024 * 1024
FEED_HOST = "cdn.jsdelivr.net"
FEED_PATH = "/gh/hagezi/dns-blocklists@latest/wildcard/tif-onlydomains.txt"
PAYMENT_FIELDS = {
    "cardnumber", "creditcard", "creditcardnumber", "cardexpiry", "cardexpiration",
    "cardholder", "cardholdername", "cvv", "cvc", "cvv2", "cvc2", "iban",
    "routingnumber", "bankaccountnumber",
}
BIDI_CONTROLS = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class Invalid(ValueError):
    """The submitted data fails a registry rule."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def parse_card(data):
    require(len(data) <= MAX_CARD, "card exceeds 64 KiB")

    def read_object(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON key")
        return result

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=read_object)
    except Invalid:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise Invalid("card must be a UTF-8 JSON object") from None


def fields(obj, required, optional=()):
    require(
        isinstance(obj, dict)
        and set(required) <= obj.keys() <= set(required) | set(optional),
        "unexpected or missing fields",
    )


def string(value, label, limit, *, allow_empty=False):
    require(
        isinstance(value, str)
        and (allow_empty or bool(value.strip()))
        and len(value) <= limit
        and not any(
            ord(ch) < 32 or 127 <= ord(ch) <= 159 or 0xD800 <= ord(ch) <= 0xDFFF
            or ch in BIDI_CONTROLS for ch in value
        ),
        f"invalid {label}",
    )


def matches(value, pattern, label, limit):
    string(value, label, limit)
    require(re.fullmatch(pattern, value) is not None, f"invalid {label}")


def https_url(value, *, play=False):
    string(value, "URL", MAX_URL)
    require(
        value.startswith("https://")
        and all(33 <= ord(ch) <= 126 for ch in value)
        and "\\" not in value,
        "expected an ASCII HTTPS URL",
    )
    try:
        parts = urlsplit(value)
    except ValueError:
        raise Invalid("invalid HTTPS URL") from None
    require(
        len(parts.netloc) <= 253
        and DNS_HOST.fullmatch(parts.netloc) is not None
        and not parts.netloc.endswith((".localhost", ".local", ".internal", ".home.arpa")),
        "expected a lowercase public DNS hostname without credentials or port",
    )
    require(not any(label.startswith("xn--") for label in parts.netloc.split(".")),
            "hostname may not use Punycode")
    if play:
        require(
            PLAY_PATH.fullmatch(parts.path) is not None
            and not {".", ".."}.intersection(parts.path.split("/"))
            and value == f"https://{parts.netloc}{parts.path}",
            "play must use a canonical slash-terminated path without query or fragment",
        )
    return parts


def validate_location(location, label):
    string(location["name"], f"{label} name", 100)
    for key, bound in (("lon", 180), ("lat", 90)):
        value = location[key]
        require(type(value) in (int, float) and -bound <= value <= bound, f"invalid {key}")


def validate_airports(airports):
    require(isinstance(airports, list) and len(airports) <= 32,
            "airports must be an array of up to 32 entries")
    seen = set()
    for airport in airports:
        fields(airport, ("icao", "name", "lon", "lat"), ("iata",))
        matches(airport["icao"], r"[A-Z]{4}", "ICAO code", 4)
        require(airport["icao"] not in seen, "duplicate ICAO in one city")
        seen.add(airport["icao"])
        validate_location(airport, "airport")
        if "iata" in airport:
            matches(airport["iata"], r"[A-Z]{3}", "IATA code", 3)


def validate_gateways(gateways):
    require(isinstance(gateways, list) and len(gateways) <= MAX_GATEWAYS,
            f"gateways must be an array of up to {MAX_GATEWAYS} entries")
    seen = set()
    for gateway in gateways:
        fields(gateway, ("mode", "code", "name", "lon", "lat"))
        require(gateway["mode"] in GATEWAY_MODES, "invalid gateway mode")
        matches(gateway["code"], GATEWAY_CODE, "gateway code", 24)
        identity = (gateway["mode"], gateway["code"])
        require(identity not in seen, "duplicate gateway code in one city and mode")
        seen.add(identity)
        validate_location(gateway, "gateway")


def validate_card(card, city_id=None):
    require(isinstance(card, dict) and type(card.get("version")) is int
            and card["version"] in INDEX_FILES, "expected card version 1 or 2")
    required = ("version", "id", "name", "play", "engine")
    optional = ("preview", "credits")
    if card["version"] == 1:
        fields(card, (*required, "airports"), optional)
    else:
        fields(card, required, (*optional, "airports", "gateways"))
    matches(card["id"], CITY_ID, "city ID", 48)
    require(city_id is None or card["id"] == city_id, "city ID must match its filename")
    string(card["name"], "city name", 80)
    https_url(card["play"], play=True)
    matches(card["engine"], r"[0-9a-f]{7,40}", "engine revision", 40)
    if "airports" in card:
        validate_airports(card["airports"])
    if "gateways" in card:
        validate_gateways(card["gateways"])
    require(card.get("airports") or card.get("gateways"), "city must declare at least one gateway")
    if "preview" in card:
        https_url(card["preview"])
    if "credits" in card:
        string(card["credits"], "credits", 240, allow_empty=True)


def city_path(name):
    match = CARD_FILE.fullmatch(name)
    require(match is not None and len(match[1]) <= 48, f"invalid city path {name!a}")
    return match[1]


def add_card(cards, path, data):
    city_id = city_path(path)
    try:
        card = parse_card(data)
        validate_card(card, city_id)
    except Invalid as error:
        raise Invalid(f"{path}: {error}") from None
    cards[city_id] = card


def airport_card(card):
    if card["version"] == 1:
        return card
    return {key: 1 if key == "version" else value
            for key, value in card.items() if key != "gateways"}


def index(cards, checked_at=None, *, version=1):
    require(len(cards) <= MAX_CARDS, "registry exceeds 1000 city cards")
    entries = [cards[city_id] for city_id in sorted(cards)]
    require(len({card["play"] for card in entries}) == len(entries), "duplicate play URL")
    if version == 1:
        entries = [airport_card(card) for card in entries if card.get("airports")]
    result = {"version": version, "cities": entries}
    if checked_at is not None:
        result["checkedAt"] = checked_at
    serialized = (json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    # PR and offline builds must leave room for the publisher's UTC stamp.
    # Measure with the same serializer, without assigning fake freshness to a local build.
    size = len(serialized)
    if checked_at is None:
        stamped = {**result, "checkedAt": "2000-01-01T00:00:00Z"}
        size = len((json.dumps(stamped, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    require(size <= MAX_INDEX, f"{INDEX_FILES[version]} exceeds 2,000,000 bytes")
    return serialized


def build_indexes(cards, checked_at=None):
    return {name: index(cards, checked_at, version=version)
            for version, name in INDEX_FILES.items()}


def write_indexes(root, indexes):
    staged = {}
    try:
        for name, serialized in indexes.items():
            with NamedTemporaryFile(dir=root, delete=False) as stream:
                staged[name] = Path(stream.name)
                stream.write(serialized)
        for name, path in staged.items():
            path.replace(root / name)
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)


def local_cards(root):
    directory = root / "cities"
    require(directory.is_dir() and not directory.is_symlink(), "cities must be a directory")
    cards = {}
    for path in directory.iterdir():
        if path.name == ".gitkeep":
            require(path.is_file() and not path.is_symlink() and path.stat().st_size == 0,
                    "cities/.gitkeep must be an empty regular file")
            continue
        require(path.is_file() and not path.is_symlink(), f"expected a regular file {path.name!a}")
        with path.open("rb") as stream:
            add_card(cards, f"cities/{path.name}", stream.read(MAX_CARD + 1))
    return cards


def git(*args):
    return subprocess.check_output(["git", *args])


def committed_cards(revision):
    cards = {}
    for record in git("ls-tree", "-r", "-t", "-z", revision, "--", "cities").split(b"\0"):
        if not record:
            continue
        info, raw_path = record.split(b"\t", 1)
        mode, kind, oid = info.split()
        path = raw_path.decode("utf-8", errors="backslashreplace")
        if path == "cities" and mode == b"040000" and kind == b"tree":
            continue
        require(mode == b"100644" and kind == b"blob", f"expected a regular file {path!a}")
        blob = oid.decode("ascii")
        if path == "cities/.gitkeep":
            require(git("cat-file", "-s", blob).strip() == b"0", "cities/.gitkeep must be empty")
            continue
        city_path(path)
        require(len(cards) < MAX_CARDS, "registry exceeds 1000 city cards")
        require(int(git("cat-file", "-s", blob)) <= MAX_CARD, f"{path}: card exceeds 64 KiB")
        add_card(cards, path, git("cat-file", "blob", blob))
    return cards


def public_addresses(host):
    addresses = []
    for family, kind, protocol, _, address in socket.getaddrinfo(
        host + ".", 443, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP
    ):
        ip = ipaddress.ip_address(address[0])
        public = ip.is_global and not ip.is_multicast and not ip.is_reserved
        if ip.version == 6:
            public = (public and ip in ipaddress.ip_network("2000::/3")
                      and ip.sixtofour is None and ip.ipv4_mapped is None)
        require(public, "hostname resolves to a non-public address")
        endpoint = (family, kind, protocol, address)
        if endpoint not in addresses:
            addresses.append(endpoint)
    require(bool(addresses), "hostname has no public address")
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    """Connect to a checked DNS result and verify TLS for the original hostname."""

    def __init__(self, host, addresses):
        super().__init__(host, timeout=4)
        self.addresses = addresses
        self.tls_context = ssl.create_default_context()

    def connect(self):
        last_error = None
        for family, kind, protocol, address in self.addresses:
            raw = socket.socket(family, kind, protocol)
            try:
                raw.settimeout(self.timeout)
                raw.connect(address)
                self.sock = self.tls_context.wrap_socket(raw, server_hostname=self.host)
                return
            except OSError as error:
                raw.close()
                last_error = error
        raise last_error


def fetch(host, path, addresses, media_types, limit):
    connection = PinnedHTTPS(host, addresses)
    try:
        connection.request("GET", path, headers={"Accept-Encoding": "identity", "User-Agent": "TyaicoonRegistry/1"})
        response = connection.getresponse()
        require(response.status == 200, f"expected HTTP 200, got {response.status}")
        content_type = response.headers.get_content_type()
        require(content_type in media_types, "unexpected response content type")
        require(response.headers.get("Content-Encoding", "identity").lower() == "identity",
                "unexpected response encoding")
        lengths = response.headers.get_all("Content-Length", [])
        transfer = response.headers.get_all("Transfer-Encoding", [])
        require(not transfer or (not lengths and transfer == ["chunked"]),
                "unexpected Transfer-Encoding")
        require(len(lengths) <= 1, "ambiguous Content-Length")
        if lengths:
            length = lengths[0]
            require(re.fullmatch(r"[0-9]{1,10}", length) and int(length) <= limit,
                    "response exceeds size limit")
        body = response.read(limit + 1)
        require(0 < len(body) <= limit, "empty or oversized response")
        require(not lengths or len(body) == int(lengths[0]), "incomplete response")
        return body
    finally:
        connection.close()


class CityPage(HTMLParser):
    """Check static signals without executing or loading page resources."""

    def __init__(self, play):
        super().__init__()
        self.play = play
        self.host = urlsplit(play).hostname
        self.found = False

    def check_target(self, value):
        value = value.strip()
        require("\\" not in value and not value.startswith("///")
                and not any(ord(ch) < 32 for ch in value),
                "page contains an unexpected form or base target")
        try:
            reference = urlsplit(value)
            require(not reference.scheme or (value.lower().startswith("https://") and reference.netloc),
                    "page contains an unexpected absolute form or base target")
            target = urlsplit(urljoin(self.play, value))
            same_origin = (
                target.scheme == "https"
                and target.hostname == self.host
                and target.port in (None, 443)
                and target.username is None
            )
        except ValueError:
            same_origin = False
        require(same_origin, "page contains an offsite form or base target")

    def handle_starttag(self, tag, attrs):
        values = {}
        for name, value in attrs:
            values.setdefault(name, value or "")
        if tag == "meta":
            self.found |= values.get("name") == "tyaicoon-city" and values.get("content") == "1"
            require(values.get("http-equiv", "").strip().lower() != "refresh",
                    "page contains a meta refresh")
        if tag in {"input", "select", "textarea"}:
            field_type = values.get("type", "").strip().lower()
            autocomplete = values.get("autocomplete", "").lower().split()
            field_names = {re.sub(r"[^a-z0-9]", "", values.get(key, "").lower()) for key in ("name", "id")}
            require(field_type != "password" and not set(autocomplete) & {"current-password", "new-password"},
                    "page contains a password input")
            require(not any(token.startswith("cc-") for token in autocomplete)
                    and not field_names & PAYMENT_FIELDS,
                    "page contains a payment input")
        if tag == "form" and "action" in values:
            self.check_target(values["action"])
        if tag in {"button", "input"} and "formaction" in values:
            self.check_target(values["formaction"])
        if tag == "base" and "href" in values:
            self.check_target(values["href"])
        if tag == "iframe":
            require("srcdoc" not in values, "page contains an inline frame document")


def verify_card(card):
    parts = https_url(card["play"], play=True)
    addresses = public_addresses(parts.netloc)
    html = fetch(parts.netloc, parts.path, addresses, {"text/html"}, MAX_HTML)
    page = CityPage(card["play"])
    page.feed(html.decode("utf-8", errors="replace"))
    page.close()
    require(page.found, "play page is missing the Tyaicoon opt-in marker")
    hosted = parse_card(fetch(parts.netloc, parts.path + "city.json", addresses,
                              {"application/json"}, MAX_CARD))
    validate_card(hosted)
    require(hosted == card, "deployed city.json differs from the submitted card")


def parse_denylist(data):
    require(len(data) <= MAX_FEED, "domain reputation feed exceeded the byte limit")
    try:
        lines = data.decode("utf-8").split("\n")
    except UnicodeError:
        raise Invalid("domain reputation feed contains invalid UTF-8") from None
    blocked = set()
    for number, line in enumerate(lines, start=1):
        domain = line.strip()
        if not domain or domain.startswith("#"):
            continue
        require(
            len(domain) <= 253 and (DNS_HOST.fullmatch(domain) or re.fullmatch(DNS_TLD, domain)),
            f"malformed domain reputation feed at line {number}",
        )
        blocked.add(domain)
    require(blocked, "domain reputation feed is empty")
    return blocked


def run_worker(command, *, payload=None, timeout, capture=False):
    return subprocess.run(
        [sys.executable, "-I", str(Path(__file__).resolve()), command],
        input=payload, stdout=subprocess.PIPE if capture else None,
        check=True, timeout=timeout,
    )


def reputation_domains():
    try:
        result = run_worker("_feed", timeout=45, capture=True)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        raise Invalid("domain reputation feed unavailable") from None
    return parse_denylist(result.stdout)


def blocked_host(host, blocked):
    labels = host.split(".")
    return any(".".join(labels[offset:]) in blocked for offset in range(len(labels)))


def check_candidate(card, blocked):
    city_id = card["id"]
    host = https_url(card["play"], play=True).netloc
    require(not blocked_host(host, blocked), f"{city_id}: play hostname is on the domain denylist")
    payload = json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        run_worker("_verify", payload=payload, timeout=25)
    except subprocess.TimeoutExpired:
        raise Invalid(f"{city_id}: deployment verification timed out") from None
    except subprocess.CalledProcessError:
        raise Invalid(f"{city_id}: deployment verification failed") from None


def verify_changed(old, new):
    changed = [new[city_id] for city_id in sorted(new) if old.get(city_id) != new[city_id]]
    if changed:
        blocked = reputation_domains()
        for card in changed:
            check_candidate(card, blocked)


def publish_index(root, cards):
    # Load and validate the feed before changing the current index.
    blocked = reputation_domains() if cards else set()
    approved = {}
    for city_id in sorted(cards):
        card = cards[city_id]
        try:
            check_candidate(card, blocked)
        except Invalid as error:
            print(f"Suspended {error}")
        else:
            approved[city_id] = card
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    write_indexes(root, build_indexes(approved, checked_at=timestamp))
    print(f"Published {len(approved)} city cards. Suspended {len(cards) - len(approved)}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate local city cards offline")
    commands.add_parser("publish", help="recheck all cities and write the public indexes")
    build = commands.add_parser("build", help="write both local indexes offline")
    build.add_argument("--check", action="store_true", help="require both indexes to be up to date")
    pr = commands.add_parser("pr", help="validate a proposed merge from Git objects")
    pr.add_argument("base")
    pr.add_argument("head")
    pr.add_argument("merge")
    commands.add_parser("_verify", help=argparse.SUPPRESS)
    commands.add_parser("_feed", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command == "_feed":
        addresses = public_addresses(FEED_HOST)
        data = fetch(FEED_HOST, FEED_PATH, addresses, {"text/plain"}, MAX_FEED)
        sys.stdout.buffer.write(data)
        return
    if args.command == "_verify":
        card = parse_card(sys.stdin.buffer.read(MAX_CARD + 1))
        validate_card(card)
        verify_card(card)
        return
    if args.command == "pr":
        for rev in (args.base, args.head, args.merge):
            require(COMMIT.fullmatch(rev), "expected a full SHA-1 revision")
        parents = git("show", "-s", "--format=%P", args.merge).decode("ascii").split()
        require(parents == [args.base, args.head], "merge revision does not match the workflow event")
        changed_index = git("diff", "--name-only", "-z", args.base, args.merge, "--", *INDEX_FILES.values())
        require(not changed_index, "public indexes are generated by the publication workflow")
        old, new = committed_cards(args.base), committed_cards(args.merge)
        build_indexes(new)
        verify_changed(old, new)
        print(f"Validated {len(new)} proposed city cards.")
        return
    root = Path(__file__).resolve().parents[1]
    cards = local_cards(root)
    indexes = build_indexes(cards)
    if args.command == "publish":
        publish_index(root, cards)
        return
    if args.command == "build":
        if args.check:
            for name, serialized in indexes.items():
                output = root / name
                require(output.is_file() and output.read_bytes() == serialized, f"{name} needs regeneration")
        else:
            write_indexes(root, indexes)
    print(f"Validated {len(cards)} city cards.")


if __name__ == "__main__":
    try:
        main()
    except (Invalid, OSError, http.client.HTTPException, subprocess.CalledProcessError) as error:
        # Keep server-controlled values from becoming GitHub workflow commands.
        print(f"Registry check failed: {str(error)!r}", file=sys.stderr)
        sys.exit(1)
