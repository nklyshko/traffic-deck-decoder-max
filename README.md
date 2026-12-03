# TrafficDeck MAX decoder

An external decoder that adds MAX messenger protocol support to
[**TrafficDeck**](https://github.com/nklyshko/traffic-deck). This repository contains the
MAX decoder plugin, not the TrafficDeck application.

## About TrafficDeck

[TrafficDeck](https://github.com/nklyshko/traffic-deck) is a network traffic capture and
inspection tool. It captures traffic from browsers, Android devices and proxies, or
imports existing packet captures, then decodes and stores it in self-contained SQLite
sessions for inspection in a terminal UI or through its gRPC and MCP interfaces.

TrafficDeck supports HTTP/1.1, HTTP/2, HTTP/3 and WebSocket, with TLS decryption when
key logs are available. External decoders such as this one extend it to custom binary
protocols, letting you inspect application messages alongside other captured traffic.

- **[Main TrafficDeck repository](https://github.com/nklyshko/traffic-deck)** — application,
  source code and project overview.
- **[Install TrafficDeck](https://github.com/nklyshko/traffic-deck#install)** and
  **[quick start](https://github.com/nklyshko/traffic-deck#quick-start)** — set up the host
  application before installing this plugin.
- **[Capture sources](https://github.com/nklyshko/traffic-deck/blob/main/docs/capture-sources.md)**
  — browser, Android, proxy and packet-capture workflows.
- **[Custom decoders](https://github.com/nklyshko/traffic-deck/blob/main/docs/decoders.md)**
  — how protocol decoders fit into TrafficDeck.

## About this decoder

This independent Python plugin decodes MAX messenger traffic over TCP/TLS and binary
WebSocket messages. It uses TrafficDeck's public decoder SDK and is discovered through
the `trafficdeck.decoders` entry point; it does not implement a server or import host
internals. See [Protocol coverage](#protocol-coverage) for supported encodings and
payload-derived opcode names.

## Use with TrafficDeck

First [install TrafficDeck](https://github.com/nklyshko/traffic-deck#install). You need a
version with external decoder support (`trafficdeck decoders` commands / ADR-0016),
Python 3 and `uv` on PATH. From this repository run:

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

### Payload-derived opcode names

The following descriptive labels were inferred from WebSocket flow
`8bd17f7e-fef6-4bfa-a81e-8e9f7bd577d9` in TrafficDeck capture
`32d1e408-e367-4326-904d-ba5470c21f03`. They describe observed behavior,
not confirmed official enum names. Only field shapes are recorded here;
credentials, account IDs and message content are not fixtures.

| Opcode | Label | Observed evidence |
| --- | --- | --- |
| `64` / `0x40` | `SendMessage` | Client sends `chatId`, `message` (`cid`, `text`, `attaches`, `elements`), `notify`; paired response adds message `id`, `sender`, `time` and chat state. |
| `65` / `0x41` | `Typing` | Client sends `chatId`, `type: "TEXT"` before composing/sending; server returns an empty acknowledgement. The label covers the observed text-typing activity, not unobserved activity types. |
| `66` / `0x42` | `DeleteMessages` | Client sends `chatId`, `messageIds`, `forMe`; paired response echoes `chatId` and `messageIds`. |
| `128` / `0x80` | `MessageNotification` | Server-initiated request contains `chatId`, `message`, `prevMessageId`, `mark`, `unread`, `ttl`; client acknowledgement contains `chatId`, `messageId`. This is server-initiated even though its command is `Request(0)`. |
| `181` / `0xb5` | `GetMessageReactionInfo` | Client requests `chatId`, `messageId`, `count`; paired response contains `reactionInfo`. Its captured value is null, so no reactor-list schema is inferred. |

Additional inferred labels from the November 30–December 2 captures:

| Opcode | Label | Observed evidence | Capture |
| --- | --- | --- | --- |
| `71` / `0x47` | `GetMessagesByIds` | Request: `chatId`, `messageIds`; paired response: `chatId`, `messages`. | `910b3960-a265-4fac-b513-d62cdb088563` |
| `115` / `0x73` | `SubmitPassword` | Request: `password`, `trackId`; paired response: `profile`, `tokenAttrs`, following a QR password challenge. | `9e00919d-ba37-4d9a-9a54-910b6b4b0ea7` |
| `130` / `0x82` | `ReadStateNotification` | Server-initiated request: `chatId`, `mark`, `setAsUnread`, `userId`. | `65bd9591-8881-4932-82f0-044f50f90116` |
| `132` / `0x84` | `PresenceNotification` | Server-initiated request: `presence`, `userId`. | `910b3960-a265-4fac-b513-d62cdb088563` |
| `198` / `0xc6` | `GetCommonChats` | Request: `count`, `userIds`; paired response: `commonChats`, `hasMore`. | `910b3960-a265-4fac-b513-d62cdb088563` |
| `256` / `0x100` | `GetOrganizations` | Request: `organizationIds`; paired response: `organizations`. | `418da980-e6d7-42a3-84e3-cbc5fde0d379` |
| `289` / `0x121` | `QrPoll` | Request: `trackId`; paired response: `status` in the QR authentication flow. | `9e00919d-ba37-4d9a-9a54-910b6b4b0ea7` |
| `291` / `0x123` | `QrFinish` | Request: `trackId`; paired response: `passwordChallenge`, `tokenAttrs` in the QR authentication flow. Finishing QR approval can still require a password. | `9e00919d-ba37-4d9a-9a54-910b6b4b0ea7` |

Opcode `158` / `0x9e` is labeled **`GetToken`**, describing the observed response:
a request with `userId`, `value` returns `token`, `token_lifetime_ts`,
`token_refresh_ts` in capture `418da980-e6d7-42a3-84e3-cbc5fde0d379`.
The token's purpose and whether this is an exchange or renewal are not established.
Tests use only synthetic values, never captured passwords/tokens.

Opcode `177` / `0xb1` is labeled **`ClearDraft` tentatively**, with user approval.
In capture `32d1e408-e367-4326-904d-ba5470c21f03`, its two requests contain
`time: 0` and either `chatId` or `userId`, approximately 192 ms and 133 ms after
outgoing message requests, followed by empty acknowledgements. This suggests
resetting conversation draft state after sending, but does not prove the
semantics or establish what nonzero timestamps mean. This label is a hypothesis,
not an official enum name. Other unknown opcodes retain the `op0x...` fallback.
Naming does not change framing, decoding or direction.

## License

This code was extracted from TrafficDeck, which currently has no declared software license.
No license grant is implied by this repository or an exported SDK wheel. Select an appropriate
license before publishing or redistributing either package.
