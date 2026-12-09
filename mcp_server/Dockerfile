FROM python:3.12-slim

WORKDIR /srv

RUN groupadd -r mcp && useradd --no-log-init -r -g mcp mcp

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .

USER mcp
ENV PYTHONUNBUFFERED=1 PORT=8000
EXPOSE 8000

CMD ["python", "server.py"]
