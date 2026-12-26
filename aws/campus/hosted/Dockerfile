# Build the test overlay on the exact previously verified integration image.
ARG PARENT
FROM ${PARENT}
ENV PYTHONPATH="/app/aws/campus/integration:${PYTHONPATH}"
COPY aws/ingestion/supabase-ca.pem aws/ingestion/supabase-ca.pem
COPY aws/campus/hosted/bridge.py aws/campus/hosted/bridge.py
COPY aws/campus/integration/rehearse.py aws/campus/integration/rehearse.py
COPY aws/campus/artflow/check.py aws/campus/artflow/check.py
RUN test -r aws/ingestion/supabase-ca.pem && PYTHONPATH=/app/aws/campus/hosted:$PYTHONPATH python -B -c 'import bridge'
