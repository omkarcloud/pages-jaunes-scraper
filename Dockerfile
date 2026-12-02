FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

RUN mkdir app
WORKDIR /app
COPY . /app

EXPOSE 8000

# No browser needed: the scraper reads Pages Jaunes over plain HTTP, as Safari 17 (the TLS profile its Cloudflare protection lets in).
CMD ["python", "run.py"]
