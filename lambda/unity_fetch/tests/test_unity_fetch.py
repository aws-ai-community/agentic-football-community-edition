import hashlib
import io
import json
import urllib.error

import pytest

from unity_fetch import fetcher, handler

BASE = "https://example.test/wasm/"
BUNDLE_A = "character_f_x_assets_all_" + "a" * 32 + ".bundle"
BUNDLE_B = "79c4d59981b171b66a216226fe7ea131_monoscripts_" + "b" * 32 + ".bundle"


def make_catalog(names):
    # Real layout: length (4-byte LE) + name, then later "<hash>.bundle" dependency keys.
    out = b"\x00junk\x01"
    for n in names:
        raw = n.encode()
        out += b"\xe6\xc2\x12Q" + len(raw).to_bytes(4, "little") + raw
    out += b"\x00\x00\x00"
    for n in names:
        key = n[-39:].encode()
        out += b"cc" + len(key).to_bytes(4, "little") + key
    return out


class Resp:
    def __init__(self, body, ctype="application/octet-stream", status=200, length=None):
        self._b = io.BytesIO(body)
        self.status = status
        self.headers = {"Content-Type": ctype,
                        "Content-Length": str(len(body) if length is None else length)}

    def read(self, n=-1):
        return self._b.read(n)

    def close(self):
        pass


def site(catalog, overrides=None, missing=()):
    files = {}
    for k in fetcher.CORE_FILES + fetcher.VIDEO_FILES:
        files[BASE + k] = f"data-of-{k}".encode()
    files[BASE + "StreamingAssets/aa/catalog.bin"] = catalog
    for n in fetcher.parse_catalog_bundles(catalog):
        files[BASE + fetcher.BUNDLE_DIR + n] = f"bundle-{n}".encode()
    files.update(overrides or {})
    calls = []

    def opener(url):
        calls.append(url)
        if url in missing or url not in files:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        return Resp(files[url])
    opener.calls = calls
    opener.files = files
    return opener


class MemSink:
    def __init__(self):
        self.objs = {}

    def put(self, key, stream, ctype, cenc):
        data = b""
        while True:
            c = stream.read(7)
            if not c:
                break
            data += c
        self.objs[key] = (data, ctype, cenc)


def test_catalog_parsing_all_bundles_even_with_alnum_length_prefix():
    # name lengths chosen so the prefix byte is a printable letter/digit
    names = [BUNDLE_A, BUNDLE_B, "z" * (0x41 - 39 - 32) + "_" + "d" * 32 + ".bundle"]
    assert any(chr(len(n)).isalnum() for n in names)
    assert fetcher.parse_catalog_bundles(make_catalog(names)) == sorted(names)


def test_catalog_parsing_dedupes_and_handles_unprefixed():
    cat = b"\x00" + BUNDLE_A.encode() + b"\x00\x00" + BUNDLE_A.encode() + b"\x00"
    assert fetcher.parse_catalog_bundles(cat) == [BUNDLE_A]


def test_content_types_and_encodings():
    f = fetcher.content_headers
    assert f("Build/x.wasm") == ("application/wasm", None)
    assert f("Build/x.loader.js") == ("application/javascript", None)
    assert f("Build/x.data") == ("application/octet-stream", None)
    assert f("StreamingAssets/aa/settings.json") == ("application/json", None)
    assert f("StreamingAssets/video/a.mp4") == ("video/mp4", None)
    assert f("StreamingAssets/video/a.webm") == ("video/webm", None)
    assert f("Build/x.wasm.br") == ("application/wasm", "br")
    assert f("Build/x.framework.js.gz") == ("application/javascript", "gzip")


def test_fetch_build_fetches_everything_and_records_checksums():
    op = site(make_catalog([BUNDLE_A, BUNDLE_B]))
    sink = MemSink()
    recs = fetcher.fetch_build(BASE.rstrip("/"), sink, opener=op, log=lambda *_: None)
    expect = set(fetcher.CORE_FILES + fetcher.VIDEO_FILES
                 + [fetcher.BUNDLE_DIR + BUNDLE_A, fetcher.BUNDLE_DIR + BUNDLE_B])
    assert set(sink.objs) == expect == {r.key for r in recs}
    for r in recs:
        body = sink.objs[r.key][0]
        assert r.size == len(body)
        assert r.sha256 == hashlib.sha256(body).hexdigest()
    assert sink.objs["Build/asw-agentic-soccer-web.wasm"][1] == "application/wasm"
    s = fetcher.manifest_summary(recs)
    assert s["fileCount"] == len(expect)
    assert s["totalBytes"] == sum(r.size for r in recs)


@pytest.mark.parametrize("bad", [
    "Build/asw-agentic-soccer-web.wasm",
    "StreamingAssets/video/opening_anim.mp4",
    fetcher.BUNDLE_DIR + BUNDLE_A,
])
def test_missing_file_raises(bad):
    op = site(make_catalog([BUNDLE_A]), missing={BASE + bad})
    with pytest.raises(fetcher.FetchError, match="failed to fetch"):
        fetcher.fetch_build(BASE, MemSink(), opener=op, sleep=lambda s: None, log=lambda *_: None)


def test_html_fallback_page_is_rejected():
    cat = make_catalog([BUNDLE_A])
    op = site(cat)
    inner = op

    def opener(url):
        if url.endswith(".wasm"):
            return Resp(b"<html></html>", ctype="text/html")
        return inner(url)
    with pytest.raises(fetcher.FetchError, match="HTML"):
        fetcher.fetch_build(BASE, MemSink(), opener=opener, sleep=lambda s: None, log=lambda *_: None)


def test_short_read_raises_and_retries():
    op = site(make_catalog([BUNDLE_A]))
    n = {"c": 0}

    def opener(url):
        if url.endswith("loader.js"):
            n["c"] += 1
            return Resp(b"abc", length=10)
        return op(url)
    with pytest.raises(fetcher.FetchError, match="short read"):
        fetcher.fetch_build(BASE, MemSink(), opener=opener, sleep=lambda s: None, log=lambda *_: None)
    assert n["c"] == 3


def test_retry_then_success():
    op = site(make_catalog([BUNDLE_A]))
    n = {"c": 0}

    def opener(url):
        if url.endswith("settings.json") and n["c"] < 2:
            n["c"] += 1
            raise urllib.error.URLError("reset")
        return op(url)
    recs = fetcher.fetch_build(BASE, MemSink(), opener=opener, sleep=lambda s: None, log=lambda *_: None)
    assert any(r.key.endswith("settings.json") for r in recs)


def test_catalog_without_bundles_fails():
    op = site(b"\x00nothing here")
    with pytest.raises(fetcher.FetchError, match="no asset bundles"):
        fetcher.fetch_build(BASE, MemSink(), opener=op, log=lambda *_: None)


class FakeS3:
    def __init__(self):
        self.objs = {}
        self.deleted = []

    def upload_fileobj(self, stream, bucket, key, ExtraArgs=None):
        data = b""
        while True:
            c = stream.read(5)
            if not c:
                break
            data += c
        self.objs[key] = (data, ExtraArgs)

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objs[Key] = (Body, {"ContentType": ContentType})

    def get_object(self, Bucket, Key):
        if Key not in self.objs:
            raise KeyError(Key)
        return {"Body": io.BytesIO(self.objs[Key][0])}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.deleted.append(o["Key"])
            self.objs.pop(o["Key"], None)


class FakeCF:
    def __init__(self):
        self.calls = []

    def create_invalidation(self, **kw):
        self.calls.append(kw)


PROPS = {"BucketName": "b", "Prefix": "wasm", "SourceUrl": BASE, "BuildVersion": "1",
         "DistributionId": "EDIST"}


def test_handler_create_uploads_with_prefix_headers_manifest_and_invalidation():
    op, s3, cf = site(make_catalog([BUNDLE_A])), FakeS3(), FakeCF()
    res = handler.on_event({"RequestType": "Create", "ResourceProperties": PROPS}, s3=s3, cf=cf, opener=op)
    wasm = s3.objs["wasm/Build/asw-agentic-soccer-web.wasm"]
    assert wasm[1] == {"ContentType": "application/wasm"}
    assert "wasm/" + fetcher.BUNDLE_DIR + BUNDLE_A in s3.objs
    manifest = json.loads(s3.objs["wasm/.unity-build-manifest.json"][0])
    rec = next(f for f in manifest["files"] if f["key"] == "Build/asw-agentic-soccer-web.wasm")
    assert rec["sha256"] == hashlib.sha256(wasm[0]).hexdigest() and rec["size"] == len(wasm[0])
    assert cf.calls[0]["DistributionId"] == "EDIST"
    assert cf.calls[0]["InvalidationBatch"]["Paths"]["Items"] == ["/wasm/*"]
    d = res["Data"]
    assert d["FileCount"] == len(manifest["files"]) and d["BuildVersion"] == "1"
    assert len(json.dumps(d)) < 4000


def test_handler_failure_raises_clear_message_and_no_invalidation():
    op = site(make_catalog([BUNDLE_A]), missing={BASE + "Build/asw-agentic-soccer-web.data"})
    s3, cf = FakeS3(), FakeCF()
    with pytest.raises(RuntimeError, match="Unity build fetch from .* failed"):
        handler.fetch_into_bucket(PROPS, s3, cf, opener=op, sleep=lambda s: None)
    assert not cf.calls and "wasm/.unity-build-manifest.json" not in s3.objs


def test_update_same_version_does_not_refetch_but_new_version_does():
    op, s3, cf = site(make_catalog([BUNDLE_A])), FakeS3(), FakeCF()
    handler.on_event({"RequestType": "Create", "ResourceProperties": PROPS}, s3=s3, cf=cf, opener=op)
    n = len(op.calls)
    ev = {"RequestType": "Update", "ResourceProperties": {**PROPS, "DistributionId": "E2"},
          "OldResourceProperties": PROPS}
    handler.on_event(ev, s3=s3, cf=cf, opener=op)
    assert len(op.calls) == n and len(cf.calls) == 1
    ev["ResourceProperties"] = {**PROPS, "BuildVersion": "2"}
    handler.on_event(ev, s3=s3, cf=cf, opener=op)
    assert len(op.calls) > n and len(cf.calls) == 2


def test_update_removes_stale_objects():
    op, s3, cf = site(make_catalog([BUNDLE_A])), FakeS3(), FakeCF()
    handler.on_event({"RequestType": "Create", "ResourceProperties": PROPS}, s3=s3, cf=cf, opener=op)
    op2 = site(make_catalog([BUNDLE_B]))
    handler.on_event({"RequestType": "Update", "ResourceProperties": {**PROPS, "BuildVersion": "2"},
                      "OldResourceProperties": PROPS}, s3=s3, cf=cf, opener=op2)
    assert "wasm/" + fetcher.BUNDLE_DIR + BUNDLE_A not in s3.objs
    assert "wasm/" + fetcher.BUNDLE_DIR + BUNDLE_B in s3.objs


def test_delete_removes_only_recorded_objects():
    op, s3, cf = site(make_catalog([BUNDLE_A])), FakeS3(), FakeCF()
    handler.on_event({"RequestType": "Create", "ResourceProperties": PROPS}, s3=s3, cf=cf, opener=op)
    s3.objs["wasm/other.txt"] = (b"x", {})
    handler.on_event({"RequestType": "Delete", "PhysicalResourceId": "unity-build",
                      "ResourceProperties": PROPS}, s3=s3, cf=cf)
    assert list(s3.objs) == ["wasm/other.txt"]


def test_delete_never_raises():
    class Boom(FakeS3):
        def get_object(self, **kw):
            raise RuntimeError("denied")
    handler.on_event({"RequestType": "Delete", "ResourceProperties": PROPS}, s3=Boom(), cf=FakeCF())
