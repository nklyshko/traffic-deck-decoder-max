"""The decoder is discovered as an external distribution, without host internals."""
from importlib.metadata import distribution
from pathlib import Path
import subprocess
import sys
import tomllib

from trafficdeck_decoder_sdk import ConnMeta, Transport, validate_decoder
from trafficdeck_max_decoder import MAXTCPDecoder, MAXWebSocketDecoder
from trafficdeck_max_decoder.decoder import MAXSession


def test_entry_points_export_independent_transport_decoders():
    dist = distribution("trafficdeck-max-decoder")
    points = {ep.name: ep for ep in dist.entry_points if ep.group == "trafficdeck.decoders"}
    assert set(points) == {"max_tcp", "max_ws"}
    sessions = []
    for name, decoder_type, transport, ws_frames in (
        ("max_tcp", MAXTCPDecoder, Transport.TCP, ()),
        ("max_ws", MAXWebSocketDecoder, Transport.WS, ("binary",)),
    ):
        assert points[name].load() is decoder_type
        decoder = points[name].load()()
        validate_decoder(decoder)
        assert decoder.name == "max" and decoder.transport == transport
        assert decoder.ws_frames == ws_frames
        assert not hasattr(decoder, "transports")
        session = decoder.new_session(ConnMeta(transport=transport))
        assert isinstance(session, MAXSession)
        sessions.append(session)
    assert sessions[0] is not sessions[1]
    assert all("trafficdeck-decoder-host" not in req and "trafficdeck-proto" not in req for req in dist.requires or [])


def test_import_uses_only_public_sdk():
    result = subprocess.run([sys.executable, "-I", "-c", "import trafficdeck_max_decoder,sys; assert 'trafficdeck_decoders' not in sys.modules; assert 'grpc' not in sys.modules"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_pyproject_declares_no_transitive_uv_sdk_index():
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    uv_config = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {}).get("uv", {})
    assert "sources" not in uv_config
    assert "index" not in uv_config
