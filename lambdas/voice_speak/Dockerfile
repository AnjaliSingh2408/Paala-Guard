# Lambda container image for POST /voice/speak (Polly -> ffmpeg -> OGG/Opus).
# Built by `sam build` (see infra/template.yaml). The arm64/amd64 variant is picked automatically.
FROM mwader/static-ffmpeg:8.1 AS ffmpeg

FROM public.ecr.aws/lambda/python:3.12
COPY --from=ffmpeg /ffmpeg /opt/bin/ffmpeg
ENV FFMPEG_PATH=/opt/bin/ffmpeg

COPY handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.handler"]
