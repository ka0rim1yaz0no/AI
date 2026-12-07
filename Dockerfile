FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY public ./public
COPY src ./src
ARG VITE_BROWSER_REPORTS=false
ENV VITE_BROWSER_REPORTS=$VITE_BROWSER_REPORTS
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim tesseract-ocr-ind && rm -rf /var/lib/apt/lists/*
COPY server/requirements-host.txt ./server/requirements-host.txt
RUN pip install --no-cache-dir -r server/requirements-host.txt && useradd --create-home app && mkdir -p /app/data && chown app:app /app/data
COPY --from=frontend /build/dist ./dist
COPY server/*.py ./server/
COPY server/AISSISTLY_Trade_Reference_Sources.json server/AISSISTLY_Training_Sourcebook.json server/AISSISTLY_Product_Categories.json server/AISSISTLY_Analyst_Model.json ./server/
USER app
ENV AISSISTLY_DB=/app/data/AISSISTLY.sqlite3 AISSISTLY_PUBLIC=1 PORT=8765
EXPOSE 8765
CMD ["sh","-c","exec gunicorn --chdir server --workers 1 --threads 8 --timeout 180 --bind 0.0.0.0:${PORT} app:application"]
