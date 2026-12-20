# YouHub — single-container build (Flask + yt-dlp + ffmpeg + static frontend)

FROM python:3.10-slim
WORKDIR /app

# ffmpeg/ffprobe are required for merging and audio conversion
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# Copy the backend (which also contains the static frontend)
COPY server ./server

# Install Python dependencies
RUN pip install --no-cache-dir flask yt-dlp

EXPOSE 5174
ENV PORT=5174

WORKDIR /app/server
CMD ["python", "app.py"]
