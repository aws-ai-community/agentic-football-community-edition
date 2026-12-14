"""CloudFormation custom resource: fetch the Unity WebGL build into the frontend bucket.

Runs behind the CDK ``custom-resources.Provider`` framework (``onEvent``).

Properties: SourceUrl, BuildVersion, BucketName, Prefix (default ``wasm``),
DistributionId. The fetch happens on Create and on Update when SourceUrl or
BuildVersion changed; any other Update leaves the objects as they are.
Delete removes the objects this resource wrote (listed in the manifest).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, List, Optional

try:  # package import (tests, CDK asset root is this directory's parent)
    from . import fetcher
except ImportError:  # Lambda: handler.py sits at the asset root
    import fetcher  # type: ignore

PHYSICAL_ID = "unity-build"
MANIFEST_NAME = ".unity-build-manifest.json"


class S3Sink:
    def __init__(self, s3, bucket: str, prefix: str):
        self.s3, self.bucket, self.prefix = s3, bucket, prefix.strip("/")

    def object_key(self, key: str) -> str:
        return f"{self.prefix}/{key}"

    def put(self, key, stream, content_type, content_encoding):
        extra = {"ContentType": content_type}
        if content_encoding:
            extra["ContentEncoding"] = content_encoding
        self.s3.upload_fileobj(stream, self.bucket, self.object_key(key), ExtraArgs=extra)


def _clients():
    import boto3  # imported lazily: provided by the Lambda runtime
    return boto3.client("s3"), boto3.client("cloudfront")


def _read_manifest(s3, bucket: str, prefix: str) -> Optional[Dict[str, Any]]:
    try:
        obj = s3.get_object(Bucket=bucket, Key=f"{prefix}/{MANIFEST_NAME}")
        return json.loads(obj["Body"].read())
    except Exception:  # noqa: BLE001 - missing/unreadable manifest means "nothing recorded"
        return None


def _delete_keys(s3, bucket: str, keys: List[str]) -> None:
    for i in range(0, len(keys), 1000):
        chunk = keys[i:i + 1000]
        s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in chunk], "Quiet": True})


def _data(manifest: Dict[str, Any], version: str, source: str) -> Dict[str, Any]:
    s = manifest["summary"]
    return {
        "BuildVersion": version,
        "SourceUrl": source,
        "FileCount": s["fileCount"],
        "TotalBytes": s["totalBytes"],
        "ManifestSha256": s["manifestSha256"],
        "ManifestKey": manifest["manifestKey"],
    }


def fetch_into_bucket(props: Dict[str, Any], s3, cf, opener=None, sleep=time.sleep) -> Dict[str, Any]:
    bucket, prefix = props["BucketName"], props.get("Prefix", "wasm").strip("/")
    source = props.get("SourceUrl") or fetcher.DEFAULT_SOURCE_URL
    version = str(props.get("BuildVersion", ""))
    previous = _read_manifest(s3, bucket, prefix)
    sink = S3Sink(s3, bucket, prefix)
    kwargs = {"opener": opener} if opener else {}
    try:
        records = fetcher.fetch_build(source, sink, sleep=sleep, **kwargs)
    except fetcher.FetchError as e:
        raise RuntimeError(
            f"Unity build fetch from {source} failed: {e}. Nothing was deployed for /{prefix}. "
            "Check the source URL (stack prop/context 'unityBuildSourceUrl'), or deploy with "
            "-c unityBuildSource=local after running ./download-unity-build.sh."
        ) from e
    manifest = {
        "buildVersion": version,
        "sourceUrl": source,
        "summary": fetcher.manifest_summary(records),
        "files": [r.as_dict() for r in records],
    }
    manifest["manifestKey"] = f"{prefix}/{MANIFEST_NAME}"
    s3.put_object(
        Bucket=bucket, Key=manifest["manifestKey"],
        Body=json.dumps(manifest, indent=1).encode(), ContentType="application/json",
    )
    # Drop objects from an earlier fetch that the new build no longer contains.
    if previous:
        new_keys = {sink.object_key(r.key) for r in records}
        stale = [sink.object_key(f["key"]) for f in previous.get("files", [])
                 if sink.object_key(f["key"]) not in new_keys]
        if stale:
            _delete_keys(s3, bucket, stale)
    dist = props.get("DistributionId")
    if dist:
        cf.create_invalidation(
            DistributionId=dist,
            InvalidationBatch={"Paths": {"Quantity": 1, "Items": [f"/{prefix}/*"]},
                               "CallerReference": str(uuid.uuid4())},
        )
    return _data(manifest, version, source)


def on_event(event: Dict[str, Any], context: Any = None, s3=None, cf=None, opener=None) -> Dict[str, Any]:
    if s3 is None or cf is None:
        s3, cf = _clients()
    props = event.get("ResourceProperties", {})
    kind = event["RequestType"]
    bucket, prefix = props["BucketName"], props.get("Prefix", "wasm").strip("/")
    if kind == "Delete":
        # Best effort: never block stack deletion on cleanup.
        try:
            manifest = _read_manifest(s3, bucket, prefix)
            if manifest:
                keys = [f"{prefix}/{f['key']}" for f in manifest.get("files", [])]
                _delete_keys(s3, bucket, keys + [manifest["manifestKey"]])
        except Exception as e:  # noqa: BLE001
            print(f"cleanup of /{prefix} skipped: {e}")
        return {"PhysicalResourceId": event.get("PhysicalResourceId", PHYSICAL_ID)}
    if kind == "Update":
        old = event.get("OldResourceProperties", {})
        same = (old.get("SourceUrl"), str(old.get("BuildVersion"))) == (
            props.get("SourceUrl"), str(props.get("BuildVersion")))
        existing = _read_manifest(s3, bucket, prefix)
        if same and existing:
            print("SourceUrl/BuildVersion unchanged: keeping the fetched build")
            return {"PhysicalResourceId": PHYSICAL_ID,
                    "Data": _data(existing, str(props.get("BuildVersion", "")), existing["sourceUrl"])}
    data = fetch_into_bucket(props, s3, cf, opener=opener)
    return {"PhysicalResourceId": PHYSICAL_ID, "Data": data}


handler = on_event
