# Presence of this file puts the project root on sys.path for pytest.
import pytest


@pytest.fixture(autouse=True)
def _private_desktop(tmp_path, monkeypatch):
    """Tests must never write to the real desktop."""
    monkeypatch.setattr("dcskb.core.storage.desktop_dir", lambda: tmp_path / "desktop")
    monkeypatch.setattr("dcskb.core.storage.documents_dir", lambda: tmp_path / "documents")
    # Nor depend on what happens to be plugged into this PC.
    monkeypatch.setattr("dcskb.core.detect.attached_controllers", lambda: None)
