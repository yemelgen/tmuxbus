import subprocess
import threading
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from adapters.llama import LocalQwen
from config import EmbeddingSettings
from contracts import JsonObject
from exceptions import BusError


class _Process:
    def __init__(self) -> None:
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout: float) -> int:
        assert self.returncode is not None
        return self.returncode


def test_managed_runtime_is_offline_and_chunks_without_losing_tail_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model, executable = tmp_path / "model.gguf", tmp_path / "llama-server"
    model.write_bytes(b"fake model data")
    executable.write_bytes(b"fake runtime data")
    process = _Process()
    launches = []
    embedded: list[list[int]] = []
    prompts: list[str] = []

    def popen(command: list[str], **options: Any) -> Any:
        launches.append((command, options))
        return process

    def request(runtime: LocalQwen, path: str, body: JsonObject | None) -> JsonObject:
        if path == "/health":
            return {}
        assert body is not None
        if path == "/tokenize":
            assert body["parse_special"] is False
            prompts.append(body["content"])
            return {"tokens": list(range(1050 if body["content"] == "document" else 20))}
        if path == "/detokenize":
            return {"content": "A bounded chunk"}
        assert path == "/v1/embeddings"
        embedded.append(body["input"])
        return {"data": [{"embedding": [1.0] + [0.0] * 1023}]}

    monkeypatch.setenv("LLAMA_ARG_HOST", "0.0.0.0")
    monkeypatch.setenv("HF_TOKEN", "must-not-inherit")
    monkeypatch.setenv("HTTP_PROXY", "https://proxy.example")
    monkeypatch.setattr("adapters.llama.shutil.which", lambda _: str(executable))
    monkeypatch.setattr("adapters.llama.subprocess.Popen", popen)
    monkeypatch.setattr(LocalQwen, "_request", request)
    runtime = LocalQwen(EmbeddingSettings(model), threading.Event())
    try:
        chunks = list(runtime.chunks("document"))
        assert len(chunks) == 3
        assert embedded[0] == list(range(512))
        assert embedded[1] == list(range(448, 960))
        assert embedded[2] == list(range(896, 1050))
        assert len(runtime.query("retry")) == 1024
        assert prompts[-1].startswith("Instruct: ")
        assert prompts[-1].endswith("\nQuery: retry")
        command, options = launches[0]
        assert command[command.index("--host") + 1] == "127.0.0.1"
        assert "--offline" in command and "--no-webui" in command
        assert not {"HF_TOKEN", "LLAMA_ARG_HOST", "HTTP_PROXY"} & options["env"].keys()
        assert options["stdin"] == subprocess.DEVNULL
        assert runtime.metadata["pooling"] == "last"
    finally:
        runtime.close()
    assert not runtime.alive


@pytest.mark.parametrize("status", [302, 307, 500], ids=["redirect", "redirect-preserve", "error"])
def test_runtime_http_never_follows_redirects_or_uses_proxy(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    runtime = LocalQwen.__new__(LocalQwen)
    runtime.port = 12345
    response = Mock(status=status)
    response.read.return_value = b"{}"
    connection = Mock()
    connection.getresponse.return_value = response
    factory = Mock(return_value=connection)
    monkeypatch.setattr("adapters.llama.http.client.HTTPConnection", factory)
    with pytest.raises(BusError):
        runtime._request("/v1/embeddings", {"input": "example"})
    factory.assert_called_once_with("127.0.0.1", 12345, timeout=30)
    assert connection.request.call_count == 1
    connection.close.assert_called_once()
