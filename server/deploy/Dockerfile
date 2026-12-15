# Official multiarch Python image. Match the CPython minor used by the wheel lock.
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /opt/buferturn
COPY server/requirements-deploy.txt /opt/buferturn/requirements-deploy.txt
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-deploy.txt \
    && python -m pip check \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/buferturn
COPY server/*.py /opt/buferturn/server/
USER 10001:10001
CMD ["python", "-m", "server", "serve", "--container", "--db", "/var/lib/buferturn/relay.sqlite"]
