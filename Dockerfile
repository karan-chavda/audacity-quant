FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --gid 10001 audacity && useradd --uid 10001 --gid 10001 --no-create-home audacity
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py engine.py intelligence.py ./
COPY static ./static
COPY docker-start.sh /usr/local/bin/audacity-start
RUN chmod 755 /usr/local/bin/audacity-start
ENTRYPOINT ["/usr/local/bin/audacity-start"]
