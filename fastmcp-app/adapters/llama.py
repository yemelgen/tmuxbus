"""A managed, offline llama.cpp process serving only local Qwen embeddings."""

import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from config import EmbeddingSettings
from contracts import JsonObject
from exceptions import BusError
from models.embeddings import (
    CHUNK_OVERLAP,
    CHUNK_TOKENS,
    DIMENSIONS,
    QUERY_INSTRUCTION,
    fingerprint,
    normalized,
)
from models.memory import EmbeddedChunk


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
        after = os.fstat(handle.fileno())
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise BusError("Embedding model/runtime changed while hashing; retry after replacing it")
    return digest.hexdigest()


class LocalQwen:
    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def __init__(self, settings: EmbeddingSettings, stop: threading.Event) -> None:
        self.process: subprocess.Popen[bytes] | None = None
        self._request_timeout = 1
        self.port = 0
        model = settings.model
        executable = shutil.which(settings.executable)
        if not model.is_file():
            raise BusError("Configured local GGUF model file is missing")
        if executable is None:
            raise BusError("llama-server is missing; install llama.cpp or set TMUXBUS_LLAMA_SERVER")
        model_stat = model.stat()
        self.metadata: JsonObject = {
            "model": "Qwen3-Embedding-0.6B",
            "model_sha256": _file_digest(model),
            "runtime_sha256": _file_digest(Path(executable)),
            "tokenizer": "included-in-gguf",
            "dimensions": DIMENSIONS,
            "normalization": "l2",
            "metric": "cosine",
            "pooling": "last",
            "chunk_tokens": CHUNK_TOKENS,
            "overlap": CHUNK_OVERLAP,
            "query_instruction": QUERY_INSTRUCTION,
            "document_template": "title-labels-content-v1",
            "adapter_version": 1,
        }
        self.fingerprint = fingerprint(self.metadata)
        if stop.is_set():
            raise BusError("Embedding startup cancelled")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port = listener.getsockname()[1]
        # Native runtime options inherited from a parent must not enable downloads,
        # proxies, MCP tools, alternate model files, or public listeners.
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            in {
                "PATH",
                "HOME",
                "TMPDIR",
                "LANG",
                "LC_ALL",
                "SYSTEMROOT",
                "DYLD_LIBRARY_PATH",
                "LD_LIBRARY_PATH",
            }
        }
        env.update(HF_HUB_OFFLINE="1", LLAMA_ARG_OFFLINE="1")
        command = [
            executable,
            "--model",
            str(model),
            "--embedding",
            "--pooling",
            "last",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--ctx-size",
            "1024",
            "--batch-size",
            "1024",
            "--ubatch-size",
            "1024",
            "--parallel",
            "1",
            "--threads",
            "2",
            "--offline",
            "--no-webui",
            "--no-warmup",
        ]
        self.process = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 90
            while not stop.is_set() and time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise BusError("Local llama-server exited during model startup")
                try:
                    self._request("/health", None)
                except BusError:
                    stop.wait(0.2)
                else:
                    current = model.stat()
                    if (current.st_size, current.st_mtime_ns, current.st_ino) != (
                        model_stat.st_size,
                        model_stat.st_mtime_ns,
                        model_stat.st_ino,
                    ):
                        raise BusError("Embedding model changed during runtime startup")
                    self._request_timeout = 30
                    return
            raise BusError("Local embedding runtime startup timed out or was cancelled")
        except BaseException:
            self.close()
            raise

    def _request(self, path: str, body: JsonObject | None) -> JsonObject:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=getattr(self, "_request_timeout", 30)
        )
        try:
            connection.request(
                "POST" if body is not None else "GET",
                path,
                body=json.dumps(body).encode() if body is not None else None,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = response.read(2 * 1024 * 1024 + 1)
            if response.status == 503 and path == "/health":
                raise ConnectionError("Local model is still loading")
            if response.status != 200 or len(payload) > 2 * 1024 * 1024:
                raise BusError("Local embedding runtime returned an error or oversize response")
            result = json.loads(payload)
            if not isinstance(result, dict):
                raise BusError("Local embedding runtime returned malformed JSON")
            return result
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise BusError("Local embedding runtime request failed") from error
        finally:
            connection.close()

    def _tokens(self, text: str) -> list[int]:
        tokens = self._request(
            "/tokenize", {"content": text, "add_special": False, "parse_special": False}
        ).get("tokens")
        if (
            not isinstance(tokens, list)
            or len(tokens) > 65536
            or any(type(token) is not int or token < 0 for token in tokens)
        ):
            raise BusError("Local tokenizer returned malformed tokens")
        return tokens

    def _embed(self, tokens: list[int]) -> list[float]:
        result = self._request("/v1/embeddings", {"input": tokens, "encoding_format": "float"})
        try:
            return normalized(result["data"][0]["embedding"])
        except (KeyError, IndexError, TypeError) as error:
            raise BusError("Local runtime returned malformed embeddings") from error

    def query(self, query: str) -> list[float]:
        tokens = self._tokens(f"Instruct: {QUERY_INSTRUCTION}\nQuery: {query}")
        if len(tokens) > CHUNK_TOKENS:
            raise BusError("Semantic query exceeds 512 tokens; shorten it for semantic search")
        return self._embed(tokens)

    def chunks(self, content: str) -> Iterator[EmbeddedChunk]:
        tokens = self._tokens(content)
        if not tokens:
            raise BusError("Local tokenizer returned no document tokens")
        for start in range(0, len(tokens), CHUNK_TOKENS - CHUNK_OVERLAP):
            chunk = tokens[start : start + CHUNK_TOKENS]
            excerpt = self._request("/detokenize", {"tokens": chunk}).get("content")
            if not isinstance(excerpt, str):
                raise BusError("Local tokenizer returned a malformed excerpt")
            yield EmbeddedChunk(excerpt[:500], self._embed(chunk))
            if start + CHUNK_TOKENS >= len(tokens):
                break

    def close(self) -> None:
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
