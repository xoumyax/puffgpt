import stat
from pathlib import Path

import pytest

from puffgpt.config import load_models, load_settings, scrub

MODELS = Path(__file__).parents[1] / "models.toml"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "tamu.env").write_text(
        "# comment\n"
        'export TAMUS_API_KEY1="sk-aaa"\n'
        "TAMUS_API_KEY4='sk-ddd'\n"
        "export TAMUS_API_KEY10=sk-jjj\n"
        'export TAMUS_API_BASE_URL="https://gateway.example/"\n'
    )
    return tmp_path


def test_keys_load_highest_first_with_gaps(repo):
    settings = load_settings(repo)
    assert [k.number for k in settings.keys] == [10, 4, 1]
    assert [k.secret for k in settings.keys] == ["sk-jjj", "sk-ddd", "sk-aaa"]


def test_skip_keys(repo):
    (repo / ".env").write_text("PUFFGPT_SKIP_KEYS=1,4\n")
    assert [k.number for k in load_settings(repo).keys] == [10]


def test_same_secret_twice_counts_once(repo):
    with (repo / "tamu.env").open("a") as f:
        f.write('export TAMUS_API_KEY11="sk-jjj"\n')
    assert [k.number for k in load_settings(repo).keys] == [11, 4, 1]


def test_secret_never_in_repr(repo):
    (repo / ".env").write_text("LANGSEARCH_API_KEY=ls-hidden\nSESSION_SECRET=sess-hidden\n")
    text = repr(load_settings(repo))
    assert "sk-" not in text and "hidden" not in text


def test_base_url_and_defaults(repo):
    settings = load_settings(repo)
    assert settings.base_url == "https://gateway.example"
    assert settings.data == Path("/Volumes/Vault/puffgpt")
    assert settings.mount == Path("/Volumes/Vault")
    assert settings.port == 8321
    assert settings.accounts == repo / "accounts.json"
    assert settings.langsearch_key is None and settings.ngrok_domain is None


def test_session_secret_is_made_once_and_kept_private(repo):
    (repo / ".env").write_text("NGROK_DOMAIN=name.ngrok.app")  # no newline at the end
    first = load_settings(repo)
    again = load_settings(repo)
    assert len(first.session_secret) >= 43
    assert first.session_secret == again.session_secret
    assert again.ngrok_domain == "name.ngrok.app"
    assert stat.S_IMODE((repo / ".env").stat().st_mode) == 0o600


def test_scrub():
    assert scrub("bad sk-0a1b2c3d4e5f60718293 end") == "bad [key] end"
    assert scrub("Authorization: Bearer abc.def-123 end") == "Authorization: Bearer [key] end"


def test_models():
    models = load_models(MODELS)
    assert list(models) == [
        "opus-5.5", "sonnet-5.5", "gpt-6.2-sol", "gpt-6.3-astra", "gemini-4-neon",
        "gemini-4-carbon", "gemini-4-argon", "gemini-4-hydrogen", "mistral-medium-3.5",
    ]
    opus, mistral = models["opus-5.5"], models["mistral-medium-3.5"]
    assert (opus.gateway_id, opus.name, opus.maker) == ("claude-opus-5-5", "Claude Opus 5.5", "Claude")
    assert opus.efforts == {"low": "low", "medium": "medium", "high": "high"}
    assert opus.max_tokens == {"low": 16000, "medium": 16000, "high": 32000}
    assert mistral.gateway_id == "mistralai/Mistral-Medium-3.5-128B"
    assert mistral.efforts == {"low": "none", "high": "high"}
    assert mistral.max_tokens == {"low": 12000, "high": 12000}
    assert models["sonnet-5.5"].effort_note is None
    assert {m.slug for m in models.values() if m.effort_note == "This model may ignore effort"} == {
        "opus-5.5", "gpt-6.2-sol", "gemini-4-neon", "gemini-4-hydrogen"}  # measured, see spec section 2


@pytest.mark.parametrize("name", ["tamu.env", ".env", ".env.new", "accounts.json", "accounts.json.lock", "accounts.json.new", "running.json"])
def test_secret_files_are_ignored_by_git(name):
    import subprocess

    root = Path(__file__).parents[2]
    done = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", name])
    assert done.returncode == 0, f"{name} is not ignored by git"
