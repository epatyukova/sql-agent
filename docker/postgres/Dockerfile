FROM postgres:18

ARG PAGILA_REF=master

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates postgresql-18-pgvector \
    && mkdir -p /opt/pagila \
    && curl -fsSL "https://raw.githubusercontent.com/devrimgunduz/pagila/${PAGILA_REF}/pagila-schema.sql" -o /opt/pagila/pagila-schema.sql \
    && curl -fsSL "https://raw.githubusercontent.com/devrimgunduz/pagila/${PAGILA_REF}/pagila-data.sql" -o /opt/pagila/pagila-data.sql \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*
