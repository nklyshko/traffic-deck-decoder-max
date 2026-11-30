# TrafficDeck MAX decoder

An independent Python decoder for MAX messenger traffic over TCP/TLS and binary WebSocket
messages. It uses TrafficDeck's public decoder SDK and is discovered through the
`trafficdeck.decoders` entry point; it does not implement a server or import host internals.

## Use with TrafficDeck

Requires an already installed TrafficDeck implementing ADR-0016, Python 3 and `uv` on PATH.
From this repository run:

```sh
make install
# Or select the installed executable explicitly:
make install TRAFFICDECK_BIN=/path/to/installed/trafficdeck
```

The repository's `scripts/install.sh` enrolls MAX through `trafficdeck decoders add` as a
noneditable local package, then calls `decoders update --no-activate` to rebuild updated
same-version source without reusing a cached wheel. No TrafficDeck checkout, SDK export,
repository venv or `uv sync` is needed by the person installing it: TrafficDeck provides the
runtime SDK and manages the execution environment. Dependencies may be downloaded.
Running gateways are left alone; restart TrafficDeck to use the prepared environment.
To install and activate immediately (interrupting active decoder sessions), use:

```sh
make install-activate
```

The script can also be invoked directly with `--activate` or `--no-activate`.
`TRAFFICDECK_BIN` selects the executable and `PYTHON` the Python 3 interpreter; values are
single executable names or paths, not shell command strings. `TRAFFIC_DECK_HOME` selects
TrafficDeck's user configuration. No sudo or writes to the frozen application prefix occur.
Existing unrelated decoder declarations are preserved, but explicit update can refresh
all configured packages/dependencies, not only MAX. Reconcile a previous editable or
different-path MAX enrollment before installing to avoid duplicate package declarations.

For active decoder development instead of a noneditable installation:

```sh
trafficdeck decoders add --editable /path/to/traffic-deck-max-decoder
trafficdeck decoders list
```

Installations do not automatically fetch this repository. Re-run `make install` after
pulling source changes. For editable mode, code edits need `trafficdeck decoders restart`;
dependency changes need `trafficdeck decoders sync`.
To test against an existing capture without storing a session:

```sh
trafficdeck decoders test --pcap capture.pcap --keylog key.log --decoder max
```

TLS must be decrypted by the capture pipeline before MAX receives payload bytes.

## Develop and test

Export a compatible SDK from your installed TrafficDeck into the generated, Git-ignored
`wheels/` directory. SDK wheels and their provenance manifest are not committed to this
repository. There is no absolute SDK dependency on a TrafficDeck checkout or app bundle.

On a fresh clone:

```sh
trafficdeck sdk export ./wheels --sdk decoders
uv lock --upgrade-package trafficdeck-decoder-sdk
uv sync --locked --group dev
uv run --locked --group dev python -m pytest
uv build --wheel
```

The lock refresh accommodates a different compatible SDK build; review and retain the
updated text lockfile if desired. For later development with the same SDK, `make test` is
sufficient. To change the SDK build, deliberately remove only the generated `wheels/`
directory, export again, and repeat the lock refresh and sync. Export refuses conflicting
artifacts rather than silently overwriting them. Do not commit generated wheels.

TrafficDeck supplies its own exact compatible SDK when executing this package; the local
SDK export and `uv.lock` are for standalone development, not transitive host installation rules.

## Protocol coverage

- Ten-byte framing, partial/coalesced input and independent directional buffers.
- Plain, bounded raw LZ4 block, and zstd payloads.
- MessagePack service-byte prefixes, boxed IDs and non-string map keys.
- Header fields, JSON payloads and raw fallback for malformed/unsupported encodings.
- Name matching for `oneme.ru` and `max.ru`, with a masked INIT prefix fallback.
- Resource-limit and former Go fuzz-regression tests.

## License

This code was extracted from TrafficDeck, which currently has no declared software license.
No license grant is implied by this repository or an exported SDK wheel. Select an appropriate
license before publishing or redistributing either package.
