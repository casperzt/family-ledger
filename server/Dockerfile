FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -r /app/requirements.txt
COPY app /app/app
COPY scripts /app/scripts
RUN groupadd --gid 10001 ledger && useradd --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin ledger
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--workers","1"]
