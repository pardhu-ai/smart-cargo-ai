# SmartCargo AI Service

FastAPI service with health and model inventory endpoints, local YOLO26n carton inference, Groq Vision image analysis, and a combined cargo analysis workflow. Gemini requests, optimization, authentication, and database operations are not implemented.

## Requirements

- Python 3.12 or later
- Checkpoints in the project-level `models/yolo8n`, `models/yolo11n`, and `models/yolo26n` directories

## Set up

From this directory (`backend/cargo-ai`):

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If `.env` does not already exist, you can start from `.env.example`; preserve any existing `.env` and its API key. Set `GROQ_API_KEY` in `.env` or export it in the shell. `.env.example` documents the variable but contains no key. The service loads `.env` at startup without overriding an already-exported environment variable. Do not commit real API keys.

## Run

From this directory, with the virtual environment activated:

```sh
uvicorn app.main:app --reload
```

The API listens at `http://127.0.0.1:8000` by default. Visit `/health` for service status, `/models` for checkpoint presence, and `/docs` for the interactive API schema.

At startup, the service loads `models/yolo26n/best.pt` once. Both `POST /api/v1/detection/yolo` and `POST /api/v1/detection/yolo/annotated` accept JPEG, PNG, WebP, BMP, or TIFF files as multipart field `file`, up to 10 MiB and 40 megapixels. The JSON endpoint returns carton class names, confidence scores, source-image pixel coordinates, image dimensions, and inference duration. The annotated endpoint returns an in-memory JPEG with carton boxes, class names, and confidence percentages. Both endpoints use the same startup-loaded model. Checkpoint paths are resolved from the project root, not from a machine-specific absolute path.

### Groq Vision analysis

`POST /api/v1/analysis/groq` accepts the same multipart `file` image formats and 10 MiB / 40 megapixel limits as YOLO. It calls Groq's async chat-completions API with `qwen/qwen3.8-27b` and returns a structured visual-analysis JSON response separate from YOLO's detections. The carton count is explicitly marked as an AI estimate and unverified. The prompt asks the model not to invent physical measurements or depth from a single RGB image. The image is encoded in memory and is not saved by the service.

Open `http://127.0.0.1:8000/docs`, expand **POST `/api/v1/analysis/groq`**, choose **Try it out**, upload an image in the `file` field, and select **Execute**. The response contains `provider`, `model`, `carton_count_estimate`, and `observations` (`visible_carton_descriptions`, `shipping_labels`, `handling_symbols`, `packaging_condition`, and `uncertainties`).

### Combined cargo analysis

`POST /api/v1/analysis/combined` accepts one multipart image in the `file` field and validates/decodes it once. It runs the startup-loaded YOLO26n service and the startup-created Groq Vision client concurrently. The response keeps their original service payloads separate under `yolo_detection.result` and `groq_analysis.result`; each section has a `status` and includes a sanitized `error` instead of `result` when that service fails. `workflow_status` is `success`, `partial_success`, or `failed`. YOLO detections remain the primary detection result; Groq's carton count remains an explicitly unverified AI estimate. If one analysis fails, the other result is retained. If both fail, the endpoint returns HTTP 502, or 503 when a service is unavailable.

In Swagger at `http://127.0.0.1:8000/docs`, expand **POST `/api/v1/analysis/combined`**, select **Try it out**, upload a supported image, and execute. The request format and upload limits match the individual YOLO and Groq endpoints.

## Test

From this directory:

```sh
python -m unittest discover -s tests -v
```

The tests use the existing open-container sample image at `frontend/assets/container-open-transparent.png` to exercise real local inference. Groq tests use mocked responses and never call the external API.

Model paths resolve from this package back to the project root, so no machine-specific absolute paths are required.
