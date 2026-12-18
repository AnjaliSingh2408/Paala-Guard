"""AWS Lambda entry point: API Gateway HTTP API -> FastAPI (via Mangum)."""
from mangum import Mangum

from paalaguard.api import app

handler = Mangum(app, lifespan="off")
