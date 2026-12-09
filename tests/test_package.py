"""The decoder is discovered as an external distribution, without host internals."""
from importlib.metadata import distribution
import subprocess
import sys

from trafficdeck_decoder_sdk import validate_decoder
from trafficdeck_max_decoder import MAXDecoder


def test_entry_point_exports_compatible_decoder():
    dist = distribution("trafficdeck-max-decoder")
    points = [ep for ep in dist.entry_points if ep.group == "trafficdeck.decoders"]
    assert len(points) == 1 and points[0].name == "max"
    assert points[0].load() is MAXDecoder
    validate_decoder(points[0].load()())
    assert all("trafficdeck-decoder-host" not in req and "trafficdeck-proto" not in req for req in dist.requires or [])


def test_import_uses_only_public_sdk():
    result = subprocess.run([sys.executable, "-I", "-c", "import trafficdeck_max_decoder,sys; assert 'trafficdeck_decoders' not in sys.modules; assert 'grpc' not in sys.modules"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
