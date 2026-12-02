import hashlib

from naas_abi_core.services.work.board.domain import models
from naas_abi_core.services.work.board.domain.models import FileUpload, SecretMasks


def test_an_upload_is_hashed_once(monkeypatch):
    """Up to four 25 MB files are saved in one transaction: hashing each again on every read held the database."""
    calls = []
    real = hashlib.sha256
    monkeypatch.setattr(
        models.hashlib, "sha256", lambda data: calls.append(len(data)) or real(data)
    )
    upload = FileUpload("spec.pdf", "application/pdf", b"%PDF")

    assert upload.sha256 == upload.sha256 == real(b"%PDF").hexdigest()
    assert (upload.size, calls) == (4, [4])


def test_a_secret_s_masks_never_show_in_its_repr():
    secret = SecretMasks("STRIPE_KEY", ("fake-stripe-value",))

    assert "fake-stripe-value" not in repr(secret) and "STRIPE_KEY" in repr(secret)
