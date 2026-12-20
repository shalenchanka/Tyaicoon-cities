# Tyaicoon city registry

The registry publishes cards for independently hosted, opt-in Tyaicoon cities. The [public index](https://raw.githubusercontent.com/shalenchanka/Tyaicoon-cities/published/index.json) contains version 1 cards sorted by city ID. A city hosts and updates its own game.

See [player safety and removal](SECURITY.md) before joining. The [engine guide](https://github.com/shalenchanka/Tyaicoon/blob/main/docs/CITY-CARD.md) describes the city-card command.

## Register a city

1. Deploy the opted-in build at a stable HTTPS URL ending in a slash. Its HTML must include `<meta name="tyaicoon-city" content="1">`.
2. Publish the exact card as `city.json` relative to the play URL. For example, a build at `https://games.example.com/sample-city/` would publish `https://games.example.com/sample-city/city.json`. Serve both directly with HTTP 200. Use `text/html` for the game and `application/json` for the card.
3. Add that same card as `cities/<id>.json` and open a pull request. Confirm that you control the deployment or have the publisher's permission. Update the deployed card first whenever you edit the registry entry.
4. An owner reviews the submission before merging it. The publication workflow rebuilds the public index from the merged entries.

The [JSON schema](city.schema.json) covers the structure. The Python validator also checks URL policy, Unicode and uniqueness. The [fixture](tests/fixtures/example.json) is a fictional example for local testing. The initial index is empty.

| Field | Version 1 format |
| --- | --- |
| `version` | Integer `1`. |
| `id` | Up to 48 characters, starting with a lowercase ASCII letter. Use lowercase letters and digits in hyphen-separated segments. |
| `name` | City name, 1–80 characters. |
| `play` | Canonical HTTPS URL using a lowercase public DNS name. Use an ASCII, slash-terminated path with segments made from letters, digits, underscores, dots, tildes or hyphens. Dot segments, credentials, explicit ports, queries and fragments are forbidden. |
| `engine` | Build's Git revision, 7–40 lowercase hexadecimal characters. |
| `airports` | 1–32 objects with `icao` (four uppercase ASCII letters), `name` (1–100 characters), WGS84 `lon` and `lat` in degrees, and optionally `iata` (three uppercase ASCII letters). Longitude and latitude ranges are −180 to 180 and −90 to 90. |
| `preview` | Optional HTTPS URL on a public DNS name without credentials or a port. Subject to review. |
| `credits` | Optional attribution, up to 240 characters. |

Use UTF-8 JSON. Control characters, bidi formatting controls and duplicate JSON keys are rejected. Each city is a regular non-executable file of up to 64 KiB. An ICAO code can appear once per card and may appear in multiple cities. Play URLs are unique across the registry. The generated index is limited to 2,000,000 bytes.

## Destination links

Generate a link to the destination city's `play` URL and pass these query parameters.

```text
?trip=1&fromCity=<id>&fromAirport=<icao>&toAirport=<icao>
```

The source city and airport identify the departure. The destination airport must belong to the destination card. Construct the URL with a URL API and its query-parameter encoder. Future gateways can use the same public index and link format.

## Maintenance

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
python3 scripts/registry.py check
python3 scripts/registry.py build
```

Use `python3 scripts/registry.py build` to regenerate the index locally. Leave the generated file out of pull requests. A read-only workflow runs the base revision's tests and validator. It reads city cards from the proposed merge as Git objects and makes bounded, direct HTTPS requests for each new or changed card. It checks public DNS addresses once, connects to those addresses with TLS verification for the original hostname, and follows neither redirects nor page links. Maintainers can run the offline suite on changes to the validator or workflows before review.

Checks verify that the server opted in and serves the submitted metadata at review time. Owners still review submitted publishers, play URLs and previews. Each deployed game is operated by its publisher and can change after approval. Registry inclusion provides no guarantee about a site's safety, privacy practices or content.

After approval and twice daily, the verifier checks the current sites. Before making a request it compares the hostname and parent domains against [HaGeZi’s Threat Intelligence Feeds](https://github.com/hagezi/dns-blocklists). The list is downloaded as data. No player or candidate addresses are submitted to a reputation service. Punycode play domains, HTTP redirects, meta refresh, password and payment inputs, and off-site form targets are rejected. The opt-in marker and exact hosted card demonstrate control of the deployment. Claims about the publisher and engine still require review.

An entry that fails rechecking is omitted. Review the Actions log and confirm recovery before recommending a site. If the entire reputation feed fails the last index stays in place. The application disables departure when it cannot retrieve a current index or the UTC `checkedAt` stamp is over 48 hours old. A packaged snapshot is available for browsing only.

A separate job writes just `index.json` to the `published` branch. Run **Recheck cities and publish** from main after an emergency removal or recovery. New city entries do not require a new engine release.
