# Project Marsa platform image: one image, three roles (HD-13, HD-14).
#   api        uvicorn marsa.main:app          (MARSA_ROLE=api)
#   appserver  uvicorn marsa.main:app          (MARSA_ROLE=appserver)
#   worker     python -m marsa.worker
#   migrations python -m marsa.migrate         (once per release)
FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml ./
COPY marsa ./marsa
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.12-slim
RUN useradd --system --uid 10001 --home /nonexistent marsa
COPY --from=build /install /usr/local
USER 10001
ENV PYTHONUNBUFFERED=1 MARSA_ROLE=api
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" || exit 1
CMD ["uvicorn", "marsa.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]
