FROM python:3.12-slim AS common
WORKDIR /srv/airfare
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --no-create-home airfare
COPY requirements.txt requirements-test.txt ./

FROM common AS application
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY db db
COPY scripts scripts
USER airfare
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM common AS tools
ENV PYTEST_ADDOPTS="-o cache_dir=/tmp/airfare-pytest-cache"
RUN pip install --no-cache-dir -r requirements-test.txt
COPY app app
COPY db db
COPY scripts scripts
COPY tests tests
COPY examples examples
USER airfare
