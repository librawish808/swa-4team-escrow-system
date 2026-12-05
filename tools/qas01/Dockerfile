FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
WORKDIR /srv
RUN pip install --no-cache-dir fastapi==0.165.0 uvicorn==0.54.0 pydantic==2.14.4 email-validator==2.4.0 'psycopg[binary]==3.3.9' python-dotenv==1.2.4
ENV ESCROW_DB_PATH=/data/qas01.sqlite3 CUSTOMER_DB_PATH=/data/customer.sqlite3 QAS_OBSERVATIONS=/data/holds.jsonl PYTHONPATH=/srv
CMD ["uvicorn", "tools.observe:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--backlog", "2048", "--no-access-log"]
