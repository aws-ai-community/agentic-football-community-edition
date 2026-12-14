import json
import struct
import sys
import types
import zlib

import pytest

from avatar_extract import extractor, handler, placeholders

BUCKET = "bkt"


def png_info(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h, depth, ctype = struct.unpack(">IIBB", data[16:26])
    return w, h, depth, ctype


def png_pixels(data):
    """Decode the filter-0 PNGs written by placeholders.encode_png."""
    w, h, _, ctype = png_info(data)
    bpp = {2: 3, 6: 4}[ctype]
    idat = b""
    pos = 8
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        if data[pos + 4:pos + 8] == b"IDAT":
            idat += data[pos + 8:pos + 8 + n]
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride = 1 + w * bpp
    return [[tuple(raw[y * stride + 1 + x * bpp:y * stride + 1 + (x + 1) * bpp]) for x in range(w)]
            for y in range(h)]


# --------------------------------------------------------------- placeholders
def test_placeholder_names_cover_every_avatar_file():
    names = set(placeholders.all_placeholders())
    assert names == {s.output for s in extractor.specs()}
    assert len(names) == 17


def test_placeholder_formats_match_the_real_images():
    out = placeholders.all_placeholders()
    assert png_info(out["F_RedHair.diffuse.png"]) == (64, 64, 8, 6)   # RGBA
    assert png_info(out["F_RedHair.mask.png"]) == (64, 64, 8, 2)      # RGB
    assert png_info(out["Male_White.png"]) == (512, 512, 8, 6)        # RGBA


def test_placeholder_sprite_is_tintable():
    diffuse, mask = placeholders.sprite_pair()
    d, m = png_pixels(diffuse), png_pixels(mask)
    regions = set()
    opaque = 0
    for y in range(64):
        for x in range(64):
            if d[y][x][3] == 255:
                opaque += 1
                regions.add(m[y][x])
            else:
                assert d[y][x] == (0, 0, 0, 0)
    assert opaque > 500
    assert regions == {(255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)}


def test_placeholder_coach_is_not_empty():
    px = png_pixels(placeholders.coach_portrait())
    assert px[256][256][3] == 255 and px[0][0][3] == 0


# ------------------------------------------------------------------ extractor
class FakeImage:
    def __init__(self, size, tag):
        self.size, self.tag = (size, size), tag

    def convert(self, mode):
        self.mode = mode
        return self

    def save(self, buf, format):
        buf.write(f"PNG:{self.tag}:{self.mode}".encode())


class FakeTex:
    def __init__(self, name, size):
        self.m_Name, self.image = name, FakeImage(size, name)


class FakeObj:
    def __init__(self, tex):
        self._t = tex
        self.type = types.SimpleNamespace(name="Texture2D")

    def read(self):
        return self._t


def install_fake_unitypy(monkeypatch, wrong_size=(), drop=()):
    def load(data):
        prefix = data.decode()
        texes = []
        for s in extractor.specs():
            if s.bundle_prefix == prefix and s.texture not in drop:
                texes.append(FakeObj(FakeTex(s.texture, 8 if s.output in wrong_size else s.size)))
        return types.SimpleNamespace(objects=texes)
    monkeypatch.setitem(sys.modules, "UnityPy", types.SimpleNamespace(load=load))


def test_specs_follow_the_bundle_and_texture_naming():
    by = {s.output: s for s in extractor.specs()}
    assert by["M_BaldHair.mask.png"].bundle_prefix == "character_m_baldhair_assets_all_"
    assert by["M_BaldHair.mask.png"].texture == "M_BaldHair_idle_Mask_001"
    assert by["F_AfricaHair.diffuse.png"].texture == "F_AfricaHair_idle_Diffuse_001"
    assert by["Female_Brown.png"].bundle_prefix == "coach_female_brown_assets_all_"
    assert by["Female_Brown.png"].texture == "coach_female_idle_brown_00000"
    assert by["Male_Yellow.png"].texture == "coach_male_idle_yellow_00000"


def test_extract_all(monkeypatch):
    install_fake_unitypy(monkeypatch)
    out, problems = extractor.extract(lambda prefix: prefix.encode())
    assert problems == {} and len(out) == 17
    assert out["F_RedHair.mask.png"] == b"PNG:F_RedHair_idle_Mask_001:RGB"
    assert out["F_RedHair.diffuse.png"] == b"PNG:F_RedHair_idle_Diffuse_001:RGBA"


def test_extract_reports_missing_bundle_texture_and_wrong_size(monkeypatch):
    install_fake_unitypy(monkeypatch, wrong_size={"Male_White.png"}, drop={"F_RedHair_idle_Mask_001"})
    out, problems = extractor.extract(
        lambda prefix: None if prefix.startswith("coach_female_brown") else prefix.encode())
    assert set(problems) == {"Female_Brown.png", "F_RedHair.mask.png", "Male_White.png"}
    assert "not found" in problems["F_RedHair.mask.png"]
    assert "expected 512x512" in problems["Male_White.png"]
    assert len(out) == 14


def test_extract_reports_unityPy_not_importable(monkeypatch):
    monkeypatch.setitem(sys.modules, "UnityPy", None)   # makes `import UnityPy` raise
    out, problems = extractor.extract(lambda prefix: b"x")
    assert out == {} and len(problems) == 17
    assert all("UnityPy could not be loaded" in v for v in problems.values())


def test_extract_survives_corrupt_bundle(monkeypatch):
    def load(data):
        raise ValueError("bad bundle")
    monkeypatch.setitem(sys.modules, "UnityPy", types.SimpleNamespace(load=load))
    out, problems = extractor.extract(lambda prefix: b"junk")
    assert out == {} and len(problems) == 17 and "bad bundle" in problems["Female_Brown.png"]


# -------------------------------------------------------------------- handler
class FakeS3:
    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.puts = []
        self.deleted = []

    def put_object(self, Bucket, Key, Body, ContentType):
        self.puts.append((Key, ContentType))
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(Key)
        body = self.objects[Key]
        return {"Body": types.SimpleNamespace(read=lambda: body)}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))[:MaxKeys]
        return {"Contents": [{"Key": k} for k in keys]}

    def delete_objects(self, Bucket, Delete, **_):
        for o in Delete["Objects"]:
            self.deleted.append(o["Key"])
            self.objects.pop(o["Key"], None)


class FakeCF:
    def __init__(self):
        self.calls = []

    def create_invalidation(self, **kw):
        self.calls.append(kw)


def props(**extra):
    p = {"BucketName": BUCKET, "Prefix": "avatars", "SourcePrefix": "wasm", "DistributionId": "D1",
         "SourceUrl": "https://x/wasm/", "BuildVersion": "1", "ExtractorVersion": "1"}
    p.update(extra)
    return p


def event(kind="Create", old=None, **extra):
    e = {"RequestType": kind, "ResourceProperties": props(**extra)}
    if old is not None:
        e["OldResourceProperties"] = old
    return e


def manifest_of(s3):
    return json.loads(s3.objects["avatars/.avatar-manifest.json"])


def test_create_extracts_writes_png_with_manifest_and_invalidation(monkeypatch):
    install_fake_unitypy(monkeypatch)
    s3, cf = FakeS3(), FakeCF()
    res = handler.on_event(event(), s3=s3, cf=cf, load_bundle=lambda p: p.encode())
    assert res["PhysicalResourceId"] == "avatar-art"
    assert res["Data"]["Status"] == "extracted" and res["Data"]["ExtractedCount"] == 17
    pngs = [(k, c) for k, c in s3.puts if k.endswith(".png")]
    assert len(pngs) == 17 and all(k.startswith("avatars/") and c == "image/png" for k, c in pngs)
    m = manifest_of(s3)
    assert m["status"] == "extracted" and {f["source"] for f in m["files"]} == {"extracted"}
    assert m["problems"] == {}
    assert cf.calls[0]["InvalidationBatch"]["Paths"]["Items"] == ["/avatars/*"]


def test_missing_bundle_falls_back_per_file_and_does_not_raise(monkeypatch, capsys):
    install_fake_unitypy(monkeypatch)
    s3, cf = FakeS3(), FakeCF()
    loader = lambda p: None if p.startswith("coach_") else p.encode()  # noqa: E731
    res = handler.on_event(event(), s3=s3, cf=cf, load_bundle=loader)
    assert res["Data"]["Status"] == "partial" and res["Data"]["ExtractedCount"] == 12
    m = manifest_of(s3)
    by = {f["key"]: f for f in m["files"]}
    assert by["Female_Brown.png"]["source"] == "placeholder"
    assert by["F_RedHair.mask.png"]["source"] == "extracted"
    assert s3.objects["avatars/Female_Brown.png"] == placeholders.coach_portrait()
    out = capsys.readouterr().out
    assert "WARNING" in out and "Female_Brown.png" in out
    assert cf.calls  # placeholders must reach viewers too


def test_unityPy_unavailable_serves_placeholders(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "UnityPy", None)
    s3, cf = FakeS3(), FakeCF()
    res = handler.on_event(event(), s3=s3, cf=cf, load_bundle=lambda p: b"x")
    assert res["Data"]["Status"] == "placeholders" and res["Data"]["ExtractedCount"] == 0
    assert {f["source"] for f in manifest_of(s3)["files"]} == {"placeholder"}
    assert len([k for k, _ in s3.puts if k.endswith(".png")]) == 17
    assert "WARNING" in capsys.readouterr().out


def test_unexpected_extractor_error_still_serves_placeholders(monkeypatch):
    def boom(load_bundle, log=print):
        raise RuntimeError("kaput")
    monkeypatch.setattr(extractor, "extract", boom)
    s3, cf = FakeS3(), FakeCF()
    res = handler.on_event(event(), s3=s3, cf=cf, load_bundle=lambda p: b"x")
    assert res["Data"]["Status"] == "placeholders"
    assert "kaput" in manifest_of(s3)["problems"]["Female_Brown.png"]


def test_bundles_are_read_from_the_bucket_wasm_prefix(monkeypatch):
    install_fake_unitypy(monkeypatch)
    # A real S3 key carries the content hash; the fake bundle body names the prefix.
    objs = {f"wasm/StreamingAssets/aa/WebGL/{p}{'0' * 32}.bundle": p.encode()
            for p in {s.bundle_prefix for s in extractor.specs()}}
    s3, cf = FakeS3(objs), FakeCF()
    res = handler.on_event(event(), s3=s3, cf=cf)
    assert res["Data"]["Status"] == "extracted"


def test_no_bundles_in_bucket_gives_placeholders(monkeypatch):
    install_fake_unitypy(monkeypatch)
    s3, cf = FakeS3(), FakeCF()
    res = handler.on_event(event(), s3=s3, cf=cf)
    assert res["Data"]["Status"] == "placeholders"


def test_update_same_inputs_keeps_images_but_changed_inputs_rerun(monkeypatch):
    install_fake_unitypy(monkeypatch)
    s3, cf = FakeS3(), FakeCF()
    handler.on_event(event(), s3=s3, cf=cf, load_bundle=lambda p: p.encode())
    s3.puts.clear()
    cf.calls.clear()
    res = handler.on_event(event("Update", old=props(), Prefix="avatars"), s3=s3, cf=cf,
                           load_bundle=lambda p: p.encode())
    assert s3.puts == [] and cf.calls == [] and res["Data"]["Status"] == "extracted"
    handler.on_event(event("Update", old=props(), BuildVersion="2"), s3=s3, cf=cf,
                     load_bundle=lambda p: p.encode())
    assert len(s3.puts) == 18 and cf.calls
    s3.puts.clear()
    handler.on_event(event("Update", old=props(), ExtractorVersion="2"), s3=s3, cf=cf,
                     load_bundle=lambda p: p.encode())
    assert len(s3.puts) == 18


def test_delete_removes_recorded_objects_and_never_raises(monkeypatch):
    install_fake_unitypy(monkeypatch)
    s3, cf = FakeS3({"avatars/other.txt": b"keep"}), FakeCF()
    handler.on_event(event(), s3=s3, cf=cf, load_bundle=lambda p: p.encode())
    handler.on_event(event("Delete"), s3=s3, cf=cf)
    assert len(s3.deleted) == 18 and "avatars/other.txt" in s3.objects

    class Boom(FakeS3):
        def get_object(self, **kw):
            raise RuntimeError("down")

        def delete_objects(self, **kw):
            raise RuntimeError("down")
    handler.on_event(event("Delete"), s3=Boom(), cf=cf)
