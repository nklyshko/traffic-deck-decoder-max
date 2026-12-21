# TrafficDeck MAX decoder

An external decoder that adds MAX messenger protocol support to
[**TrafficDeck**](https://github.com/nklyshko/traffic-deck). This repository contains the
MAX protocol decoder, not the TrafficDeck application.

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
  application before installing this protocol decoder.
- **[Capture sources](https://github.com/nklyshko/traffic-deck/blob/main/docs/capture-sources.md)**
  — browser, Android, proxy and packet-capture workflows.
- **[Protocol decoders](https://github.com/nklyshko/traffic-deck/blob/main/docs/decoders.md)**
  — how protocol decoders fit into TrafficDeck.

## About this decoder

This independent Python protocol decoder decodes MAX messenger traffic over TCP/TLS and binary
WebSocket messages. It exports independent `MAXTCPDecoder` and `MAXWebSocketDecoder`
registrations through the `trafficdeck.decoders` entry-point group. Both use the runtime
name `max` and share the same parser/session implementation. It uses only TrafficDeck's
public decoder SDK, not host internals. See [Protocol coverage](#protocol-coverage) for
supported encodings and payload-derived opcode names.

## Use with TrafficDeck

You need [TrafficDeck](https://github.com/nklyshko/traffic-deck#install), Python 3 and
`uv` on PATH. From this repository run:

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

The lock refresh accommodates the exported SDK build. The generated `uv.lock` is
local and Git-ignored because it references that build. For later development with
the same SDK, `make test` is sufficient. To change the SDK build, deliberately remove only the generated `wheels/`
directory, export again, and repeat the lock refresh and sync. Export refuses conflicting
artifacts rather than silently overwriting them. Do not commit generated wheels.

TrafficDeck supplies its own exact compatible SDK when executing this package; the local
SDK export and `uv.lock` are for standalone development, not transitive host installation rules.

## Protocol coverage

- Ten-byte framing, partial/coalesced input and independent directional buffers.
- Plain, bounded raw LZ4 block, and zstd payloads.
- MessagePack service-byte prefixes, boxed IDs and non-string map keys.
- Header fields, JSON payloads and raw fallback for malformed/unsupported encodings.
- `Message.raw` contains the original MAX frame, including the ten-byte header and any
  compression. Decoded payloads take priority: frames that do not fit the remaining
  15 MiB batch budget are omitted from per-message raw inspection.
- Matching requires both the masked MAX INIT prefix (`0a 00 ?? ?? 00 06`) and
  an `oneme.ru` or `max.ru` hostname (including subdomains) for TCP and binary
  WebSocket payloads. Each registration declares `MatchMode.ALL`; the gateway
  checks both conditions without a custom match RPC. Hostnames alone never claim
  a connection, including TLS failures and connections closed before sending
  application bytes. Captures missing the hostname or initial client INIT
  exchange remain undecoded.
- Resource-limit and former Go fuzz-regression tests.

### Payload-derived opcode names

These labels describe protocol behavior, not confirmed official MAX enum names.
The table documents payload-derived labels and their known limitations; it is not
an exhaustive opcode list. Tentative labels indicate uncertain semantics.
Unknown opcodes retain the `op0x...` fallback. Naming does not change framing,
decoding or direction.

| Opcode | Label | Request and response fields / limitations |
| --- | --- | --- |
| `30` / `0x1e` | `SyncAnimojiReactions` | Request: `updatesSync` entries with `sync` and types `ANIMOJI`, `REACTION`. Response: `results` with `animojiSetUpdates`, `animojiUpdates`, reaction `sections`, and sync timestamps. Support for other update types is unconfirmed. |
| `64` / `0x40` | `SendMessage` | Request: `chatId`, `message` (`cid`, `text`, `attaches`, `elements`), `notify`. Response adds message `id`, `sender`, `time` and chat state. |
| `65` / `0x41` | `Typing` | Request: `chatId`, `type: "TEXT"`. Response: empty acknowledgement. Activity types other than text typing are unconfirmed. |
| `66` / `0x42` | `DeleteMessages` | Request: `chatId`, `messageIds`, `forMe`. Response: `chatId`, `messageIds`. |
| `71` / `0x47` | `GetMessagesByIds` | Request: `chatId`, `messageIds`. Response: `chatId`, `messages`. |
| `106` / `0x6a` | **`GetBotPhoneAuth` (tentative)** | Request: `botId`. Response: `phone`, `authDate`, `hash`. Describes signed phone-related data for a bot; exact authorization semantics are unconfirmed. |
| `115` / `0x73` | `SubmitPassword` | Request: `password`, `trackId`. Response: `profile`, `tokenAttrs` in password-protected QR authentication. |
| `128` / `0x80` | `MessageNotification` | Server-initiated request: `chatId`, `message`, `prevMessageId`, `mark`, `unread`, `ttl`. Client acknowledgement: `chatId`, `messageId`. The server uses command `Request(0)`. |
| `130` / `0x82` | `ReadStateNotification` | Server-initiated request: `chatId`, `mark`, `setAsUnread`, `userId`. |
| `132` / `0x84` | `PresenceNotification` | Server-initiated request: `presence`, `userId`. |
| `158` / `0x9e` | `GetToken` | Request: `userId`, `value`. Response: `token`, `token_lifetime_ts`, `token_refresh_ts`. The token's purpose and whether this is an exchange or renewal are unconfirmed. |
| `160` / `0xa0` | `GetBotWebAppUrl` | Request: `botId`, `chatId`. Response: `query_id`, mini-app launch `url` containing signed WebApp initialization data. |
| `177` / `0xb1` | **`ClearDraft` (tentative)** | Request: `time: 0` and either `chatId` or `userId`. Response: empty acknowledgement. Draft-reset semantics and the meaning of nonzero timestamps are unconfirmed. |
| `181` / `0xb5` | `GetMessageReactionInfo` | Request: `chatId`, `messageId`, `count`. Response: `reactionInfo`. Only a null value is established; the reactor-list schema is unknown. |
| `198` / `0xc6` | `GetCommonChats` | Request: `count`, `userIds`. Response: `commonChats`, `hasMore`. |
| `240` / `0xf0` | `GetPinnedMessagesState` | Request: `chatIds`. Response: `pinnedMessagesStates` with `lastPinnedUpdateTime`, `totalPinnedMessagesCount`, and optional `lastPinnedMessageId`. Applies to dialogs and channels. |
| `241` / `0xf1` | `GetPinnedMessages` | Request: structured `chatId`, `from`, `backward`. Response: `pinnedMessages`. |
| `256` / `0x100` | `GetOrganizations` | Request: `organizationIds`. Response: `organizations`. |
| `289` / `0x121` | `QrPoll` | Request: `trackId`. Response: `status` in QR authentication. |
| `291` / `0x123` | `QrFinish` | Request: `trackId`. Response: `passwordChallenge`, `tokenAttrs`. QR approval can still require a password. |
| `308` / `0x134` | **`GetEntityButtons` (tentative)** | Request: `entityId.chatId`. Response: `buttons`; only an empty list is established. The button type and purpose are unknown; this operation is not established as bot-specific. |

Tests use synthetic field shapes, never captured credentials, signed launch URLs,
phone numbers, authentication hashes, account IDs or message content.

## License

This code was extracted from TrafficDeck, which currently has no declared software license.
No license grant is implied by this repository or an exported SDK wheel. Select an appropriate
license before publishing or redistributing either package.
