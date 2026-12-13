FROM python:3.12-slim

# cairo — для cairosvg (PNG натальных карт), DejaVu — кириллица в шрифтах
RUN apt-get update && apt-get install -y --no-install-recommends \
    libcairo2 libpango-1.0-0 libgdk-pixbuf-2.0-0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
ENV PYTHONPATH=/srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY certs/ /usr/local/share/ca-certificates/
RUN update-ca-certificates && cat /usr/local/share/ca-certificates/*.crt >> $(python -c "import certifi; print(certifi.where())")
COPY . .

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
