FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fonts-noto-core postgresql-client \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY run.py .
COPY lumina/ ./lumina/
COPY scripts/ ./scripts/
COPY supabase/ ./supabase/
COPY assets/ ./assets/
ENV LUMINA_DATA=/data
RUN mkdir -p /data && groupadd --system lumina && useradd --system --gid lumina --home-dir /data lumina && chown -R lumina:lumina /app /data
USER lumina
EXPOSE 8787
# Always set a secret token when exposing the server:  docker run -e LUMINA_TOKEN=long-random-text ...
CMD ["python", "run.py", "serve", "--host", "0.0.0.0", "--no-browser"]
