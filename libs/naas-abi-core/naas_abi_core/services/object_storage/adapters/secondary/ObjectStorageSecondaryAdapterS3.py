from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from queue import Queue
from typing import BinaryIO

import boto3
from botocore.exceptions import ClientError
from naas_abi_core.services.object_storage.ObjectStoragePort import (
    Exceptions,
    IObjectStorageAdapter,
    ObjectMetaData,
    ObjectSummaries,
    ObjectSummary,
    collect_summaries,
)


class ObjectStorageSecondaryAdapterS3(IObjectStorageAdapter):
    """S3 implementation of the Object Storage adapter using boto3."""

    def __init__(
        self,
        bucket_name: str,
        access_key_id: str,
        secret_access_key: str,
        base_prefix: str = "",
        session_token: str | None = None,
        endpoint_url: str | None = None,
        region_name: str | None = None,
    ):
        """Initialize S3 adapter with bucket name and credentials.

        Args:
            bucket_name (str): Name of the S3 bucket to use
            access_key_id (str): AWS access key ID
            secret_access_key (str): AWS secret access key
            base_prefix (str, optional): Base prefix to prepend to all operations. Defaults to ""
            session_token (str, optional): AWS session token. Defaults to None
            endpoint_url (str, optional): Custom endpoint (MinIO, R2, ...). Defaults to None
            region_name (str, optional): Region to sign requests with (e.g. "auto" for
                Cloudflare R2). Defaults to None
        """
        self.bucket_name = bucket_name
        self.base_prefix = base_prefix.rstrip("/")  # Remove trailing slash if present

        if endpoint_url:
            self.s3_client = boto3.client(
                "s3",
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                aws_session_token=session_token,
                endpoint_url=endpoint_url,
                region_name=region_name,
            )
        else:
            self.s3_client = boto3.client(
                "s3",
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                aws_session_token=session_token,
                region_name=region_name,
            )

    def __get_full_key(self, prefix: str, key: str | None = None) -> str:
        """Construct full key path including base prefix.

        Args:
            prefix (str): Prefix/folder path
            key (str, optional): Object key name

        Returns:
            str: Full key path
        """
        normalized_prefix = self.__normalize_key_part(prefix)
        normalized_key = self.__normalize_key_part(key)
        parts = [
            part
            for part in [self.base_prefix, normalized_prefix, normalized_key]
            if part
        ]
        full_key = "/".join(parts)
        if key is None and full_key:
            return f"{full_key}/"
        return full_key

    @staticmethod
    def __normalize_key_part(value: str | None) -> str:
        if not value:
            return ""
        return "/".join(part for part in value.split("/") if part)

    def __object_exists(self, prefix: str, key: str | None = None) -> bool:
        """Check if an object exists in S3.

        Args:
            prefix (str): Prefix/folder path
            key (str, optional): Object key name

        Returns:
            bool: True if exists, raises exception if not
        """
        try:
            if key is None:
                # Check if prefix exists by listing objects
                response = self.s3_client.list_objects_v2(
                    Bucket=self.bucket_name,
                    Prefix=self.__get_full_key(prefix),
                    MaxKeys=1,
                )
                if "Contents" not in response:
                    raise Exceptions.ObjectNotFound(f"Prefix {prefix} not found")
            else:
                # Check specific object
                self.s3_client.head_object(
                    Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key)
                )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] in ["404", "NoSuchKey"]:
                raise Exceptions.ObjectNotFound(f"Object {prefix}/{key} not found")
            raise

    def get_object(self, prefix: str, key: str) -> bytes:
        """Get object from S3 bucket.

        Args:
            prefix (str): Prefix/folder path
            key (str): Object key name

        Returns:
            bytes: Object content
        """
        self.__object_exists(prefix, key)

        response = self.s3_client.get_object(
            Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key)
        )
        return response["Body"].read()

    @contextmanager
    def get_object_stream(self, prefix: str, key: str) -> Iterator[BinaryIO]:
        """Stream object body without buffering it in memory.

        boto3's ``GetObject`` response carries a ``StreamingBody`` (a
        file-like wrapper over the underlying urllib3 response). We yield
        it directly so callers can ``read(n)`` or feed it to ijson, then
        close it on exit so the HTTP connection returns to the pool.
        """
        self.__object_exists(prefix, key)

        response = self.s3_client.get_object(
            Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key)
        )
        body = response["Body"]
        try:
            yield body
        finally:
            body.close()

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        """Put object into S3 bucket.

        Args:
            prefix (str): Prefix/folder path
            key (str): Object key name
            content (bytes): Content to upload
        """
        self.s3_client.put_object(
            Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key), Body=content
        )

    def put_object_stream(self, prefix: str, key: str, stream: BinaryIO) -> None:
        """Stream ``stream`` to S3 without buffering it whole (multipart upload)."""
        self.s3_client.upload_fileobj(
            stream, self.bucket_name, self.__get_full_key(prefix, key)
        )

    def delete_object(self, prefix: str, key: str) -> None:
        """Delete object from S3 bucket.

        Args:
            prefix (str): Prefix/folder path
            key (str): Object key name
        """
        self.__object_exists(prefix, key)

        self.s3_client.delete_object(
            Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key)
        )

    def list_objects(self, prefix: str, queue: Queue | None = None) -> list[str]:
        """List objects in S3 bucket with given prefix.

        Args:
            prefix (str): Prefix/folder path to list

        Returns:
            list[str]: List of object keys at depth 1 only (direct children)
        """
        self.__object_exists(prefix)

        objects = []
        paginator = self.s3_client.get_paginator("list_objects_v2")

        for page in paginator.paginate(
            Bucket=self.bucket_name,
            Prefix=self.__get_full_key(prefix),
            Delimiter="/",  # This makes it list only one level deep
        ):
            # Get regular objects at this level
            if "Contents" in page:
                for obj in page["Contents"]:
                    # Remove base prefix from returned keys
                    key = obj["Key"]
                    if self.base_prefix:
                        key = key.replace(f"{self.base_prefix}/", "", 1)
                    if key != "":
                        objects.append(key)
                        if queue:
                            queue.put(key)

            # Get subfolders at this level
            if "CommonPrefixes" in page:
                for prefix_obj in page["CommonPrefixes"]:
                    prefix_key = prefix_obj["Prefix"]
                    if self.base_prefix:
                        prefix_key = prefix_key.replace(f"{self.base_prefix}/", "", 1)
                    if prefix_key != "":
                        objects.append(prefix_key)
                        if queue:
                            queue.put(prefix_key)
        return objects

    def list_objects_recursive(
        self, prefix: str, queue: Queue | None = None
    ) -> list[str]:
        """List every object at or beneath *prefix*, at any nesting depth.

        Args:
            prefix (str): Prefix/folder path to walk

        Returns:
            list[str]: Object keys at any depth. No ``Delimiter`` is sent, so S3
                returns the flattened subtree and never a CommonPrefixes entry,
                which is why no directory placeholders can appear here.
        """
        self.__object_exists(prefix)

        objects = []
        paginator = self.s3_client.get_paginator("list_objects_v2")

        for page in paginator.paginate(
            Bucket=self.bucket_name,
            Prefix=self.__get_full_key(prefix),
        ):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if self.base_prefix:
                    key = key.replace(f"{self.base_prefix}/", "", 1)
                # A zero-byte marker object whose key ends in "/" is how some
                # tools represent a folder; it is not a retrievable object.
                if key == "" or key.endswith("/"):
                    continue
                objects.append(key)
                if queue:
                    queue.put(key)
        return objects

    def list_objects_recursive_summaries(
        self,
        prefix: str,
        max_objects: int | None = None,
        max_bytes: int | None = None,
    ) -> ObjectSummaries:
        """``list_objects_recursive`` with each object's ``Size`` and
        ``LastModified``, which ``list_objects_v2`` returns anyway: no request
        per object. Pages are fetched only until a limit is passed."""
        self.__object_exists(prefix)

        def walk() -> Iterator[ObjectSummary]:
            paginator = self.s3_client.get_paginator("list_objects_v2")
            for page in paginator.paginate(
                Bucket=self.bucket_name,
                Prefix=self.__get_full_key(prefix),
            ):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if self.base_prefix:
                        key = key.replace(f"{self.base_prefix}/", "", 1)
                    if key == "" or key.endswith("/"):
                        continue  # a folder marker, as in list_objects_recursive
                    yield ObjectSummary(
                        path=key,
                        size_bytes=int(obj.get("Size", 0)),
                        modified_time=obj.get("LastModified"),
                    )

        return collect_summaries(walk(), max_objects, max_bytes)

    def get_object_metadata(self, prefix: str, key: str) -> ObjectMetaData:
        """Get object metadata from S3.

        Args:
            prefix (str): Prefix/folder path
            key (str): Object key name

        Returns:
            Dict[str, Any]: Object metadata including size and modified date
        """
        self.__object_exists(prefix, key)

        # Fields returned by the head_object method
        # ContentLength → Size of the object in bytes
        # LastModified → When the object was last updated
        # ETag → Usually the MD5 hash (not always for multipart uploads)
        # ContentType → MIME type (e.g., image/png, text/plain)
        # Metadata → Custom user-defined metadata
        # StorageClass → Storage tier (STANDARD, GLACIER, etc.)
        # VersionId → Present if versioning is enabled
        # ServerSideEncryption → Encryption type used
        response = self.s3_client.head_object(
            Bucket=self.bucket_name, Key=self.__get_full_key(prefix, key)
        )

        last_modified = response.get("LastModified")
        last_modified_date = (
            datetime.fromisoformat(last_modified.isoformat()) if last_modified else None
        )

        full_key = self.__get_full_key(prefix, key)
        file_path = (
            f"s3://{self.bucket_name}/{full_key}"
            if full_key
            else f"s3://{self.bucket_name}"
        )

        return ObjectMetaData(
            file_path=file_path,
            file_name=key.split("/")[-1] if key else "",
            file_size_bytes=response.get("ContentLength", 0),
            created_time=None,
            modified_time=last_modified_date,
            accessed_time=None,
            permissions=None,
            mime_type=response.get("ContentType", "") or None,
            encoding=None,
        )
