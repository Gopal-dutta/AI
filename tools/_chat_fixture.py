"""Two synthetic collections; real local Qdrant retrieval, fake embeddings."""
import json
import os
from pathlib import Path
import tempfile


def install():
    import backend.env_loader as env
    env.load_project_env = lambda *a, **k: None
    base = Path(tempfile.mkdtemp(prefix='chat_fixture_'))
    os.environ.update(UPLOAD_DIR=str(base/'uploads'), VECTOR_DB_DIR=str(base/'vectors'),
                      DOC_REPO_DIR=str(base/'repo'), LLM_MODE='cloud', QDRANT_MODE='local',
                      CHAT_EXTERNAL_LOOKUP='false', USE_REPO_PIPELINE='false')
    from qdrant_client import QdrantClient, models
    from backend.vectordb import qdrant_manager as qm
    client = QdrantClient(location=':memory:')
    qm._CLIENT = client
    qm.get_qdrant_client = lambda: client
    for case in ('synthetic_chat_a', 'synthetic_chat_b'):
        folder = base/'uploads'/case
        folder.mkdir(parents=True)
        filename = case+'.txt'
        text = f'Policy schedule for Synthetic Insured Ltd. Policy number {case.upper()}. Sum insured Rs. 1,00,000. Damage to equipment recorded at the premises.'
        (folder/filename).write_text(text, encoding='utf-8')
        (folder/'.ingestion_meta.json').write_text(json.dumps({'files': {filename: {'pages': 1}}, 'profiles': {}}))
        client.create_collection(case, vectors_config=models.VectorParams(size=4, distance=models.Distance.COSINE))
        client.upsert(case, points=[models.PointStruct(id=1, vector=[1., 0., 0., 0.],
                      payload={'text': text, 'file_name': filename, 'page': 1})])
    class Embed:
        def get_text_embedding_batch(self, texts, **kw):
            return [[1., 0., 0., 0.] for _ in texts]
        def get_query_embedding(self, text):
            return [1., 0., 0., 0.]
    from backend.rag import embedding_factory as ef
    ef.get_embedding_model = lambda: Embed()
    from backend.rag import query_engine as qe
    qe.get_embedding_model = ef.get_embedding_model
    qe.get_qdrant_client = lambda: client
    return client
