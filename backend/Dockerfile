FROM python:3.12-slim

# Dépendances système pour l'OCR des PDF scannés (Tesseract + français) et la
# rastérisation PDF (Poppler, requis par pdf2image).
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-fra poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Aucun modèle n'est embarqué : génération ET embeddings sont servis par Ollama,
# qui tourne en natif pour accéder au GPU Metal (Docker Desktop ne l'expose pas
# au conteneur). L'image reste donc légère et sans dépendance à torch.

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
