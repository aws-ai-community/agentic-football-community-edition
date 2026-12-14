"""CloudFormation custom resource: provision the avatar images in the frontend bucket.
Runs behind the CDK ``custom-resources.Provider`` framework (``onEvent``).
Reads the Unity Addressables bundles that the Unity build fetch already put
under ``<SourcePrefix>/StreamingAssets/aa/WebGL/`` in the bucket, extracts the
player sprites and coach portraits, and writes them under ``<Prefix>/``
(default ``avatars``). Properties: BucketName, Prefix, SourcePrefix,
DistributionId, SourceUrl, BuildVersion, ExtractorVersion.

Extraction problems never fail the deploy: any image that cannot be produced
is replaced by a generic placeholder with the same name, a warning is logged,
and the manifest and the ``AvatarStatus`` output say which case applied
(``extracted``, ``partial`` or ``placeholders``). Like the Unity fetch, this
runs again on Create and when SourceUrl, BuildVersion or ExtractorVersion
change; any other Update leaves the objects as they are.
"""
from __future__ import annotations
import hashlib
import json
import uuid
from typing import Any, Callable, Dict, List, Optional

try:  # package import (tests)
    from . import extractor, placeholders
except ImportError:  # Lambda: handler.py sits at the asset root
    import extractor  # type: ignore
    import placeholders  # type: ignore

PHYSICAL_ID = "avatar-art"
MANIFEST_NAME = ".avatar-manifest.json"
BUNDLE_DIR = "StreamingAssets/aa/WebGL/"


def _clients():
    import boto3  # imported lazily: provided by the Lambda runtime
    return boto3.client("s3"), boto3.client("cloudfront")


def _read_manifest(s3, bucket: str, prefix: str) -> Optional[Dict[str, Any]]:
    try:
        obj = s3.get_object(Bucket=bucket, Key=f"{prefix}/{MANIFEST_NAME}")
        return json.loads(obj["Body"].read())
    except Exception:  # noqa: BLE001 - missing/unreadable manifest means "nothing recorded"
        return None


def _bundle_loader(s3, bucket: str, source_prefix: str) -> Callable[[str], Optional[bytes]]:
    def load(name_prefix: str) -> Optional[bytes]:
        resp = s3.list_objects_v2(
            Bucket=bucket, Prefix=f"{source_prefix}/{BUNDLE_DIR}{name_prefix}", MaxKeys=1)
        contents = resp.get("Contents") or []
        if not contents:
            return None
        return s3.get_object(Bucket=bucket, Key=contents[0]["Key"])["Body"].read()
    return load


def _data(manifest: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "Status": manifest["status"],
        "ExtractedCount": manifest["extractedCount"],
        "FileCount": len(manifest["files"]),
        "ManifestKey": manifest["manifestKey"],
    }


def provision(props: Dict[str, Any], s3, cf, log: Callable[[str], None] = print,
              load_bundle: Optional[Callable[[str], Optional[bytes]]] = None) -> Dict[str, Any]:
    bucket, prefix = props["BucketName"], props.get("Prefix", "avatars").strip("/")
    source_prefix = props.get("SourcePrefix", "wasm").strip("/")
    outputs: Dict[str, bytes] = {}
    problems: Dict[str, str] = {}
    try:
        loader = load_bundle or _bundle_loader(s3, bucket, source_prefix)
        outputs, problems = extractor.extract(loader, log=log)
    except Exception as e:  # noqa: BLE001 - never fail the deploy over avatar art
        outputs = {}
        problems = {s.output: f"extraction failed: {e}" for s in extractor.specs()}
    fallback = placeholders.all_placeholders() if len(outputs) < len(extractor.specs()) else {}
    files: List[Dict[str, Any]] = []
    for spec in extractor.specs():
        real = spec.output in outputs
        body = outputs[spec.output] if real else fallback[spec.output]
        key = f"{prefix}/{spec.output}"
        s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="image/png")
        files.append({
            "key": spec.output, "size": len(body), "sha256": hashlib.sha256(body).hexdigest(),
            "contentType": "image/png", "source": "extracted" if real else "placeholder",
        })
    extracted = sum(1 for f in files if f["source"] == "extracted")
    status = "extracted" if extracted == len(files) else ("partial" if extracted else "placeholders")
    if status != "extracted":
        log(f"WARNING: real avatar images were not fully extracted (status: {status}); "
            f"serving generic placeholders for {len(files) - extracted} of {len(files)} files. "
            "The deploy continues and the UI still works. Details follow.")
        for name, reason in sorted(problems.items()):
            log(f"WARNING: avatar {name}: {reason}")
    manifest = {
        "status": status,
        "extractedCount": extracted,
        "buildVersion": str(props.get("BuildVersion", "")),
        "sourceUrl": props.get("SourceUrl", ""),
        "extractorVersion": str(props.get("ExtractorVersion", "")),
        "files": files,
        "problems": problems,
        "manifestKey": f"{prefix}/{MANIFEST_NAME}",
    }
    s3.put_object(Bucket=bucket, Key=manifest["manifestKey"],
                  Body=json.dumps(manifest, indent=1).encode(), ContentType="application/json")
    dist = props.get("DistributionId")
    if dist:
        cf.create_invalidation(
            DistributionId=dist,
            InvalidationBatch={"Paths": {"Quantity": 1, "Items": [f"/{prefix}/*"]},
                               "CallerReference": str(uuid.uuid4())},
        )
    return _data(manifest)


def _rerun_key(props: Dict[str, Any]):
    return (props.get("SourceUrl"), str(props.get("BuildVersion")), str(props.get("ExtractorVersion")))


def on_event(event: Dict[str, Any], context: Any = None, s3=None, cf=None, load_bundle=None) -> Dict[str, Any]:
    if s3 is None or cf is None:
        s3, cf = _clients()
    props = event.get("ResourceProperties", {})
    kind = event["RequestType"]
    bucket, prefix = props["BucketName"], props.get("Prefix", "avatars").strip("/")
    if kind == "Delete":
        # Best effort: never block stack deletion on cleanup.
        try:
            manifest = _read_manifest(s3, bucket, prefix)
            if manifest:
                keys = [f"{prefix}/{f['key']}" for f in manifest.get("files", [])] + [manifest["manifestKey"]]
                s3.delete_objects(Bucket=bucket, Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True})
        except Exception as e:  # noqa: BLE001
            print(f"cleanup of /{prefix} skipped: {e}")
        return {"PhysicalResourceId": event.get("PhysicalResourceId", PHYSICAL_ID)}
    if kind == "Update":
        existing = _read_manifest(s3, bucket, prefix)
        if existing and _rerun_key(event.get("OldResourceProperties", {})) == _rerun_key(props):
            print("SourceUrl/BuildVersion/ExtractorVersion unchanged: keeping the avatar images")
            return {"PhysicalResourceId": PHYSICAL_ID, "Data": _data(existing)}
    return {"PhysicalResourceId": PHYSICAL_ID, "Data": provision(props, s3, cf, load_bundle=load_bundle)}


handler = on_event
