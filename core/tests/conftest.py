import pytest


@pytest.fixture(autouse=True)
def no_real_codex(tmp_path_factory, monkeypatch):
    """Tests never see this computer's own Codex sign-in (~/.codex): an empty CODEX_HOME unless a test sets one."""
    monkeypatch.setenv("CODEX_HOME", str(tmp_path_factory.mktemp("codex-home")))
