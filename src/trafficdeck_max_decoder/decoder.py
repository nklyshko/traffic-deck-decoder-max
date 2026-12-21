"""MAX's 10-byte stream framing, including the hardened Go decoder's raw fallbacks."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import logging
import math
import struct

import msgpack
import zstandard

from trafficdeck_decoder_sdk import Chunk, ConnMeta, Decoder, MatchMode, MatchRules, Message, Prefix, Session, Transport

MAX_DECOMPRESSED = 15 << 20
MAX_MSGPACK_BODY = 8 << 20
MSGPACK_MAX_DEPTH = 64
LIMIT_FIELD = "max.limit"
HEADER_LEN = 10
MAX_MESSAGES_PER_CHUNK = 65536

CMD_NAMES = {0: "Request", 1: "Response", 2: "Push", 3: "Error"}
OPCODE_NAMES = {
    3: "Reset", 6: "Init", 19: "Auth", 49: "GetMessages", 83: "VideoContent",
    89: "LinkResolution", 288: "QrCode", 1: "Ping", 5: "LogEvents",
    8: "SyncConfigContacts", 22: "PushToken", 26: "StickerSets", 27: "StickersSync",
    28: "AnimojisByIds", 32: "GetContacts", 35: "GetPresence", 48: "GetChats",
    50: "MarkRead", 53: "ChatList", 74: "MessageStats", 75: "ChatSubscribe",
    91: "CommentsInfo", 162: "ComplaintsSync", 163: "CallHistorySync",
    180: "MessageReactions", 208: "StoriesFeed", 209: "StoriesByOwner",
    258: "ChatReactionsSettings", 272: "FoldersSync", 300: "FolderChats", 302: "BannersSync",
    # Inferred from paired WebSocket messages.
    # Descriptive labels, not authoritative enum names; see README for evidence.
    64: "SendMessage", 65: "Typing", 66: "DeleteMessages",
    128: "MessageNotification", 181: "GetMessageReactionInfo",
    # Additional labels inferred from paired payloads and server notifications.
    71: "GetMessagesByIds", 115: "SubmitPassword",
    130: "ReadStateNotification", 132: "PresenceNotification",
    198: "GetCommonChats", 256: "GetOrganizations",
    289: "QrPoll", 291: "QrFinish",
    30: "SyncAnimojiReactions",
    160: "GetBotWebAppUrl", 240: "GetPinnedMessagesState", 241: "GetPinnedMessages",
    # Tentative: signed phone data for a bot; exact authorization semantics unknown.
    106: "GetBotPhoneAuth",
    # Tentative: entityId request, empty buttons response; button purpose unknown.
    308: "GetEntityButtons",
    # Describes the response; the token's purpose remains unconfirmed.
    158: "GetToken",
    # Tentative: time=0 immediately after sending, empty ack.
    177: "ClearDraft",
}


class _TooLarge(ValueError):
    pass


def lz4_block_decompress(src: bytes) -> tuple[bytes, bool]:
    """jpountz raw blocks have no stored size; retain best-effort truncated output."""
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        literal = token >> 4
        if literal == 15:
            while i < n:
                b = src[i]
                i += 1
                literal += b
                if b != 255:
                    break
        if len(out) + min(literal, n - i) > MAX_DECOMPRESSED:
            return bytes(out), True
        out.extend(src[i:min(i + literal, n)])
        if i + literal > n:
            break
        i += literal
        if i + 2 > n:
            break
        offset = src[i] | src[i + 1] << 8
        i += 2
        if offset == 0 or offset > len(out):
            break
        length = (token & 15) + 4
        if token & 15 == 15:
            while i < n:
                b = src[i]
                i += 1
                length += b
                if b != 255:
                    break
        if len(out) + length > MAX_DECOMPRESSED:
            return bytes(out), True
        # Repetition is equivalent to overlapping byte copies, without a Python loop per byte.
        pattern = out[-offset:]
        out.extend((pattern * ((length + offset - 1) // offset))[:length])
    return bytes(out), False


def _check_zstd_frames(body: bytes) -> None:
    """The bounded reader tolerates truncated EOF, so verify complete frame envelopes first."""
    offset = 0
    while offset < len(body):
        if len(body) - offset < 4:
            raise ValueError("truncated zstd magic")
        magic = int.from_bytes(body[offset:offset + 4], "little")
        if 0x184d2a50 <= magic <= 0x184d2a5f:
            if len(body) - offset < 8:
                raise ValueError("truncated zstd skippable frame")
            offset += 8 + int.from_bytes(body[offset + 4:offset + 8], "little")
            if offset > len(body):
                raise ValueError("truncated zstd skippable body")
            continue
        header = body[offset:offset + 18]
        params = zstandard.get_frame_parameters(header)
        if params.window_size > MAX_DECOMPRESSED or (
            params.content_size not in (zstandard.CONTENTSIZE_UNKNOWN, zstandard.CONTENTSIZE_ERROR)
            and params.content_size > MAX_DECOMPRESSED
        ):
            raise _TooLarge()
        offset += zstandard.frame_header_size(header)
        while True:
            if len(body) - offset < 3:
                raise ValueError("truncated zstd block header")
            block = int.from_bytes(body[offset:offset + 3], "little")
            offset += 3
            kind, size = (block >> 1) & 3, block >> 3
            if kind == 3:
                raise ValueError("reserved zstd block kind")
            offset += 1 if kind == 1 else size
            if offset > len(body):
                raise ValueError("truncated zstd block")
            if block & 1:
                break
        if params.has_checksum:
            offset += 4
            if offset > len(body):
                raise ValueError("truncated zstd checksum")


def decompress_body(body: bytes, comp: int) -> bytes:
    if not body or comp == 0:
        return body
    if comp != 255:
        out, capped = lz4_block_decompress(body)
        if capped:
            raise _TooLarge()
        if not out:
            raise ValueError("empty LZ4 output")
        return out
    _check_zstd_frames(body)
    try:
        # Stream reads also bound frames without a content-size field and concatenated frames.
        dec = zstandard.ZstdDecompressor(max_window_size=MAX_DECOMPRESSED >> 10)
        with dec.stream_reader(io.BytesIO(body), read_across_frames=True) as reader:
            out = reader.read(MAX_DECOMPRESSED + 1)
        if len(out) > MAX_DECOMPRESSED:
            raise _TooLarge()
        return out
    except zstandard.ZstdError as exc:
        if "too much memory" in str(exc).lower() or "window" in str(exc).lower():
            raise _TooLarge() from exc
        raise


def msgpack_sane(body: bytes) -> tuple[bool, bool]:
    """Preflight counts, lengths and depth before the codec allocates containers."""
    i, n = 0, len(body)
    stack = [1]

    def length(size: int) -> int:
        nonlocal i
        if i + size > n:
            raise ValueError()
        result = int.from_bytes(body[i:i + size], "big")
        i += size
        return result

    try:
        while stack:
            if stack[-1] == 0:
                stack.pop()
                continue
            stack[-1] -= 1
            if i == n:
                return False, False
            code = body[i]
            i += 1
            skip = count = 0
            if code <= 0x7f or code >= 0xe0 or code in (0xc0, 0xc2, 0xc3):
                pass
            elif code <= 0x8f:
                count = 2 * (code & 15)
            elif code <= 0x9f:
                count = code & 15
            elif code <= 0xbf:
                skip = code & 31
            elif code in (0xc4, 0xd9):
                skip = length(1)
            elif code in (0xc5, 0xda):
                skip = length(2)
            elif code in (0xc6, 0xdb):
                skip = length(4)
            elif 0xc7 <= code <= 0xc9:
                skip = length(1 << (code - 0xc7)) + 1
            elif code in (0xcc, 0xd0):
                skip = 1
            elif code in (0xcd, 0xd1):
                skip = 2
            elif code in (0xca, 0xce, 0xd2):
                skip = 4
            elif code in (0xcb, 0xcf, 0xd3):
                skip = 8
            elif 0xd4 <= code <= 0xd8:
                skip = 1 + (1 << (code - 0xd4))
            elif code in (0xdc, 0xdd):
                count = length(2 if code == 0xdc else 4)
            elif code in (0xde, 0xdf):
                count = 2 * length(2 if code == 0xde else 4)
            else:
                return False, False
            if skip > n - i:
                return False, False
            i += skip
            if count:
                if count > n - i:
                    return False, False
                if len(stack) >= MSGPACK_MAX_DEPTH:
                    return False, True
                stack.append(count)
    except ValueError:
        return False, False
    return i == n, False


class _MapPairs(list):
    pass


def _map_pairs(pairs: list[tuple[object, object]]) -> _MapPairs:
    # Python dict aliases True and 1 (and ints and integral floats), unlike Go's
    # map[interface{}]interface{}. Keep pairs until keys are converted to JSON strings.
    if any(isinstance(key, (dict, list, bytes)) for key, _ in pairs):
        raise ValueError("unhashable MessagePack map key")
    return _MapPairs(pairs)


def _ext(code: int, data: bytes) -> int:
    if code != 1 or not data or len(data) > 9:
        raise ValueError("unknown or malformed MAX extension")
    value = msgpack.unpackb(data, strict_map_key=False)
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise ValueError("MAX id is not int64")
    return value


class _Float32(float):
    pass


def _unpack_value(body: bytes) -> object:
    """Preserve float32 width and typed map keys, which the generic Python codec erases."""
    index = 0

    def read() -> object:
        nonlocal index
        start = index
        code = body[index]
        index += 1
        count = None
        is_map = False
        if 0x80 <= code <= 0x8f:
            count, is_map = code & 15, True
        elif 0x90 <= code <= 0x9f:
            count = code & 15
        elif code in (0xdc, 0xdd, 0xde, 0xdf):
            size = 2 if code in (0xdc, 0xde) else 4
            count = int.from_bytes(body[index:index + size], "big")
            index += size
            is_map = code in (0xde, 0xdf)
        if count is not None:
            if is_map:
                return _map_pairs([(read(), read()) for _ in range(count)])
            return [read() for _ in range(count)]
        if code == 0xca:
            value = _Float32(struct.unpack_from(">f", body, index)[0])
            index += 4
            return value
        skip = 0
        if 0xa0 <= code <= 0xbf:
            skip = code & 31
        elif code in (0xc4, 0xc5, 0xc6, 0xd9, 0xda, 0xdb, 0xc7, 0xc8, 0xc9):
            size = {0xc4: 1, 0xc5: 2, 0xc6: 4, 0xd9: 1, 0xda: 2, 0xdb: 4,
                    0xc7: 1, 0xc8: 2, 0xc9: 4}[code]
            skip = int.from_bytes(body[index:index + size], "big")
            index += size
            if code in (0xc7, 0xc8, 0xc9):
                skip += 1
        elif 0xd4 <= code <= 0xd8:
            skip = 1 + (1 << (code - 0xd4))
        else:
            skip = {0xcc: 1, 0xcd: 2, 0xce: 4, 0xcf: 8, 0xd0: 1, 0xd1: 2,
                    0xd2: 4, 0xd3: 8, 0xcb: 8}.get(code, 0)
        index += skip
        return msgpack.unpackb(body[start:index], raw=False, unicode_errors="replace", ext_hook=_ext)

    return read()


def unpack_msgpack(body: bytes) -> tuple[object, bool, str]:
    if len(body) > MAX_MSGPACK_BODY:
        return None, False, f"MessagePack body over {MAX_MSGPACK_BODY >> 20} MiB; kept undecoded"
    deep = False
    for offset in range(min(5, len(body))):
        candidate = body[offset:]
        sane, too_deep = msgpack_sane(candidate)
        deep |= too_deep
        if not sane:
            continue
        try:
            return _unpack_value(candidate), True, ""
        except (ValueError, TypeError, OverflowError, msgpack.UnpackException):
            pass
    limit = f"MessagePack nested deeper than {MSGPACK_MAX_DEPTH}; kept undecoded" if deep else ""
    return None, False, limit


def _float_text(value: float, *, map_key: bool = False) -> str:
    if not math.isfinite(value):
        if map_key:
            return "NaN" if math.isnan(value) else ("+Inf" if value > 0 else "-Inf")
        raise ValueError("non-finite JSON number")
    text = repr(float(value))
    if isinstance(value, _Float32):
        packed = struct.pack(">f", value)
        for precision in range(1, 10):
            candidate = format(value, f".{precision}g")
            if struct.pack(">f", float(candidate)) == packed:
                text = candidate
                break
    decimal = Decimal(text).normalize()
    absolute = abs(value)
    if map_key:
        scientific = absolute != 0 and (decimal.adjusted() < -4 or decimal.adjusted() >= 6)
    else:
        low, high = 1e-6, 1e21
        if isinstance(value, _Float32):
            low, high = (struct.unpack(">f", struct.pack(">f", bound))[0] for bound in (low, high))
        scientific = absolute != 0 and (absolute < low or absolute >= high)
    if not scientific:
        return format(decimal, "f")
    mantissa, exponent = format(decimal, "e").split("e")
    number = int(exponent)
    sign = "+" if number >= 0 else "-"
    digits = str(abs(number)).zfill(2 if map_key else 1)
    return f"{mantissa}e{sign}{digits}"


def _go_json(value: object) -> str:
    if isinstance(value, float):
        return _float_text(value)
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(key, ensure_ascii=False) + ":" + _go_json(value[key])
                               for key in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_go_json(item) for item in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _key(value: object) -> str:
    if value is None:
        return "<nil>"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, bytes):
        # Go rejects []byte map keys before reaching jsonSafe.
        raise ValueError("unhashable MessagePack map key")
    if isinstance(value, float):
        return _float_text(value, map_key=True)
    return str(value)


def json_safe(value: object) -> object:
    if isinstance(value, _MapPairs):
        return {_key(k): json_safe(v) for k, v in value}
    if isinstance(value, dict):
        return {_key(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, msgpack.Timestamp):
        stamp = datetime.fromtimestamp(value.seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        nanos = f"{value.nanoseconds:09d}".rstrip("0")
        return stamp + ("." + nanos if nanos else "") + "Z"
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def decode_frame(frame: bytes, from_client: bool, ts: int = 0) -> Message:
    ver, cmd, seq, opcode = struct.unpack_from(">BBHH", frame)
    comp = frame[6]
    fields = {
        "max.cmd": f"{CMD_NAMES[cmd]}({cmd})" if cmd in CMD_NAMES else f"cmd{cmd}",
        "max.seq": str(seq),
        "max.opcode": f"{OPCODE_NAMES[opcode]}({opcode})" if opcode in OPCODE_NAMES else f"op0x{opcode:x}",
        "max.ver": str(ver),
    }
    raw = frame[HEADER_LEN:]
    if not raw:
        return Message(from_client, b'"[empty / ack]"', "application/json", ts, fields, raw=frame)
    try:
        body = decompress_body(raw, comp)
    except (ValueError, zstandard.ZstdError) as exc:
        if isinstance(exc, _TooLarge):
            fields[LIMIT_FIELD] = f"decompresses past {MAX_DECOMPRESSED >> 20} MiB; kept compressed"
        return Message(from_client, raw, "application/octet-stream", ts, fields, raw=frame)
    value, ok, limit = unpack_msgpack(body)
    if limit:
        fields[LIMIT_FIELD] = limit
    if ok:
        try:
            # Go's encoding/json sorts map keys and escapes HTML and the JS line separators.
            text = _go_json(json_safe(value))
            text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
            return Message(from_client, text.encode(), "application/json", ts, fields, raw=frame)
        except (ValueError, TypeError, OverflowError):
            pass
    return Message(from_client, body, "application/octet-stream", ts, fields, raw=frame)


class MAXSession(Session):
    def __init__(self) -> None:
        self._buffers = {True: bytearray(), False: bytearray()}
        self._logged: set[str] = set()

    def feed(self, chunk: Chunk) -> list[Message]:
        buf = self._buffers[chunk.from_client]
        buf.extend(chunk.data)
        messages = []
        output_bytes = 0
        offset = 0
        while len(buf) - offset >= HEADER_LEN:
            length = int.from_bytes(buf[offset + 7:offset + 10], "big") + HEADER_LEN
            if len(buf) - offset < length:
                break
            if len(messages) >= MAX_MESSAGES_PER_CHUNK:
                raise ValueError("MAX chunk contains too many messages")
            message = decode_frame(bytes(buf[offset:offset + length]), chunk.from_client, chunk.ts_unix_micros)
            output_bytes += len(message.payload) + 256
            if output_bytes > MAX_DECOMPRESSED:
                raise ValueError(f"MAX chunk output exceeds {MAX_DECOMPRESSED >> 20} MiB")
            why = message.fields.get(LIMIT_FIELD)
            if why and why not in self._logged:
                self._logged.add(why)
                logging.getLogger(__name__).warning("MAX frame kept raw: %s (once per connection)", why)
            messages.append(message)
            offset += length
        if offset:
            del buf[:offset]
        # Reserve space for every decoded payload before spending the remaining budget on optional raw frames.
        remaining = MAX_DECOMPRESSED - output_bytes
        if offset > remaining:
            if "raw_budget" not in self._logged:
                self._logged.add("raw_budget")
                logging.getLogger(__name__).warning(
                    "MAX raw frame data omitted: %d bytes exceed the remaining gRPC batch budget of %d bytes "
                    "(once per connection)", offset, remaining,
                )
            for i, message in enumerate(messages):
                if len(message.raw) <= remaining:
                    remaining -= len(message.raw)
                else:
                    messages[i] = replace(message, raw=b"")
        return messages


MAX_MATCH_RULES = (MatchRules(
    combine=MatchMode.ALL,
    host=("oneme.ru", "max.ru"),
    prefix=(Prefix(magic=b"\x0a\x00\x00\x00\x00\x06", mask=b"\xff\xff\x00\x00\xff\xff"),),
),)


class MAXTCPDecoder(Decoder):
    name = "max"
    transport = Transport.TCP
    match_rules = MAX_MATCH_RULES

    def new_session(self, conn: ConnMeta) -> MAXSession:
        return MAXSession()


class MAXWebSocketDecoder(Decoder):
    name = "max"
    transport = Transport.WS
    ws_frames = ("binary",)
    match_rules = MAX_MATCH_RULES

    def new_session(self, conn: ConnMeta) -> MAXSession:
        return MAXSession()
