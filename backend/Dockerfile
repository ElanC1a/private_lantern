FROM python:3.14-slim

WORKDIR /app
COPY requirements.txt .
COPY reconstruction/requirements.txt reconstruction/
COPY changes/requirements.txt changes/
RUN pip install --no-cache-dir -r requirements.txt -r reconstruction/requirements.txt -r changes/requirements.txt
COPY . .

ENV SCANS_DIR=/data/scans COMPARISONS_DIR=/data/comparisons MODELS_DIR=/data/models
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
