"""Object storage (HD-11): OCI Object Storage or the client's S3-compatible service, via the S3 API.

Two buckets (03 Data architecture):
  quarantine  uploaded originals, kept unchanged for audit and re-scan
  published   served copies, one folder per app version, read-only to the app server

`fs` backend: a local folder with the same layout, for development and tests only.
"""
from __future__ import annotations

import mimetypes
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Protocol

from .config import get_config

QUARANTINE = "quarantine"
PUBLISHED = "published"


class Store(Protocol):
    def put(self, bucket: str, key: str, data: bytes, content_type: str | None = None) -> None: ...
    def get(self, bucket: str, key: str) -> bytes | None: ...
    def delete_prefix(self, bucket: str, prefix: str) -> int: ...


def _safe_key(key: str) -> str:
    p = PurePosixPath(key)
    if p.is_absolute() or ".." in p.parts or not key:
        raise ValueError("bad object key")
    return p.as_posix()


class FsStore:
    def __init__(self, root: str):
        self.root = Path(root)

    def _path(self, bucket: str, key: str) -> Path:
        return self.root / bucket / _safe_key(key)

    def put(self, bucket, key, data, content_type=None):
        p = self._path(bucket, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(p)

    def get(self, bucket, key):
        try:
            p = self._path(bucket, key)
        except ValueError:
            return None
        return p.read_bytes() if p.is_file() else None

    def delete_prefix(self, bucket, prefix):
        import shutil
        base = self.root / bucket / _safe_key(prefix.rstrip("/"))
        if not base.exists():
            return 0
        n = sum(1 for f in base.rglob("*") if f.is_file())
        shutil.rmtree(base)
        return n


class S3Store:
    def __init__(self):
        import boto3
        from botocore.config import Config as BotoConfig
        cfg = get_config()
        # Credentials come from the standard AWS_* variables (OCI "customer secret keys" on OCI).
        self.s3 = boto3.client("s3", endpoint_url=cfg.s3_endpoint or None, region_name=cfg.s3_region,
                               config=BotoConfig(s3={"addressing_style": "path"}, retries={"max_attempts": 4}))
        self.names = {QUARANTINE: cfg.bucket_quarantine, PUBLISHED: cfg.bucket_published}

    def put(self, bucket, key, data, content_type=None):
        self.s3.put_object(Bucket=self.names[bucket], Key=_safe_key(key), Body=data,
                           ContentType=content_type or mimetypes.guess_type(key)[0] or "application/octet-stream")

    def get(self, bucket, key):
        try:
            return self.s3.get_object(Bucket=self.names[bucket], Key=_safe_key(key))["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None
        except ValueError:
            return None

    def delete_prefix(self, bucket, prefix):
        n = 0
        paginator = self.s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.names[bucket], Prefix=_safe_key(prefix.rstrip("/")) + "/"):
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                self.s3.delete_objects(Bucket=self.names[bucket], Delete={"Objects": keys})
                n += len(keys)
        return n


@lru_cache
def store() -> Store:
    cfg = get_config()
    return S3Store() if cfg.storage == "s3" else FsStore(cfg.fs_root)
