from models.embeddings import DIMENSIONS, fingerprint
from models.memory import EmbeddedChunk


class FakeEmbedder:
    def __init__(self, version: str = "one") -> None:
        self.metadata = {"model": "fake", "version": version, "dimensions": DIMENSIONS}
        self.fingerprint = fingerprint(self.metadata)
        self.alive = True

    @staticmethod
    def _vector(text: str) -> list[float]:
        axis = 2
        if any(word in text.casefold() for word in ("retry", "resend", "idempotent")):
            axis = 0
        elif any(word in text.casefold() for word in ("database", "sqlite")):
            axis = 1
        result = [0.0] * DIMENSIONS
        result[axis] = 1.0
        return result

    def query(self, text: str) -> list[float]:
        return self._vector(text)

    def chunks(self, text: str) -> list[EmbeddedChunk]:
        return [EmbeddedChunk(text[:500], self._vector(text))]

    def close(self) -> None:
        self.alive = False
