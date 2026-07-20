# Dockerfile for Render: installs zbar shared library required by pyzbar/qreader
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
WORKDIR /app

# Install system dependencies (zbar shared library and build tools)
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libzbar0 libzbar-dev build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt ./
RUN pip install --upgrade pip
RUN pip install -r requirements.txt

# Copy application code
COPY . .

EXPOSE 8000

# Start the app with gunicorn
CMD ["gunicorn", "app:application", "--bind", "0.0.0.0:8000"]
