"""百炼文本向量接口，供本地笔记检索使用。"""

from dataclasses import dataclass, field

import httpx

from backend.app.domain.notes import EmbeddingUnavailable

MODEL = "text-embedding-v4"
DIMENSIONS = 1024
BATCH_SIZE = 10


@dataclass(frozen=True)
class BailianEmbedder:
    api_key: str = field(repr=False)
    base_url: str
    timeout: float = 8

    @property
    def cache_key(self) -> str:
        return f"{self.base_url}:{MODEL}:{DIMENSIONS}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        try:
            with httpx.Client(base_url=self.base_url, timeout=self.timeout, follow_redirects=False,
                              headers={"Authorization": f"Bearer {self.api_key}"}) as client:
                for start in range(0, len(texts), BATCH_SIZE):
                    batch = texts[start:start + BATCH_SIZE]
                    response = client.post("embeddings", json={
                        "model": MODEL, "input": batch, "dimensions": DIMENSIONS, "encoding_format": "float",
                    })
                    response.raise_for_status()
                    rows = sorted(response.json()["data"], key=lambda row: row["index"])
                    if [row["index"] for row in rows] != list(range(len(batch))):
                        raise EmbeddingUnavailable("百炼向量响应条数有误。")
                    for row in rows:
                        vector = row["embedding"]
                        if not isinstance(vector, list) or len(vector) != DIMENSIONS:
                            raise EmbeddingUnavailable("百炼向量响应维度有误。")
                        vectors.append(vector)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise EmbeddingUnavailable("百炼向量暂不可用。") from exc
        return vectors
