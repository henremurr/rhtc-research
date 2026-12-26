FROM python:3.12-slim-trixie

WORKDIR /app

# Use Debian's signed FFmpeg package and reject older builds while allowing security updates.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-eng poppler-utils libheif-examples util-linux \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' ffmpeg)" ge 7.1.5-0+deb13u1 \
    && ffmpeg -version \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port \"$PORT\""]
