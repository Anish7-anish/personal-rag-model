import os
from langchain_chroma import Chroma
from langchain_huggingface import HuggingFaceEmbeddings
from app.config import CHROMA_DIR

_embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")
_vectorstore: Chroma | None = None


def get_vectorstore() -> Chroma:
    global _vectorstore
    if _vectorstore is None:
        os.makedirs(CHROMA_DIR, exist_ok=True)
        _vectorstore = Chroma(persist_directory=CHROMA_DIR, embedding_function=_embeddings)
    return _vectorstore


def add_chunks(chunks: list, content_hash: str) -> int:
    """Embed chunks and store in ChromaDB. Uses content_hash+index as ID to prevent re-indexing."""
    vs = get_vectorstore()
    ids = [f"{content_hash}_{i}" for i in range(len(chunks))]
    existing = set(vs._collection.get(ids=ids, include=[])["ids"])
    new_pairs = [(chunk, id_) for chunk, id_ in zip(chunks, ids) if id_ not in existing]
    if new_pairs:
        docs, new_ids = zip(*new_pairs)
        vs.add_documents(list(docs), ids=list(new_ids))
    return len(new_pairs)
