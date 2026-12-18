# Lambda container image for the Paala Guard agent.
# Build from the REPO ROOT (the image needs shared/):
#   docker buildx build --platform linux/arm64 --provenance=false -f agent/Dockerfile -t paalaguard-agent .
FROM public.ecr.aws/lambda/python:3.12

COPY agent/requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt --target ${LAMBDA_TASK_ROOT}

COPY agent/paalaguard ${LAMBDA_TASK_ROOT}/paalaguard
COPY agent/lambda_handler.py ${LAMBDA_TASK_ROOT}/
COPY shared ${LAMBDA_TASK_ROOT}/shared

ENV STRINGS_PATH=${LAMBDA_TASK_ROOT}/shared/strings_hi.json

CMD ["lambda_handler.handler"]
