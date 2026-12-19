# Build context: the repository root (see docker-compose.yml).
FROM python:3.11-slim
ENV PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MODEL_DIR=/models HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app
COPY solution/requirements.txt solution/requirements.txt
RUN pip install --no-cache-dir -r solution/requirements.txt
# The search model (about 235 MB) is stored in the image, so nothing is downloaded at run time.
# A copy already in .models/ is reused. If the download fails, the build continues and the bot searches by words only.
COPY solution/rag/embed.py .models* /models/
RUN cd /models && for i in 1 2 3; do python -c "import embed; print('search model ready:', len(embed.embed(['bonjour'])[0]))" && ok=1 && break; sleep 5; done; \
    [ -n "$ok" ] || echo "WARNING: search model not downloaded, word search only"; chmod -R a+rX /models
# The reranker (about 560 MB) puts the best passages first. RERANKER=none skips it, for a slow connection.
ARG RERANKER=
RUN [ "$RERANKER" = none ] || for i in 1 2 3; do python -c "from fastembed.rerank.cross_encoder import TextCrossEncoder as T; T('${RERANKER:-BAAI/bge-reranker-v2-m3-int8}', cache_dir='/models'); print('reranker ready')" && ok=1 && break; sleep 5; done; \
    [ -n "$ok" ] || echo "WARNING: no reranker, the first ranking is kept"; chmod -R a+rX /models
ENV HF_HUB_OFFLINE=1
COPY scripts/load_postgres.py scripts/load_postgres.py
COPY data data
COPY eval/eval_config.json eval/eval_config.json
COPY solution solution
RUN useradd --no-create-home bot
USER bot
WORKDIR /app/solution
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
