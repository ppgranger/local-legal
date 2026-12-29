FROM python:3.15-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-fra poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 1000 locallegal && useradd --uid 1000 --gid 1000 --create-home locallegal
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
# Le service utilise l’UID de l’hôte. Même avec un umask privé à la copie,
# ses sources et les ressources publiques doivent rester lisibles dans l’image.
COPY --chmod=0644 *.py ./
COPY --chmod=0644 frontend/*.html frontend/*.css frontend/*.svg frontend/*.js ./frontend/
# COPY applique également son mode au répertoire de destination.
RUN chmod 0755 /app/frontend
USER 1000:1000
EXPOSE 8000
# Un seul processus partage les observateurs et les sessions entre les requêtes.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
