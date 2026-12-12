# SmartCargo AI Service

FastAPI service with health and model inventory endpoints, local YOLO26n carton inference, Groq Vision image analysis, a combined cargo analysis workflow, temporary inventory verification, and a conservative 3D packing heuristic. Authentication and database persistence are not implemented.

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

#### Local frontend CORS

The FastAPI service permits browser requests from `http://localhost:5500` and `http://127.0.0.1:5500` for local static frontend development. CORS permits `GET`, `POST`, `PUT`, `PATCH`, and `DELETE`, with `Accept`, `Content-Type`, and `Authorization` headers; credentials are disabled and origins are never wildcarded. To use explicit production origins, set `SMARTCARGO_CORS_ORIGINS` to a comma-separated list of allowed origins before starting the service (for example, `https://app.example.com`).

At startup, the service loads `models/yolo26n/best.pt` once. Both `POST /api/v1/detection/yolo` and `POST /api/v1/detection/yolo/annotated` accept JPEG, PNG, WebP, BMP, or TIFF files as multipart field `file`, up to 10 MiB and 40 megapixels. The JSON endpoint returns carton class names, confidence scores, source-image pixel coordinates, image dimensions, and inference duration. The annotated endpoint returns an in-memory JPEG with carton boxes, class names, and confidence percentages. Both endpoints use the same startup-loaded model. Checkpoint paths are resolved from the project root, not from a machine-specific absolute path.

### Groq Vision analysis

`POST /api/v1/analysis/groq` accepts the same multipart `file` image formats and 10 MiB / 40 megapixel limits as YOLO. It calls Groq's async chat-completions API with `qwen/qwen3.8-27b` and returns a structured visual-analysis JSON response separate from YOLO's detections. The carton count is explicitly marked as an AI estimate and unverified. The prompt asks the model not to invent physical measurements or depth from a single RGB image. The image is encoded in memory and is not saved by the service.

Open `http://127.0.0.1:8000/docs`, expand **POST `/api/v1/analysis/groq`**, choose **Try it out**, upload an image in the `file` field, and select **Execute**. The response contains `provider`, `model`, `carton_count_estimate`, and `observations` (`visible_carton_descriptions`, `shipping_labels`, `handling_symbols`, `packaging_condition`, and `uncertainties`).

### Combined cargo analysis

`POST /api/v1/analysis/combined` accepts one multipart image in the `file` field and validates/decodes it once. It runs the startup-loaded YOLO26n service and the startup-created Groq Vision client concurrently. The response keeps their original service payloads separate under `yolo_detection.result` and `groq_analysis.result`; each section has a `status` and includes a sanitized `error` instead of `result` when that service fails. `workflow_status` is `success`, `partial_success`, or `failed`. YOLO detections remain the primary detection result; Groq's carton count remains an explicitly unverified AI estimate. If one analysis fails, the other result is retained. If both fail, the endpoint returns HTTP 502, or 503 when a service is unavailable.

In Swagger at `http://127.0.0.1:8000/docs`, expand **POST `/api/v1/analysis/combined`**, select **Try it out**, upload a supported image, and execute. The request format and upload limits match the individual YOLO and Groq endpoints.

### Cargo inventory and verification

Inventory sessions are temporary and process-local. Create one from the `yolo_detection.result` object returned by a successful `/api/v1/analysis/combined` request (or the flat result from `/api/v1/detection/yolo`). Only YOLO `detections` create inventory records; Groq estimates are not accepted or used. The existing analysis and detection response formats are unchanged.

#### Create a draft inventory

`POST /api/v1/inventory/sessions` accepts JSON containing the YOLO result under `source_detection`:

```json
{
  "source_detection": {
    "model_name": "yolo26n",
    "image_width": 640,
    "image_height": 480,
    "total_carton_detections": 1,
    "detections": [
      {
        "class_name": "Carton",
        "confidence": 0.96,
        "bounding_box": {"x1": 20, "y1": 30, "x2": 150, "y2": 180}
      }
    ],
    "inference_time_ms": 12.4
  }
}
```

The `201` response contains an `inventory_id`, session status `draft`, one server-generated image record, image dimensions, carton count, and carton records. Each YOLO record has a server-generated `carton_id`, `source: "yolo"`, `source_image_id`, `review_status: "pending"`, current class/confidence/bounding box, and `original_detection` holding the original class, confidence, and box. Editing a class or box never changes that original snapshot. Legacy session-level `model_name`, `image_width`, and `image_height` mirror the `primary_image_id` image. Sessions created through the legacy single-image route use `original_filename: "unknown"` because that request has no filename field.

#### Multiple source images

- `POST /api/v1/inventory/sessions/batch` — create one draft session from `{"images":[{"original_filename":"front.jpg","source_detection":{...YOLO result...}}, ...]}`. Each YOLO result is validated independently; only its detections create cartons. The response is the complete `InventorySession`. The first image becomes primary. Limits are 50 images and 500 total cartons per session.
- `POST /api/v1/inventory/sessions/{inventory_id}/images` — add one `{ "original_filename": "side.jpg", "source_detection": {...} }` to a draft session. The service creates a unique image ID and links its YOLO cartons to that image.
- `PATCH /api/v1/inventory/sessions/{inventory_id}/images/{image_id}` — update the display filename only, using `{ "original_filename": "renamed.jpg" }`. Image dimensions, model metadata, and coordinates are immutable.
- `DELETE /api/v1/inventory/sessions/{inventory_id}/images/{image_id}` — remove an image only when it has no cartons. Otherwise returns `409` with associated `carton_ids`. Explicit cascade deletion uses `?delete_cartons=true`; success returns deleted IDs and the updated session. If the primary image is deleted, the first remaining image becomes primary and legacy aliases are updated.
- `POST /api/v1/inventory/sessions/{inventory_id}/images/{image_id}/cartons` — add a manual carton to a specific image using the existing manual carton body (`class_name`, optional `bounding_box`). The box is checked against that image's dimensions. Manual confidence remains null.
- `POST /api/v1/inventory/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/faces/suggest` — multipart field `file`; requires the carton to belong to the path image and the uploaded image dimensions to match that image record. Returns the existing unverified face/reference suggestions plus `image_id`.
- `POST /api/v1/inventory/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/dimensions/measure-face` — multipart fields `file`, `calibration` JSON, `carton_face` JSON, and `user_confirmed=true`. Uses the specified image and adds `image_id` to the existing response. It returns two estimated face dimensions (or insufficient information), leaves the third unresolved, and never saves dimensions.

Every `GET /api/v1/inventory/sessions/{inventory_id}` response includes `images`, derived `image_count`, `primary_image_id`, session `carton_count`, and `source_image_id` on each carton. Per-image `carton_count` is derived from linked cartons. Existing single-image creation and `/sessions/{inventory_id}/cartons` routes remain available; the latter associates new manual cartons with the primary image. The legacy face suggestion and measurement routes also remain available and resolve a multi-image carton's own source image from `source_image_id`; only the new image-scoped routes include `image_id` in their response. All image mutations require a draft session. These routes manage metadata and detections only; uploaded image bytes are not stored by FastAPI, so callers must provide the corresponding original image for face operations.

```json
{
  "inventory_id": "<server-generated UUID>",
  "status": "draft",
  "model_name": "yolo26n",
  "image_width": 640,
  "image_height": 480,
  "carton_count": 1,
  "cartons": [
    {
      "carton_id": "<server-generated UUID>",
      "source": "yolo",
      "class_name": "Carton",
      "confidence": 0.96,
      "bounding_box": {"x1": 20, "y1": 30, "x2": 150, "y2": 180},
      "original_detection": {
        "class_name": "Carton",
        "confidence": 0.96,
        "bounding_box": {"x1": 20, "y1": 30, "x2": 150, "y2": 180}
      },
      "review_status": "pending"
    }
  ]
}
```

#### Manage and verify cartons

- `GET /api/v1/inventory/sessions/{inventory_id}` — read the current inventory.
- `POST /api/v1/inventory/sessions/{inventory_id}/cartons` — add a manual carton. Example body: `{"class_name":"Carton"}` or `{"class_name":"Carton","bounding_box":{"x1":10,"y1":10,"x2":100,"y2":100}}`. Manual records have `source: "manual"`, `confidence: null`, and `original_detection: null`; a box is optional.
- `PATCH /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}` — edit `class_name` and/or `bounding_box`. Confidence, source, IDs, and original detections cannot be edited. An edit returns the carton to `pending` review.
- `DELETE /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}` — remove a carton; returns `204 No Content`.
- `POST /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/verify` — mark a carton `verified`.
- `POST /api/v1/inventory/sessions/{inventory_id}/confirm` — set session status to `confirmed` only when every remaining carton has `review_status: "verified"`, complete length/width/height dimensions, and `dimensions.verification_status: "verified"`. A `409` response contains `detail.message` and `detail.carton_failures`; each failure identifies a `carton_id` and reason codes (`carton_review_pending`, `dimensions_missing`, `dimensions_incomplete`, or `dimension_verification_pending`). Empty inventories remain confirmable under the existing policy.

#### Carton dimensions and calibrated face measurement

- `PUT /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions` — save the complete `length`, `width`, and `height` in centimetres. The optional `axis_provenance` object must contain all three axes, each with `source` (`manual` or `opencv_planar_estimate`) and `is_estimate`; omitting it preserves legacy all-manual behavior. Every PUT resets dimension verification to `pending`.
- `PATCH /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions` — update one or more of `length`, `width`, `height`. A complete dimensions object must already exist. Updated axes become manual; untouched values and provenance remain unchanged; verification resets to `pending`.
- `POST /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions/verify` — mark existing complete dimensions verified. This changes only `verification_status`; it does not remove estimate provenance.
- `POST /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/faces/suggest` — multipart field `file`; returns Groq face/reference-marker suggestions in original-image pixel coordinates with `verified: false` and `user_confirmation_required: true`. It does not calculate or save dimensions.
- `POST /api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions/measure-face` — multipart fields: `file`, `calibration` (JSON string with `reference_width_cm`, `reference_height_cm`, `corners_px`, `coplanar_with_carton_face: true`), `carton_face` (JSON string with four `corners_px`), and `user_confirmed=true`. The response is an estimate for two planar axes or `insufficient_information`; it never saves dimensions, and the third axis remains unresolved. The reference and carton face must genuinely be coplanar, which the image cannot independently prove.

Dimension values must be finite, positive centimetres no greater than 1000. Face suggestion/measurement uploads use the shared JPEG, PNG, WebP, BMP, or TIFF decoder with 10 MiB and 40 megapixel limits. Missing inventory/cartons return `404`; invalid inputs return `400`, `413`, `415`, or `422` as applicable; attempts to change confirmed inventory or verify missing dimensions return `409`.

Confirmed sessions are immutable. The API validates confidence in `[0, 1]`, positive image dimensions up to 40 megapixels, ordered pixel coordinates within the image, matching detection counts, and a maximum of 500 cartons per session. Invalid request models return `422`; missing sessions/cartons return `404`; attempts to modify confirmed sessions or confirm sessions with incomplete review/dimensions return `409`.

Because there is no authentication or persistence yet, the inventory store is in memory, is lost when the service restarts, and is not shared across multiple worker processes. The create request validates the submitted YOLO result but cannot cryptographically prove it came from this service; this phase is intended for the current frontend verification flow, not as an authenticated or durable source of record.

### 3D bin-packing optimization

`POST /api/v1/optimization/inventory/{inventory_id}/pack` accepts a JSON **container specification only**. For example:

```json
{
  "internal_length_cm": 600,
  "internal_width_cm": 240,
  "internal_height_cm": 240,
  "maximum_payload_weight_kg": 28000
}
```

Cartons, their dimensions, and per-axis provenance are read from the server's inventory store. The session must be confirmed, and every carton must have verified review plus complete, verified dimensions. Client-supplied carton fields are rejected. Missing inventories return `404`; draft or unready inventories return `409` with carton-specific reason codes; malformed container specifications return `422`.

The response contains `packing` (placements, unplaced cartons and reasons, volume utilization, optional payload usage, balanced score components, and a safety assessment) and `dimension_provenance` keyed by carton ID. Placements retain the verified dimensions in the original orientation; rotation is not attempted. The deterministic extreme-point heuristic is not globally optimal.

The engine checks geometric bounds and collisions. Elevated placement is allowed only when the relevant support eligibility, load capacity, base support threshold, and carton weights are provided and validated. The current inventory schema does not store trusted carton weights or stacking properties, so the inventory-backed service supplies none: cartons can be placed on the floor, but elevated stacking is conservatively unavailable. Unknown support capacity is never treated as unlimited.

If any placed carton weight is unknown, total payload usage is omitted (`payload_usage: null`) and payload compliance cannot be established. When weights are known, a configured payload limit is checked and usage is reported. `safety_assessment` is `partial_checks_only`; the result is a geometric planning aid, not a physical safety validation or shipping certification. The heuristic score balances carton count and volume utilization equally; it is not a guarantee of the best possible arrangement.

Try the endpoint in Swagger at `http://127.0.0.1:8000/docs` after creating, dimensioning, verifying, and confirming an inventory.

## Test

From this directory:

```sh
python -m unittest discover -s tests -v
```

The tests use the existing open-container sample image at `frontend/assets/container-open-transparent.png` to exercise real local inference. Groq tests use mocked responses and never call the external API.

Model paths resolve from this package back to the project root, so no machine-specific absolute paths are required.
