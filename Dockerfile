FROM python:3.12-slim

# Install FFmpeg and OpenCV system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY dreamvu_studio.py .
COPY dreamvu_cli.py .

EXPOSE 5000

ENV PYTHONUNBUFFERED=1 \
    FLASK_ENV=production

CMD ["python", "dreamvu_studio.py"]
