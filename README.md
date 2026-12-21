# Tyaicoon city registry

The registry publishes cards for independently hosted, opt-in Tyaicoon cities. A city hosts and updates its own game. Both public indexes are sorted by city ID.

| Index | Content |
| --- | --- |
| [Version 1](https://raw.githubusercontent.com/shalenchanka/Tyaicoon-cities/published/index.json) | Airport cities for existing clients. Every entry has the version 1 shape, including cities that submit version 2 cards with airports. |
| [Version 2](https://raw.githubusercontent.com/shalenchanka/Tyaicoon-cities/published/index-v2.json) | The submitted version 1 or 2 card for every approved city, including cities served only by train, bus or ship. Clients opt in by requesting this file and accepting both card versions. |

See [player safety and removal](SECURITY.md) before joining. The [engine guide](https://github.com/shalenchanka/Tyaicoon/blob/main/docs/CITY-CARD.md) describes the city-card command.

## Register a city

1. Deploy the opted-in build at a stable HTTPS URL ending in a slash. Its HTML must include `<meta name="tyaicoon-city" content="1">`.
2. Publish the exact card as `city.json` relative to the play URL. For example, a build at `https://games.example.com/sample-city/` would publish `https://games.example.com/sample-city/city.json`. Serve both directly with HTTP 200. Use `text/html` for the game and `application/json` for the card.
3. Add that same card as `cities/<id>.json` and open a pull request. Confirm that you control the deployment or have the publisher's permission. Update the deployed card first whenever you edit the registry entry.
4. An owner reviews the submission before merging it. The publication workflow rebuilds both public indexes from the merged entries.

The [JSON schema](city.schema.json) covers both card versions. The Python validator also checks URL policy, Unicode and uniqueness. The [airport card](tests/fixtures/example.json) and [multimodal card](tests/fixtures/example-v2.json) are fictional examples for local testing.

| Field | Format |
| --- | --- |
| `version` | Integer `1` for an airport card or `2` for a multimodal card. |
| `id` | Up to 48 characters, starting with a lowercase ASCII letter. Use lowercase letters and digits in hyphen-separated segments. |
| `name` | City name, 1–80 characters. |
| `play` | Canonical HTTPS URL using a lowercase public DNS name. Use an ASCII, slash-terminated path with segments made from letters, digits, underscores, dots, tildes or hyphens. Dot segments, credentials, explicit ports, queries and fragments are forbidden. |
| `engine` | Build's Git revision, 7–40 lowercase hexadecimal characters. |
| `airports` | 1–32 entries required in version 1. Optional in version 2, up to 32 entries. Each object has `icao` (four uppercase ASCII letters), `name` (1–100 characters), WGS84 `lon` and `lat` in degrees, and optionally `iata` (three uppercase ASCII letters). Longitude and latitude ranges are −180 to 180 and −90 to 90. |
| `gateways` | Version 2 only. Optional array of up to 128 intercity gateways. Each object has `mode`, `code`, `name` (1–100 characters) and WGS84 `lon` and `lat` in degrees, with the same coordinate ranges as an airport. |
| `preview` | Optional HTTPS URL on a public DNS name without credentials or a port. Subject to review. |
| `credits` | Optional attribution, up to 240 characters. |

Version 2 requires at least one entry across `airports` and `gateways`. An unused array can be empty or omitted. Use `train` for passenger rail stations, `bus` for intercity coach and bus stations, and `ship` for passenger ports and ferry terminals. List gateways supported by the deployed city. Assign each gateway a stable, city-owned code of up to 24 uppercase ASCII letters or digits in hyphen-separated segments, such as `EAST-PIER`. A code must be unique within its city and mode. An ICAO code can appear once per card and may appear in multiple cities.

Use UTF-8 JSON. Control characters, bidi formatting controls and duplicate JSON keys are rejected. Each city is a regular non-executable file of up to 64 KiB. Play URLs are unique across the registry. Each generated index is limited to 2,000,000 bytes.

Existing version 1 submissions can stay as they are. Before moving a city to version 2, deploy a build that supports the new card and check its existing airport arrival links if applicable. Update the hosted card and proposed registry card to match. For version 2 cards with airports, the version 1 index publishes a compatibility projection without `gateways`. The deployed `city.json` still holds the full submitted card.

## Destination links

Generate a link to the destination city's `play` URL and pass these query parameters.

```text
?trip=1&fromCity=<id>&fromAirport=<icao>&toAirport=<icao>
```

The source city and airport identify the departure. The destination airport must belong to the destination card. Construct the URL with a URL API and its query-parameter encoder. This query format serves airport arrivals. Other modes currently publish gateway metadata for discovery.

## Maintenance

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
python3 scripts/registry.py check
python3 scripts/registry.py build
```

Use `python3 scripts/registry.py build` to regenerate both indexes locally and `python3 scripts/registry.py build --check` to check them. Leave the generated files out of pull requests. A read-only workflow runs the base revision's tests and validator. It reads city cards from the proposed merge as Git objects and makes bounded, direct HTTPS requests for each new or changed card. It checks public DNS addresses once, connects to those addresses with TLS verification for the original hostname, and follows neither redirects nor page links. For changes to these rules or workflows, reviewers run the offline suite against the proposed revision in a trusted checkout. Merge validator and publication changes first. Submit version 2 city cards only after main contains the new validator and the publication workflow has produced both indexes.

Checks verify that the server opted in and serves the submitted metadata at review time. Owners still review submitted publishers, play URLs and previews. Each deployed game is operated by its publisher and can change after approval. Registry inclusion provides no guarantee about a site's safety, privacy practices or content.

After approval and twice daily, the verifier checks the current sites. Before making a request it compares the hostname and parent domains against [HaGeZi’s Threat Intelligence Feeds](https://github.com/hagezi/dns-blocklists). The list is downloaded as data. No player or candidate addresses are submitted to a reputation service. Punycode play domains, HTTP redirects, meta refresh, password and payment inputs, and off-site form targets are rejected. The opt-in marker and exact hosted card demonstrate control of the deployment. Claims about the publisher and engine still require review.

An entry that fails rechecking is omitted. Review the Actions log and confirm recovery before recommending a site. If the entire reputation feed fails the last published indexes stay in place. Both indexes use the same UTC `checkedAt` stamp. The application disables departure when it cannot retrieve a current index or the stamp is over 48 hours old. A packaged snapshot is available for browsing only.

A separate job writes both verified indexes in a single commit to the `published` branch. Run **Recheck cities and publish** from main after an emergency removal or recovery. New city entries do not require a new engine release.
