FROM python:3.10-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
VOLUME ["/data"]
ENV WHISTLEPOST_DB=/data/whistlepost.db
ENTRYPOINT ["whistlepost"]
CMD ["--help"]
