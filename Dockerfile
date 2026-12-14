FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY market_data.py ingest.py api.py ./
COPY data/ data/
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
