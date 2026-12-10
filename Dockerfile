FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATA_DIR=/data WEB_PORT=8790 TZ=Asia/Kolkata

RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 tcpdump ieee-data tzdata dnsmasq-base \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY run.py .

VOLUME /data
EXPOSE 8790 53/udp 53/tcp 67/udp
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/me' % os.environ.get('WEB_PORT','8790'), timeout=4)" || exit 1
CMD ["python", "run.py"]
