# ---- UI build ------------------------------------------------------------
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Runtime ---------------------------------------------------------------
FROM python:3.12-slim
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY data/sample/ data/sample/
COPY --from=ui /ui/dist frontend/dist

# /data is the persistent volume (floor capture DB + planner settings)
ENV HOME=/data
RUN mkdir -p /data

EXPOSE 8000
CMD ["uvicorn", "takt.api.app:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
