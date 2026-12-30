# cricstat-agent — Ask the Analyst as a private service (PHL-48). No login: publish it on 127.0.0.1.
# Build context: cricstat/
#   docker build -f cricstat-agent/docker/Dockerfile -t cricstat-agent:latest .
FROM python:3.12-slim

# The model and its prices are the ones the evals scored (cricstat-evals/RESULTS.md). The env file
# given to the container can change them; a new model needs its prices too.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    CRICSTAT_DB=/cricstat/data/db/cricstat.sqlite \
    CRICSTAT_API_URL=http://cricstat-api:8000 \
    AGENT_DATA=/data \
    AGENT_MONTHLY_CAP_USD=5 \
    AGENT_DAILY_CAP_USD=0.25 \
    AGENT_VISITOR_DAILY=20 \
    LLM_PROVIDER=anthropic \
    LLM_MODEL=claude-haiku-5-5 \
    LLM_OPTIONS='{"output_config": {"effort": "medium"}}' \
    LLM_PRICE_INPUT=0.10 \
    LLM_PRICE_OUTPUT=0.50 \
    LLM_PRICE_CACHE_READ=0.01 \
    LLM_PRICE_CACHE_WRITE=0.125

WORKDIR /app
COPY cricstat-agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY cricstat-tools/cricstat_tools/ cricstat_tools/
COPY cricstat-agent/cricstat_agent/ cricstat_agent/

# chmod: on the NAS, COPY keeps mode 700 bits (see cricstat-api's Dockerfile).
# /data belongs to the operator UID that compose runs as; a new named volume copies that.
RUN chmod -R a+rX /app && \
    mkdir -p /cricstat/data/db /data && chown 1026:100 /data && chmod 700 /data
USER 1026:100

EXPOSE 8000
ENTRYPOINT ["python", "-m", "cricstat_agent.service"]
CMD ["serve"]
