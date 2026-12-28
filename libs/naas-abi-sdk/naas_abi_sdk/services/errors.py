"""Portable domain failures; engine exception classes are not imported."""

from naas_abi_sdk.transport import RPCError


class ServiceError(RPCError):
    pass


class ObjectNotFound(ServiceError):
    pass


class ObjectAlreadyExists(ServiceError):
    pass


class DocumentNotFound(ServiceError):
    pass


class CollectionNotFound(ServiceError):
    pass


class EmbeddingModelLocked(ServiceError):
    """A collection holding vectors keeps its embedding model: re-embed into a new
    collection to change it."""


class VersionConflict(ServiceError):
    pass


class UniqueViolation(ServiceError):
    pass


class PartitionMismatch(ServiceError):
    """A write would move a document to another partition, or a batch names a
    document of another partition."""


class CacheNotFoundError(ServiceError):
    pass


class CacheExpiredError(ServiceError):
    pass


class KVNotFoundError(ServiceError):
    pass


class SecretAuthenticationError(ServiceError):
    pass


class PermissionDenied(ServiceError, PermissionError):
    """The caller can see the resource but may not perform the action (IAM §5.4)."""


class GrantNotHeld(PermissionDenied):
    """A change would give more than the caller holds (IAM, "Grant only what you
    hold"); the message names the statement, action and resource."""


class NotFound(ServiceError, LookupError):
    """Generic not-found, IAM's own records included."""


class Conflict(ServiceError):
    """A taken name or identity, an attached or a managed policy (IAM)."""


class RevisionConflict(ServiceError):
    """A policy changed since the revision an update was based on (IAM)."""


class TokenRejected(ServiceError):
    """An identity provider's token is not accepted; ``code`` is ``TOKEN_<REASON>``
    (``TOKEN_EXPIRED``, ``TOKEN_WRONG_AUDIENCE``, ``TOKEN_UNKNOWN_ISSUER``...)."""

    @property
    def reason(self) -> str:
        return self.code.removeprefix("TOKEN_").lower()


class Suspended(ServiceError):
    """IAM suspended or deleted the user a valid token names."""


class SignInFailed(ServiceError):
    """The identity provider refused a code exchange or a refresh."""


class ProviderUnavailable(ServiceError):
    """The identity provider cannot be reached."""


class ProvisioningFailed(ServiceError):
    """The identity provider's admin API refused or failed a provisioning call."""


class EmailDeliveryFailed(ServiceError):
    """The mail did not leave: no sender, or the provider refused it. The
    message is the cause (the provider's answer, never a credential)."""


class HeadMoved(ServiceError):
    """A conditional source control write (``expected_head``) was refused: the
    branch moved on and nothing was committed. ``head`` is where it is now (None
    when the branch is gone)."""

    @property
    def head(self) -> str | None:
        detail = getattr(self.response, "error_detail", None)
        return detail.head if detail is not None and detail.HasField("head") else None


class Unimplemented(ServiceError, NotImplementedError):
    """The provider's users are managed in the provider (``provisioning: none``)."""


ERRORS = {
    "OBJECT_NOT_FOUND": ObjectNotFound,
    "OBJECT_ALREADY_EXISTS": ObjectAlreadyExists,
    "DOCUMENT_NOT_FOUND": DocumentNotFound,
    "COLLECTION_NOT_FOUND": CollectionNotFound,
    "EMBEDDING_MODEL_LOCKED": EmbeddingModelLocked,
    "VERSION_CONFLICT": VersionConflict,
    "UNIQUE_VIOLATION": UniqueViolation,
    "PARTITION_MISMATCH": PartitionMismatch,
    "CACHE_NOT_FOUND": CacheNotFoundError,
    "CACHE_EXPIRED": CacheExpiredError,
    "KV_NOT_FOUND": KVNotFoundError,
    "SECRET_AUTH_FAILED": SecretAuthenticationError,
    "PERMISSION_DENIED": PermissionDenied,
    "WORK_REFUSED": PermissionDenied,
    "GRANT_NOT_HELD": GrantNotHeld,
    "NOT_FOUND": NotFound,
    "CONFLICT": Conflict,
    "REVISION_CONFLICT": RevisionConflict,
    "SUSPENDED": Suspended,
    "SIGN_IN_FAILED": SignInFailed,
    "UNAVAILABLE": ProviderUnavailable,
    "PROVISIONING_FAILED": ProvisioningFailed,
    "UNIMPLEMENTED": Unimplemented,
    "HEAD_MOVED": HeadMoved,
    "EMAIL_DELIVERY_FAILED": EmailDeliveryFailed,
}


def domain_error(error: RPCError) -> ServiceError:
    """The domain class of ``error``, saying its code once."""
    if error.code.startswith("TOKEN_"):
        return TokenRejected(error.code, error.message, response=error.response)
    return ERRORS.get(error.code, ServiceError)(
        error.code, error.message, response=error.response
    )
