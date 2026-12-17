FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY forge ./forge
COPY web ./web

ENV PYTHONUNBUFFERED=1
ENV DAMOS_CLOUD_MODE=1
ENV PORT=7402

EXPOSE 7402

CMD ["python", "-m", "forge.server", "--cloud"]
