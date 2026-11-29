FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PORT=7860
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements.txt && python -m pip check
RUN groupadd --gid 1000 aegis && useradd --create-home --uid 1000 --gid 1000 aegis
COPY app ./app
COPY data ./data
COPY scripts ./scripts
COPY models ./models
COPY --chown=1000:1000 evaluation_results ./evaluation_results
USER 1000:1000
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s CMD python -c "import json,os,urllib.request; u='http://127.0.0.1:'+os.environ['PORT']+'/api/health'; assert json.load(urllib.request.urlopen(u,timeout=3))['status']=='ok'"
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\""]

FROM runtime AS test
USER root
COPY requirements-dev.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements-dev.txt && python -m pip check
COPY tests ./tests
USER 1000:1000
RUN python -m pytest -q -p no:cacheprovider tests

FROM runtime AS xgboost
USER root
COPY requirements-xgboost.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps -r requirements-xgboost.txt && python -m pip check
ENV AEGIS_MODEL_BACKEND=xgboost
USER 1000:1000

FROM runtime AS production
