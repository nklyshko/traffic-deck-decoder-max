"""MAX regression fixtures ported from the former Go decoder, including fuzz failures."""
import json
import math
import random
import struct

import lz4.block
import msgpack
import pytest
import zstandard

from trafficdeck_decoder_sdk import Chunk, ConnMeta, MatchMode, Transport, validate_decoder
from trafficdeck_decoder_sdk.testing import decode_chunks, split_chunk
from trafficdeck_max_decoder import decoder as maxmod
from trafficdeck_max_decoder.decoder import (
    CMD_NAMES, HEADER_LEN, MAXSession, MAXTCPDecoder, MAXWebSocketDecoder, OPCODE_NAMES, decode_frame,
    lz4_block_decompress, msgpack_sane, unpack_msgpack,
)


def frame(body=b"", *, cmd=0, opcode=19, seq=7, version=1, comp=0):
    return struct.pack(">BBHHI", version, cmd, seq, opcode, comp << 24 | len(body)) + body


def mp(value):
    return msgpack.packb(value, use_bin_type=True)


@pytest.mark.parametrize("comp", [0, 1, 127, 255])
def test_plain_lz4_zstd_without_size(comp):
    original = {"hello": "world" * 100, "n": 42}
    body = mp(original)
    if comp == 255:
        body = zstandard.ZstdCompressor(write_content_size=False).compress(body)
    elif comp:
        body = lz4.block.compress(body, store_size=False)
    message = decode_frame(frame(body, cmd=5, opcode=0x12, comp=comp), True, 42)
    assert json.loads(message.payload) == original
    assert message.content_type == "application/json" and message.from_client and message.ts_unix_micros == 42
    assert message.fields == {"max.cmd": "cmd5", "max.seq": "7", "max.opcode": "op0x12", "max.ver": "1"}


def test_header_fields_labels_and_empty_ack():
    for cmd in [0, 1, 2, 3, 9, 255]:
        for op in [*OPCODE_NAMES, 0xf001]:
            message = decode_frame(frame(cmd=cmd, opcode=op, seq=65535, version=10), False)
            assert message.payload == b'"[empty / ack]"'
            assert message.fields["max.cmd"] == (f"{CMD_NAMES[cmd]}({cmd})" if cmd in CMD_NAMES else f"cmd{cmd}")
            assert message.fields["max.opcode"] == (f"{OPCODE_NAMES[op]}({op})" if op in OPCODE_NAMES else f"op0x{op:x}")
            assert message.fields["max.seq"] == "65535" and message.fields["max.ver"] == "10"


@pytest.mark.parametrize("opcode,name,request_payload,response_payload", [
    (64, "SendMessage", {"chatId": -1, "message": {"cid": 7, "text": "synthetic", "attaches": [], "elements": []}, "notify": True},
     {"chatId": -1, "message": {"cid": 7, "id": 8, "sender": 9, "text": "synthetic", "time": 1, "type": "USER"}, "mark": 0, "unread": 0}),
    (65, "Typing", {"chatId": -1, "type": "TEXT"}, None),
    (66, "DeleteMessages", {"chatId": -1, "messageIds": [8], "forMe": False}, {"chatId": -1, "messageIds": [8]}),
    (181, "GetMessageReactionInfo", {"chatId": -1, "messageId": 8, "count": 20}, {"reactionInfo": None}),
    (71, "GetMessagesByIds", {"chatId": -1, "messageIds": [8]}, {"chatId": -1, "messages": []}),
    (115, "SubmitPassword", {"password": "synthetic-not-a-password", "trackId": "synthetic-track"}, {"profile": {}, "tokenAttrs": {}}),
    (198, "GetCommonChats", {"count": 20, "userIds": [9]}, {"commonChats": [], "hasMore": False}),
    (256, "GetOrganizations", {"organizationIds": [10]}, {"organizations": []}),
    (289, "QrPoll", {"trackId": "synthetic-track"}, {"status": {}}),
    (291, "QrFinish", {"trackId": "synthetic-track"}, {"passwordChallenge": {}, "tokenAttrs": {}}),
    (30, "SyncAnimojiReactions", {"updatesSync": [{"sync": 0, "type": "ANIMOJI"}, {"sync": 1, "type": "REACTION"}]},
     {"results": [{"animojiSetUpdates": {"1": 2}, "animojiUpdates": {"1": 2}, "sections": [], "sync": 2, "type": "ANIMOJI"},
                  {"animojiUpdates": {}, "sections": [{"id": "POPULAR", "reactions": [1], "type": "REACTION", "updateTime": 2}],
                   "sync": 2, "type": "REACTION"}]}),
    (160, "GetBotWebAppUrl", {"botId": 9, "chatId": 1},
     {"query_id": "synthetic-query", "url": "https://example.invalid/app#WebAppData=synthetic"}),
    (240, "GetPinnedMessagesState", {"chatIds": [{"primaryId": -1, "type": 2}]},
     {"pinnedMessagesStates": [{"chatId": {"primaryId": -1, "type": 2}, "lastPinnedMessageId": 8,
                                "lastPinnedUpdateTime": 1, "totalPinnedMessagesCount": 1}]}),
    (241, "GetPinnedMessages", {"chatId": {"primaryId": -1, "type": 2}, "from": 1, "backward": 30},
     {"pinnedMessages": [{"id": 8, "text": "synthetic", "time": 1, "type": "CHANNEL"}]}),
    (106, "GetBotPhoneAuth", {"botId": 9},
     {"phone": "synthetic-not-a-phone", "authDate": 1, "hash": "synthetic-not-a-hash"}),
    (308, "GetEntityButtons", {"entityId": {"chatId": {"primaryId": -1, "type": 2}}}, {"buttons": []}),
])
def test_payload_derived_request_response_names(opcode, name, request_payload, response_payload):
    # Synthetic field shapes only; expectations intentionally independent of OPCODE_NAMES.
    for cmd, from_client, value in ((0, True, request_payload), (1, False, response_payload)):
        body = b"" if value is None else mp(value)
        message = decode_frame(frame(body, opcode=opcode, cmd=cmd, seq=30, version=10), from_client)
        assert message.fields["max.opcode"] == f"{name}({opcode})"
        assert message.fields["max.seq"] == "30"
        assert message.from_client is from_client
        assert json.loads(message.payload) == ("[empty / ack]" if value is None else value)


def test_server_message_notification_and_client_ack_share_name():
    notification = {"chatId": -1, "message": {"id": 8, "text": "synthetic", "time": 1},
                    "prevMessageId": 7, "mark": 0, "unread": 1, "ttl": 0}
    ack = {"chatId": -1, "messageId": 8}
    chunks = [
        Chunk(False, frame(mp(notification), opcode=128, cmd=0, seq=1, version=10), ws_frame="binary"),
        Chunk(True, frame(mp(ack), opcode=128, cmd=1, seq=1, version=10), ws_frame="binary"),
    ]
    messages = decode_chunks(MAXWebSocketDecoder(), chunks, ConnMeta(Transport.WS))
    assert [m.fields["max.opcode"] for m in messages] == ["MessageNotification(128)"] * 2
    assert [m.fields["max.cmd"] for m in messages] == ["Request(0)", "Response(1)"]
    assert [m.from_client for m in messages] == [False, True]
    assert [json.loads(m.payload) for m in messages] == [notification, ack]


@pytest.mark.parametrize("opcode,name,payload", [
    (130, "ReadStateNotification", {"chatId": -1, "mark": 8, "setAsUnread": False, "userId": 9}),
    (132, "PresenceNotification", {"presence": {}, "userId": 9}),
])
def test_payload_derived_server_notification_names(opcode, name, payload):
    message = decode_frame(frame(mp(payload), opcode=opcode, cmd=0, version=10), False)
    assert message.fields["max.opcode"] == f"{name}({opcode})"
    assert message.fields["max.cmd"] == "Request(0)"
    assert not message.from_client
    assert json.loads(message.payload) == payload


def test_get_token_request_and_response_label():
    for cmd, from_client, payload in (
        (0, True, {"userId": 9, "value": "synthetic"}),
        (1, False, {"token": "synthetic-not-a-token", "token_lifetime_ts": 100, "token_refresh_ts": 50}),
    ):
        message = decode_frame(frame(mp(payload), opcode=158, cmd=cmd, version=10), from_client)
        assert message.fields["max.opcode"] == "GetToken(158)"
        assert json.loads(message.payload) == payload


@pytest.mark.parametrize("target", ["chatId", "userId"])
def test_tentative_clear_draft_name_for_both_conversation_targets(target):
    for cmd, from_client, value in ((0, True, {target: 1, "time": 0}), (1, False, None)):
        message = decode_frame(frame(b"" if value is None else mp(value), opcode=177, cmd=cmd, version=10), from_client)
        assert message.fields["max.opcode"] == "ClearDraft(177)"
        assert message.from_client is from_client
        assert json.loads(message.payload) == ("[empty / ack]" if value is None else value)


def test_incremental_framing_directions_completion_timestamp_and_ws():
    client = frame(mp({"x": 1}), cmd=1, opcode=0xf001)
    server = frame(mp("srv"), cmd=2, opcode=0xf002)
    session = MAXSession()
    assert session.feed(Chunk(True, client[:4], 1)) == []
    assert session.feed(Chunk(True, client[4:11], 2)) == []
    assert session.feed(Chunk(False, server[:5], 3)) == []
    c = session.feed(Chunk(True, client[11:], 4))[0]
    s = session.feed(Chunk(False, server[5:], 5))[0]
    assert c.from_client and c.ts_unix_micros == 4
    assert not s.from_client and s.ts_unix_micros == 5
    assert c.fields["max.opcode"] == "op0xf001" and s.fields["max.opcode"] == "op0xf002"
    for size in range(1, len(client) + 1):
        assert len(decode_chunks(MAXTCPDecoder(), split_chunk(Chunk(True, client + client), size))) == 2
    messages = decode_chunks(MAXWebSocketDecoder(), [Chunk(True, client + server, ws_frame="binary")], ConnMeta(Transport.WS))
    assert len(messages) == 2


@pytest.mark.parametrize("prefix", [b"", b"\xf5", b"\xf5\x12", b"\xf5\x12\xf5", b"\xf5\x12\xf5\x12"])
def test_service_bytes_and_boxed_id_keys(prefix):
    body = bytes.fromhex("81c70501d20000000781a673746174757302")
    message = decode_frame(frame(prefix + body), False)
    assert message.payload == b'{"7":{"status":2}}'
    body = bytes.fromhex("81a26964c70501d20000002a")
    assert decode_frame(frame(prefix + body), False).payload == b'{"id":42}'


@pytest.mark.parametrize("body", [b"\xc1", b"\x81\x81\xa1k\x01\xa5value", b"\x81\x91\xa5hello\xa5world", b"\xc7\x06\x02" + b"\xc1" * 6])
def test_undecodable_and_unhashable_keys_kept_raw(body):
    message = decode_frame(frame(body), True)
    assert message.content_type == "application/octet-stream" and message.payload == body
    assert "max.limit" not in message.fields


def test_json_conversion_bytes_keys_html_and_nonfinite():
    value = {"bytes": b"\x01\xff", "nested": {7: [True, None, "<>&\u2028"]}}
    message = decode_frame(frame(mp(value)), True)
    assert message.payload == b'{"bytes":"01ff","nested":{"7":[true,null,"\\u003c\\u003e\\u0026\\u2028"]}}'
    for value in [math.inf, math.nan]:
        body = mp({"bad": value})
        assert decode_frame(frame(body), True).payload == body
        assert decode_frame(frame(body), True).content_type == "application/octet-stream"
    timestamp = msgpack.Timestamp(1700000000, 5)
    assert decode_frame(frame(mp(timestamp)), True).payload == b'"2023-11-14T22:13:20.000000005Z"'


@pytest.mark.parametrize("value,expected", [
    (1.0, b"1"), (-0.0, b"-0"), (1e-6, b"0.000001"), (1e-7, b"1e-7"),
    (1e20, b"100000000000000000000"), (1e21, b"1e+21"),
])
def test_go_json_double_number_format(value, expected):
    assert decode_frame(frame(mp(value)), True).payload == expected


@pytest.mark.parametrize("value,expected", [(1.2, b"1.2"), (1e-6, b"0.000001"), (1e-7, b"1e-7")])
def test_go_json_float32_number_format(value, expected):
    body = msgpack.packb(value, use_single_float=True)
    assert decode_frame(frame(body), True).payload == expected


def test_typed_map_keys_do_not_alias_bool_int_and_float():
    body = b"\x83\xc3\xa4bool\x01\xa3int\xcb" + struct.pack(">d", 2.5) + b"\xa5float"
    assert decode_frame(frame(body), True).payload == b'{"1":"int","2.5":"float","true":"bool"}'


def test_bad_compression_retains_compressed_or_decompressed_bytes():
    for comp in [1, 255]:
        body = b"\xff\xff\xff\xff"
        message = decode_frame(frame(body, comp=comp), True)
        assert message.payload == body and message.content_type == "application/octet-stream"
    body = b"\xc1"
    compressed = zstandard.ZstdCompressor().compress(body)
    message = decode_frame(frame(compressed, comp=255), False)
    assert message.payload == body and message.content_type == "application/octet-stream"
    assert lz4_block_decompress(b"\x40abc") == (b"abc", False)
    assert lz4_block_decompress(b"\x1fa\x01\x00\xff\x00")[0] == b"a" * 275


def test_zstd_truncation_concatenation_and_checksums():
    body = mp({"hello": "world"})
    for content_size in [False, True]:
        for checksum in [False, True]:
            compressed = zstandard.ZstdCompressor(write_content_size=content_size, write_checksum=checksum).compress(body)
            assert decode_frame(frame(compressed, comp=255), True).content_type == "application/json"
            for cut in range(1, len(compressed)):
                truncated = compressed[:cut]
                message = decode_frame(frame(truncated, comp=255), True)
                assert message.content_type == "application/octet-stream"
                assert message.payload == truncated
    a = zstandard.ZstdCompressor().compress(body[:3])
    b = zstandard.ZstdCompressor().compress(body[3:])
    assert json.loads(decode_frame(frame(a + b, comp=255), True).payload) == {"hello": "world"}


def test_raw_preserves_complete_frames_across_chunks():
    frames = [frame(zstandard.ZstdCompressor().compress(mp(42)), comp=255),
              frame(), frame(b"\xc1"), frame(b"bad", comp=255)]
    session = MAXSession()
    assert session.feed(Chunk(True, frames[0][:7])) == []
    messages = session.feed(Chunk(True, b"".join(frames)[7:]))
    assert [message.raw for message in messages] == frames
    assert messages[0].payload == b"42"


def test_raw_never_displaces_decoded_payloads(monkeypatch, caplog):
    monkeypatch.setattr(maxmod, "MAX_DECOMPRESSED", 1024)
    body = b"\xc1" * 400
    session = MAXSession()
    chunk = Chunk(False, frame(body) + frame())
    messages = session.feed(chunk)
    session.feed(chunk)
    assert len([r for r in caplog.records if r.levelname == "WARNING" and "gRPC batch budget" in r.message]) == 1
    assert [m.payload for m in messages] == [body, b'"[empty / ack]"']
    assert [m.raw for m in messages] == [b"", frame()]


def test_max_batch_output_is_bounded(monkeypatch):
    monkeypatch.setattr(maxmod, "MAX_MESSAGES_PER_CHUNK", 2)
    with pytest.raises(ValueError, match="too many"):
        MAXSession().feed(Chunk(True, frame() * 3))


def test_lz4_bomb_bound_raw_and_logged_once(caplog):
    bomb = b"\x1fA\x01\x00" + b"\xff" * 300_000 + b"\x00"
    out, capped = lz4_block_decompress(bomb)
    assert capped and len(out) <= maxmod.MAX_DECOMPRESSED
    deep = b"\x91" * 1000 + b"\xc0"
    messages = MAXSession().feed(Chunk(False, frame(bomb, comp=1) * 2 + frame(deep) + frame(b"\xc1")))
    assert messages[0].payload == bomb
    assert "15 MiB" in messages[0].fields["max.limit"]
    assert "deeper than 64" in messages[2].fields["max.limit"]
    assert "max.limit" not in messages[3].fields
    assert caplog.text.count("15 MiB") == 1


def test_zstd_bomb_bounded_unknown_size_and_window(monkeypatch):
    # A reduced cap exercises the exact bounded reader path without a 64 MiB test allocation.
    monkeypatch.setattr(maxmod, "MAX_DECOMPRESSED", 1 << 20)
    bomb = b"x" * ((1 << 20) + 1)
    for content_size in [False, True]:
        compressed = zstandard.ZstdCompressor(write_content_size=content_size).compress(bomb)
        message = decode_frame(frame(compressed, comp=255), True)
        assert message.payload == compressed
        assert "max.limit" in message.fields


def test_body_size_bound_and_structural_bombs():
    body = b"\xc1" * ((8 << 20) + 1)
    value, ok, limit = unpack_msgpack(body)
    assert not ok and "8 MiB" in limit
    for body in [bytes.fromhex("dddd303030c0"), bytes.fromhex("dfffffffffc0c0"),
                 bytes.fromhex("db0010000061"), b"\x91" * 1000 + b"\xc0", b"\xc0\xc0"]:
        assert not msgpack_sane(body)[0]
    assert msgpack_sane(b"\x91" * 64 + b"\xc0") == (False, True)
    assert msgpack_sane(b"\x91" * 63 + b"\xc0") == (True, False)


@pytest.mark.parametrize("value", [None, True, -5, 2**40, -2**40, 3.5, "", "hi", "x" * 300,
    "y" * 70000, b"\x01\x02", b"x" * 70000, [], [1, "a", None], {"a": 1, "b": [{"c": "d"}]}, [None] * 20,
    msgpack.Timestamp(1700000000, 5)])
def test_structural_preflight_accepts_valid_encodings(value):
    assert msgpack_sane(mp(value)) == (True, False)


def test_go_fuzz_regressions_and_deterministic_random_inputs():
    # Exact minimized Go corpus inputs: unbounded array declaration and unhashable map key.
    regressions = [(b"00\xdd000\x00\x00\x00\x07\xdd\xdd0", 69),
                   (b"0000000\x00\x00 \xff000\x86\x8600000", 43)]
    regressions += [(frame(b"\x80"), 0), (frame(b"\x01\x02\x03") + frame(), 5),
                    (b"\0" * 6 + b"\xff" * 4, 3)]
    rng = random.Random(813)
    regressions += [(rng.randbytes(rng.randrange(400)), rng.randrange(65536)) for _ in range(500)]
    for data, split in regressions:
        session = MAXSession()
        cut = split % (len(data) + 1)
        session.feed(Chunk(True, data[:cut]))
        session.feed(Chunk(False, data[cut:]))
        session.feed(Chunk(True, data))
        out, _ = lz4_block_decompress(data)
        assert len(out) <= maxmod.MAX_DECOMPRESSED


@pytest.mark.parametrize("sample,expected", [
    (b"", False),  # SNI/CONNECT without application bytes must not claim MAX.
    (b"\x0a\x00\x00\x01\x00", False),
    (b"GET / HTTP/1.1\r\n", False),
    (b"PRI * HTTP/2.0\r\n", False),
    (b"\x16\x03\x01\x00\x06\x01", False),
    (b"\x0a\x00\x00\x01\x00\x13", False),
    (b"\x0a\x00\x00\x01\x00\x06", True),
    (frame(mp({"synthetic": True}), version=10, opcode=6, seq=65535), True),
])
@pytest.mark.parametrize("decoder_type", [MAXTCPDecoder, MAXWebSocketDecoder])
def test_max_matching_requires_init_prefix_and_domain(sample, expected, decoder_type):
    decoder = decoder_type()
    validate_decoder(decoder)
    assert len(decoder.match_rules) == 1
    rule = decoder.match_rules[0]
    assert rule.combine == MatchMode.ALL
    assert rule.host == ("oneme.ru", "max.ru")
    assert not (rule.ip_prefix or rule.path_prefix or rule.needs_rpc)
    assert not hasattr(decoder, "match")
    assert len(rule.prefix) == 1
    prefix = rule.prefix[0]
    peek = sample[prefix.offset:prefix.offset + len(prefix.magic)]
    matches = len(peek) == len(prefix.magic) and all(
        a & m == b & m for a, b, m in zip(peek, prefix.magic, prefix.mask)
    )
    assert matches is expected
