# Build with the repository root as context. No private data or Mac helpers.
FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/nonexistent
COPY aws/campus/inference/requirements.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt && python -m pip check
COPY tools/sol_wire.py aws/campus/inference/smoke.py ./
USER nobody:nogroup
RUN python -B -c "from botocore.auth import SigV4Auth; from botocore.awsrequest import AWSRequest; from botocore.credentials import ContainerProvider" \
    && python -B smoke.py offline
ENTRYPOINT ["python", "-B", "smoke.py"]
CMD ["offline"]
