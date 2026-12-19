FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=7255
EXPOSE 7255

CMD ["gunicorn", "--bind", "0.0.0.0:7255", "--workers", "1", "--threads", "4", "app:app"]
