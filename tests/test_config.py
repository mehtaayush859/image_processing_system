"""Configuration comes from the environment and refuses unsafe combinations."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from sightguard.auth import KeyStore, Scope, generate_key
from sightguard.config import WORKER_MEMORY_BYTES, Settings, WorkerSettings
from sightguard.netutil import is_loopback

PEPPER = "e" * 40


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("SIGHTGUARD_API_KEY_PEPPER", PEPPER)
    return monkeypatch


def test_loads_keys_and_nested_limits_from_env(env: pytest.MonkeyPatch) -> None:
    key, record = generate_key(PEPPER, {Scope.TRANSFORM})
    env.setenv("SIGHTGUARD_API_KEYS", f"[{record.model_dump_json()}]")
    env.setenv("SIGHTGUARD_LIMITS__MAX_OPS", "3")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.limits.max_ops == 3
    store = KeyStore.from_records(PEPPER, settings.api_keys)
    assert store.authenticate(f"Bearer {key}").key_id == record.id


def test_pepper_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SIGHTGUARD_API_KEY_PEPPER", raising=False)
    with pytest.raises(ValueError, match="api_key_pepper"):
        Settings()  # type: ignore[call-arg]


def test_pepper_is_not_printed(env: pytest.MonkeyPatch) -> None:
    settings = Settings()  # type: ignore[call-arg]
    assert PEPPER not in repr(settings)
    assert PEPPER not in str(settings.model_dump())


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("myhost", False),
    ],
)
def test_is_loopback(host: str, expected: bool) -> None:
    assert is_loopback(host) is expected


def test_public_rest_bind_needs_tls(env: pytest.MonkeyPatch) -> None:
    env.setenv("SIGHTGUARD_REST_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="TLS"):
        Settings()  # type: ignore[call-arg]
    env.setenv("SIGHTGUARD_ALLOW_INSECURE_BIND", "true")
    assert Settings().allow_insecure_bind  # type: ignore[call-arg]


def test_trusted_proxies_load_from_env(env: pytest.MonkeyPatch) -> None:
    env.setenv("SIGHTGUARD_TRUSTED_PROXIES", '["172.18.0.0/16", "10.0.0.2", "fd00::/8"]')
    assert Settings().trusted_proxies == ["172.18.0.0/16", "10.0.0.2", "fd00::/8"]  # type: ignore[call-arg]
    env.delenv("SIGHTGUARD_TRUSTED_PROXIES")
    assert Settings().trusted_proxies == []  # type: ignore[call-arg]  # default: TCP peer only


@pytest.mark.parametrize(
    ("entry", "error"),
    [
        ("proxy.internal", "not an IP or CIDR"),
        ("10.0.0.0/33", "not an IP or CIDR"),
        ("0.0.0.0/0", "every address"),
        ("::/0", "every address"),
        ("*", "not an IP or CIDR"),
    ],
)
def test_trusted_proxies_refuse_names_and_catch_alls(
    env: pytest.MonkeyPatch, entry: str, error: str
) -> None:
    env.setenv("SIGHTGUARD_TRUSTED_PROXIES", f'["{entry}"]')
    with pytest.raises(ValueError, match=error):
        Settings()  # type: ignore[call-arg]


def test_tls_files_come_in_pairs(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cert = tmp_path / "cert.pem"
    cert.write_text("x")
    env.setenv("SIGHTGUARD_TLS_CERT_FILE", str(cert))
    with pytest.raises(ValueError, match="both"):
        Settings()  # type: ignore[call-arg]


def test_storage_mode_needs_url_and_blob_dir(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://app@127.0.0.1/sightguard")
    with pytest.raises(ValueError, match="blob_dir"):
        Settings()  # type: ignore[call-arg]
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    settings = Settings()  # type: ignore[call-arg]
    assert settings.database_url is not None
    assert "app@" not in repr(settings)  # the URL can hold a password: kept secret


def test_env_keys_refused_in_storage_mode(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _, record = generate_key(PEPPER, {Scope.TRANSFORM})
    env.setenv("SIGHTGUARD_API_KEYS", f"[{record.model_dump_json()}]")
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://app@127.0.0.1/sightguard")
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="api_keys must be empty"):
        Settings()  # type: ignore[call-arg]


@pytest.mark.parametrize("scope", [Scope.ASSETS_READ, Scope.ASSETS_WRITE])
def test_env_keys_cannot_hold_asset_scopes(env: pytest.MonkeyPatch, scope: Scope) -> None:
    _, record = generate_key(PEPPER, {Scope.TRANSFORM, scope})
    env.setenv("SIGHTGUARD_API_KEYS", f"[{record.model_dump_json()}]")
    with pytest.raises(ValueError, match="transform"):
        Settings()  # type: ignore[call-arg]


def test_rate_limits_from_env(env: pytest.MonkeyPatch) -> None:
    env.setenv("SIGHTGUARD_RATE_LIMITS__KEY_BURST", "5")
    assert Settings().rate_limits.key_burst == 5  # type: ignore[call-arg]
    env.setenv("SIGHTGUARD_RATE_LIMITS__IP_PER_MINUTE", "0")
    with pytest.raises(ValueError, match="greater than 0"):
        Settings()  # type: ignore[call-arg]


def test_worker_keeps_its_memory_default_when_other_limits_are_set(
    env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://x")
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    env.setenv("SIGHTGUARD_LIMITS__WALL_SECONDS", "25")
    env.setenv("SIGHTGUARD_SCAN__VIEW_SIZES", "[224]")
    settings = WorkerSettings()  # type: ignore[call-arg]
    assert (settings.limits.wall_seconds, settings.limits.memory_bytes) == (25, WORKER_MEMORY_BYTES)
    assert settings.scan.view_sizes == (224,)


def test_worker_cpu_budget_covers_every_thread_for_the_whole_wall_budget(
    env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # CPU time adds up across ONNX Runtime threads: a smaller budget kills ordinary scans on slow
    # cores before the wall clock does (F5: ~20-26 CPU-s per image on a 4-core CI runner).
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://x")
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    worker = WorkerSettings()  # type: ignore[call-arg]
    threads = max(worker.scan.ocr_threads, worker.search.threads)
    assert worker.limits.cpu_seconds >= worker.limits.wall_seconds * threads
    assert Settings().limits.cpu_seconds == 20  # type: ignore[call-arg]  # the API's single-threaded transforms keep theirs


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SIGHTGUARD_LIMITS__CPU_SECONDS", "20"),
        ("SIGHTGUARD_LIMITS__WALL_SECONDS", "45"),
        ("SIGHTGUARD_SCAN__OCR_THREADS", "4"),
        ("SIGHTGUARD_SEARCH__THREADS", "4"),
    ],
)
def test_worker_refuses_a_cpu_budget_below_wall_times_threads(
    env: pytest.MonkeyPatch, tmp_path: Path, name: str, value: str
) -> None:
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://x")
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    env.setenv(name, value)
    with pytest.raises(ValidationError, match="cpu_seconds"):
        WorkerSettings()  # type: ignore[call-arg]


def test_worker_refuses_a_classifier_without_its_model_dir(
    env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env.setenv("SIGHTGUARD_DATABASE_URL", "postgresql://x")
    env.setenv("SIGHTGUARD_BLOB_DIR", str(tmp_path))
    env.setenv("SIGHTGUARD_SCAN__CLASSIFIER", "deberta")
    with pytest.raises(ValidationError, match="model_dir"):
        WorkerSettings()  # type: ignore[call-arg]


def test_llm_and_rag_from_env(env: pytest.MonkeyPatch) -> None:
    env.setenv("SIGHTGUARD_LLM__PROVIDER", "ollama")
    env.setenv("SIGHTGUARD_LLM__MODEL", "qwen3:1.7b")
    env.setenv("SIGHTGUARD_RAG__TOP_K", "3")
    settings = Settings()  # type: ignore[call-arg]
    assert (settings.llm.provider, settings.llm.model) == ("ollama", "qwen3:1.7b")
    assert settings.rag.top_k == 3


def test_llm_is_off_by_default(env: pytest.MonkeyPatch) -> None:
    assert Settings().llm.provider == "none"  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SIGHTGUARD_LLM__BASE_URL", "http://10.1.2.3:11434"),  # plaintext prompts off-host
        ("SIGHTGUARD_LLM__PROVIDER", "groq"),  # not implemented: refused, not ignored
        ("SIGHTGUARD_RAG__MAX_CONTEXT_CHARS", "500"),  # smaller than one source (1500)
        ("SIGHTGUARD_RAG__TOP_K", "0"),
    ],
)
def test_bad_llm_and_rag_settings_are_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]
