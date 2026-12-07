FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm tk && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir 'mcp>=1.12,<2' 'ruff>=0.9,<1' pytest jsonschema
RUN mkdir -p /opt/sdk && cd /opt/sdk && npm install --omit=dev @modelcontextprotocol/sdk@1 zod@3 typescript@5 @types/node@18
ENV PATH="/opt/sdk/node_modules/.bin:${PATH}" PYTHONDONTWRITEBYTECODE=1
WORKDIR /job
USER 65534:65534
