# Always build from the allowlisted archive emitted by integrated.py.
FROM python:3.12-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/nonexistent \
    PATH="/usr/lib/postgresql/17/bin:${PATH}" \
    PYTHONPATH=/app/tools:/app/semantic/src:/app/aws/campus/inference:/app/aws/campus/profile:/app/aws/campus/artflow \
    WRITTEN_ORIGIN_FINISHER=portable
WORKDIR /app
RUN mkdir -p /etc/postgresql-common && echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.conf \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-17 \
    && rm -rf /var/lib/apt/lists/* && test -x /usr/lib/postgresql/17/bin/initdb
COPY aws/campus/profile/requirements.txt aws/campus/profile/requirements.txt
COPY aws/campus/inference/requirements.txt aws/campus/inference/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: -r aws/campus/profile/requirements.txt && python -m pip check
COPY . /app/
USER nobody:nogroup
ENTRYPOINT ["python", "-B", "aws/campus/integration/rehearse.py"]
CMD ["offline"]
