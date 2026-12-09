FROM python:3.12

WORKDIR /app

COPY . .

# Install CA certificates
RUN apt-get update && apt-get install -y ca-certificates && update-ca-certificates

RUN pip install uv

RUN uv sync --no-dev

CMD ["uv", "run", "python", "-m", "naas_abi_core.apps.api.api"]
