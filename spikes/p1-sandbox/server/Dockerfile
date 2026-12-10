FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY marsa_spike ./marsa_spike
ENV MARSA_DATA=/srv/marsa MARSA_TESTAPPS=/srv/testapps
EXPOSE 8000
CMD ["uvicorn", "marsa_spike.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
