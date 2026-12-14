"""Fetch the Unity WebGL build from its public site (streamed, checksummed).

Pure logic, no AWS imports: the destination is a *sink* object with
``put(key, stream, content_type, content_encoding) -> None``. The Lambda
handler supplies an S3 sink; ``python -m unity_fetch.fetcher <url> <dir>``
supplies a directory sink for local, read-only checks of the source site.
"""
from __future__ import annotations

import hashlib
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Tuple

DEFAULT_SOURCE_URL = "https://agentic-football.aws.dev/wasm/"
BUILD_NAME = "asw-agentic-soccer-web"

CORE_FILES = [
    f"Build/{BUILD_NAME}.loader.js",
    f"Build/{BUILD_NAME}.framework.js",
    f"Build/{BUILD_NAME}.wasm",
    f"Build/{BUILD_NAME}.data",
    "StreamingAssets/aa/settings.json",
    "StreamingAssets/aa/catalog.bin",
]
VIDEO_FILES = [
    "StreamingAssets/video/coin_flip_left.webm",
    "StreamingAssets/video/coin_flip_right.webm",
    "StreamingAssets/video/goal_anim_4K.mp4",
    "StreamingAssets/video/opening_anim.mp4",
    "StreamingAssets/video/victory_anim.mp4",
]
# Addressables resolves bundles from {RuntimePath}/WebGL/<name>.bundle
BUNDLE_DIR = "StreamingAssets/aa/WebGL/"

# Content-Type per extension. The build is served uncompressed (no
# Content-Encoding), so none is set; ENCODING_BY_SUFFIX handles the
# Unity ".br"/".gz" naming should a mirror serve a compressed build.
CONTENT_TYPES = {
    ".js": "application/javascript",
    ".wasm": "application/wasm",
    ".data": "application/octet-stream",
    ".json": "application/json",
    ".bin": "application/octet-stream",
    ".bundle": "application/octet-stream",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".html": "text/html",
}
ENCODING_BY_SUFFIX = {".br": "br", ".gz": "gzip"}

_BUNDLE_RE = re.compile(rb"[A-Za-z0-9_\-.]*?[0-9a-f]{32}\.bundle")
_BARE_KEY_RE = re.compile(r"^[0-9a-f]{32}\.bundle$")
_USER_AGENT = "agentic-football-ce-unity-fetch/1.0"
CHUNK = 1024 * 1024


class FetchError(Exception):
    """The build could not be fetched or verified."""


def content_headers(key: str) -> Tuple[str, Optional[str]]:
    """Return (Content-Type, Content-Encoding or None) for an object key."""
    encoding = None
    base = key
    for suffix, enc in ENCODING_BY_SUFFIX.items():
        if key.endswith(suffix):
            encoding, base = enc, key[: -len(suffix)]
            break
    dot = base.rfind(".")
    ext = base[dot:].lower() if dot != -1 else ""
    return CONTENT_TYPES.get(ext, "application/octet-stream"), encoding


def parse_catalog_bundles(catalog: bytes) -> List[str]:
    """Return the sorted, unique bundle file names referenced by catalog.bin.

    catalog.bin stores strings with a 4-byte little-endian length prefix, so the
    byte before a string is its length's low byte. The catalog also holds
    "<32 hex>.bundle" strings, which are dependency keys, not file names, and
    are skipped. A prefix byte
    that happens to be an alphanumeric character sticks to the front of the
    regex match (as can the tail of the preceding string), so each candidate is
    trimmed to the shortest suffix whose length equals the byte before it. A
    false match inside a real name would need a character code equal to the
    remaining length (>= 39), which only letters could give, and those imply a
    remaining length of 97+; real names are shorter.
    """
    names = set()
    for m in _BUNDLE_RE.finditer(catalog):
        raw = m.group(0)
        start = m.start()
        chosen = None
        for k in range(len(raw) - 1, -1, -1):
            prev = raw[k - 1] if k > 0 else (catalog[start - 1] if start > 0 else None)
            if prev is not None and prev == len(raw) - k:
                chosen = raw[k:]
                break
        name = (chosen or raw).decode("ascii")
        if not _BARE_KEY_RE.match(name):
            names.add(name)
    return sorted(names)


class _HashingReader:
    """File-like wrapper that hashes and counts what is read through it."""

    def __init__(self, resp):
        self._resp = resp
        self.sha = hashlib.sha256()
        self.size = 0

    def read(self, n: int = -1) -> bytes:
        data = self._resp.read(n if n and n > 0 else CHUNK)
        self.sha.update(data)
        self.size += len(data)
        return data


Opener = Callable[[str], object]


def _default_open(url: str):
    req = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept-Encoding": "identity"}
    )
    return urllib.request.urlopen(req, timeout=60)


def _get_bytes(url: str, opener: Opener) -> bytes:
    resp = opener(url)
    try:
        return resp.read()
    finally:
        resp.close()


@dataclass
class FileRecord:
    key: str
    size: int
    sha256: str
    content_type: str
    content_encoding: Optional[str]

    def as_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {
            "key": self.key, "size": self.size, "sha256": self.sha256,
            "contentType": self.content_type,
        }
        if self.content_encoding:
            d["contentEncoding"] = self.content_encoding
        return d


def _transfer(url: str, key: str, sink, opener: Opener, retries: int, sleep) -> FileRecord:
    ctype, cenc = content_headers(key)
    last: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        resp = None
        try:
            resp = opener(url)
            status = getattr(resp, "status", 200)
            if status != 200:
                raise FetchError(f"HTTP {status}")
            headers = getattr(resp, "headers", None)
            ctype_up = (headers.get("Content-Type") or "") if headers else ""
            if ctype_up.lower().startswith("text/html") and not key.endswith(".html"):
                # SPA-style fallback page instead of the real file.
                raise FetchError("got an HTML page instead of the file")
            expected = headers.get("Content-Length") if headers else None
            reader = _HashingReader(resp)
            sink.put(key, reader, ctype, cenc)
            if expected is not None and int(expected) != reader.size:
                raise FetchError(f"short read: got {reader.size} of {expected} bytes")
            if reader.size == 0:
                raise FetchError("empty response")
            return FileRecord(key, reader.size, reader.sha.hexdigest(), ctype, cenc)
        except (FetchError, urllib.error.URLError, OSError, ValueError) as e:
            last = e
            if attempt < retries:
                sleep(2 ** attempt)
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass
    raise FetchError(f"failed to fetch {url}: {last}") from last


def fetch_build(
    source_url: str,
    sink,
    *,
    opener: Opener = _default_open,
    retries: int = 3,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> List[FileRecord]:
    """Fetch every file of the build into ``sink``; raise FetchError on any failure."""
    base = source_url if source_url.endswith("/") else source_url + "/"
    records: List[FileRecord] = []

    def one(key: str) -> FileRecord:
        log(f"fetching {key}")
        rec = _transfer(base + key, key, sink, opener, retries, sleep)
        log(f"  {rec.size} bytes sha256={rec.sha256}")
        records.append(rec)
        return rec

    for key in CORE_FILES:
        one(key)
    # The catalog is read from the source (small) to find the bundle list.
    try:
        catalog = _get_bytes(base + "StreamingAssets/aa/catalog.bin", opener)
    except Exception as e:  # noqa: BLE001
        raise FetchError(f"could not read catalog.bin: {e}") from e
    bundles = parse_catalog_bundles(catalog)
    if not bundles:
        raise FetchError("catalog.bin lists no asset bundles; refusing a partial build")
    log(f"catalog.bin references {len(bundles)} bundles")
    for name in bundles:
        one(BUNDLE_DIR + name)
    for key in VIDEO_FILES:
        one(key)
    return sorted(records, key=lambda r: r.key)


def manifest_summary(records: Iterable[FileRecord]) -> Dict[str, object]:
    recs = list(records)
    digest = hashlib.sha256()
    for r in sorted(recs, key=lambda r: r.key):
        digest.update(f"{r.key}\t{r.size}\t{r.sha256}\n".encode())
    return {
        "fileCount": len(recs),
        "totalBytes": sum(r.size for r in recs),
        "manifestSha256": digest.hexdigest(),
    }


class DirSink:
    """Writes into a local directory (used for read-only checks of the source)."""

    def __init__(self, root: str):
        self.root = root

    def put(self, key, stream, content_type, content_encoding):
        import os
        path = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)


if __name__ == "__main__":  # pragma: no cover
    import json
    url, out = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else (DEFAULT_SOURCE_URL, sys.argv[1])
    recs = fetch_build(url, DirSink(out))
    print(json.dumps({"summary": manifest_summary(recs), "files": [r.as_dict() for r in recs]}, indent=1))
