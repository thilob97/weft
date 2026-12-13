FROM python:3.12-alpine
RUN pip install --no-cache-dir requests
COPY app/importer.py /app/importer.py
WORKDIR /app
CMD ["python", "importer.py"]
