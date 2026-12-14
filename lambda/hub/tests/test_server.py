"""Task 8.2 / G2 — Game Hub container entrypoint (path resolution + match load).

Run: python3 -m pytest lambda/hub/tests/test_server.py -q
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from hub import server as S  # noqa: E402


def test_parse_path_replay_mode_and_id():
    assert S.parse_path("/replay/abc123") == ("replay", "abc123")
    assert S.parse_path("/live/xyz") == ("live", "xyz")


def test_parse_path_query_form():
    # Unity boots with --server .../ISoccerGameHub/Connect and a matchId query.
    assert S.parse_path("/ISoccerGameHub/Connect?matchId=m1&mode=replay") == ("replay", "m1")
    assert S.parse_path("/ISoccerGameHub/Connect?matchId=m2") == ("replay", "m2")


def test_parse_path_bare_id_defaults_to_replay():
    assert S.parse_path("/m9") == ("replay", "m9")


def test_parse_path_strips_unity_magiconion_suffix():
    # Unity connects to <server>/ISoccerGameHub/Connect, and the SPA sets
    # server=wss://host/<matchId>, so the path is /<matchId>/ISoccerGameHub/Connect.
    # The id must be the segment BEFORE the suffix, not "Connect".
    assert S.parse_path("/abc123/ISoccerGameHub/Connect") == ("replay", "abc123")
    assert S.parse_path("/live/xyz/ISoccerGameHub/Connect") == ("live", "xyz")
    assert S.parse_path("/m9/isoccergamehub/connect") == ("replay", "m9")


def test_parse_path_empty():
    assert S.parse_path("") == ("replay", "")
    assert S.parse_path("/") == ("replay", "")


def test_load_match_builds_source_and_metadata_from_stubs():
    # Stub S3 (raw snapshots list) + DynamoDB (match record) — no AWS.
    import json

    class _Body:
        def __init__(self, data): self._d = data
        def read(self): return json.dumps(self._d).encode("utf-8")

    snapshots = [{
        "t": 0.0, "substep": 0, "tick": 0, "playMode": "OPEN_PLAY", "phase": 1,
        "score": {"home": 0, "away": 0},
        "ball": {"x": 0.0, "y": 0.0, "possessor": None},
        "players": [{"team": t, "idx": i, "x": 0.0, "y": 0.0, "stamina": 1.0}
                    for t in (0, 1) for i in range(5)],
    }]

    class _S3:
        def get_object(self, Bucket, Key):
            assert Key == "matches/m1/frames.json"
            return {"Body": _Body(snapshots)}

    class _Table:
        def get_item(self, Key):
            return {"Item": {"match_id": "m1", "home_team_name": "Fury",
                             "away_team_name": "Rovers",
                             "home_formation": "2-1-1", "away_formation": "1-2-1"}}

    class _DDB:
        def Table(self, _n): return _Table()

    S.FRAME_BUCKET = "af-frames"
    S.MATCHES_TABLE = "af-matches"
    source, home, away = S.load_match(_S3(), _DDB(), "m1")
    assert source is not None and len(source) > 0
    assert home["name"] == "Fury" and away["name"] == "Rovers"
    assert home["formation"] == "2-1-1"


def test_load_match_missing_frames_returns_none_source():
    class _S3:
        def get_object(self, Bucket, Key):
            raise RuntimeError("NoSuchKey")

    class _DDB:
        def Table(self, _n):
            raise RuntimeError("no table")

    S.FRAME_BUCKET = "af-frames"
    S.MATCHES_TABLE = ""
    source, home, away = S.load_match(_S3(), _DDB(), "missing")
    assert source is None
    assert home["name"] == "Home" and away["name"] == "Away"


# --- on-demand model: public-IP discovery + endpoint registration (G2) -----
def test_discover_public_ip_from_ecs_metadata(monkeypatch):
    import io
    import json

    meta = {"Containers": [{"Networks": [{"PublicIPv4Address": "52.1.2.3"}]}]}

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(meta).encode("utf-8")

    def _fetch(url, timeout=2):
        assert url.endswith("/task")
        return _Resp()

    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://169.254.170.2/v4/abc")
    assert S.discover_public_ip(fetch=_fetch) == "52.1.2.3"


def test_discover_public_ip_none_without_metadata(monkeypatch):
    monkeypatch.delenv("ECS_CONTAINER_METADATA_URI_V4", raising=False)
    monkeypatch.delenv("ECS_CONTAINER_METADATA_URI", raising=False)
    assert S.discover_public_ip(fetch=lambda *a, **k: None) is None


def test_discover_public_endpoint_resolves_eni_from_private_ip(monkeypatch):
    """Fargate metadata only carries the PRIVATE IP; the public IP + DNS name come
    from the ENI via EC2. This is the real path on Fargate (and the exact bug that
    left the endpoint unregistered → "Waiting for server"). The DNS name is what
    the edge needs as an origin (a bare IP → CloudFront 502)."""
    # Metadata as Fargate actually returns it: private IPv4 only, NO public key.
    meta = {"Containers": [{"Networks": [{"IPv4Addresses": ["10.0.3.47"]}]}]}

    class _EC2:
        def describe_network_interfaces(self, Filters):
            # Verify we filter by the private IP from metadata.
            assert Filters == [{"Name": "addresses.private-ip-address", "Values": ["10.0.3.47"]}]
            return {"NetworkInterfaces": [{"Association": {
                "PublicIp": "52.9.8.7",
                "PublicDnsName": "ec2-52-9-8-7.compute-1.amazonaws.com",
            }}]}

    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://169.254.170.2/v4/abc")
    ip, dns = S.discover_public_endpoint(fetch=_fetch_meta(meta), ec2_client=_EC2())
    assert ip == "52.9.8.7"
    assert dns == "ec2-52-9-8-7.compute-1.amazonaws.com"
    # back-compat shim still returns just the IP
    assert S.discover_public_ip(fetch=_fetch_meta(meta), ec2_client=_EC2()) == "52.9.8.7"


def test_discover_public_endpoint_none_when_eni_has_no_association(monkeypatch):
    meta = {"Containers": [{"Networks": [{"IPv4Addresses": ["10.0.3.47"]}]}]}

    class _EC2:
        def describe_network_interfaces(self, Filters):
            return {"NetworkInterfaces": [{}]}   # no Association → no public IP

    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "http://169.254.170.2/v4/abc")
    assert S.discover_public_endpoint(fetch=_fetch_meta(meta), ec2_client=_EC2()) == (None, None)


def _fetch_meta(meta):
    import json

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(meta).encode("utf-8")

    return lambda url, timeout=2: _Resp()


def test_register_endpoint_writes_row_with_ttl():
    puts = []

    class _Table:
        def put_item(self, Item): puts.append(Item)

    class _DDB:
        def Table(self, name):
            assert name == "af-hub-endpoints"
            return _Table()

    S.HUB_ENDPOINTS_TABLE = "af-hub-endpoints"
    S.ENDPOINT_TTL_S = 900
    S.register_endpoint(_DDB(), "m1", "52.1.2.3", 8765, now=1000,
                        dns_name="ec2-52-1-2-3.compute-1.amazonaws.com")
    assert len(puts) == 1
    row = puts[0]
    assert row["match_id"] == "m1" and row["ip"] == "52.1.2.3" and row["port"] == 8765
    assert row["registered_at"] == 1000 and row["expires_at"] == 1900
    # the DNS name is persisted for the edge resolver to use as the origin domain
    assert row["dns_name"] == "ec2-52-1-2-3.compute-1.amazonaws.com"


def test_register_endpoint_noop_without_table():
    class _DDB:
        def Table(self, _n):
            raise AssertionError("should not be called when the table env is empty")

    S.HUB_ENDPOINTS_TABLE = ""
    S.register_endpoint(_DDB(), "m1", "52.1.2.3", 8765)   # must be a silent no-op


if __name__ == "__main__":
    import subprocess
    raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", os.path.abspath(__file__)]))
