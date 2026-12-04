"""YOLO26n inference service."""

from pathlib import Path
from threading import Lock
from time import perf_counter

import cv2
import numpy as np
from ultralytics import YOLO

MODEL_NAME = "yolo26n"


class YoloDetectionService:
    """Own a single loaded YOLO26n model and serialize inference calls."""

    def __init__(self, checkpoint: Path) -> None:
        if not checkpoint.is_file():
            raise FileNotFoundError(f"YOLO26n checkpoint not found: {checkpoint}")
        self.model = YOLO(str(checkpoint))
        self._inference_lock = Lock()

    def detect(self, image: np.ndarray) -> dict[str, object]:
        """Run inference and return class, confidence, and source-image pixel boxes."""
        image_height, image_width = image.shape[:2]
        results, inference_time_ms = self._predict(image)
        detections = self._extract_detections(results)

        return {
            "model_name": MODEL_NAME,
            "image_width": image_width,
            "image_height": image_height,
            "total_carton_detections": len(detections),
            "detections": detections,
            "inference_time_ms": round(inference_time_ms, 2),
        }

    def detect_annotated(self, image: np.ndarray) -> bytes:
        """Run inference once, annotate a copy, and encode it as an in-memory JPEG."""
        results, _ = self._predict(image)
        annotated = image.copy()
        detections = self._extract_detections(results)

        height, width = annotated.shape[:2]
        line_width = max(2, round(min(height, width) / 400))
        font_scale = max(0.55, min(1.1, min(height, width) / 900))
        font_thickness = max(1, round(font_scale * 2))
        box_color = (0, 220, 255)  # Bright yellow in OpenCV's BGR colour order.
        label_color = (34, 45, 58)  # Dark navy label background.

        for detection in detections:
            bounds = detection["bounding_box"]
            x1 = int(round(bounds["x1"]))
            y1 = int(round(bounds["y1"]))
            x2 = int(round(bounds["x2"]))
            y2 = int(round(bounds["y2"]))
            label = f"{detection['class_name']} {detection['confidence'] * 100:.1f}%"

            cv2.rectangle(annotated, (x1, y1), (x2, y2), box_color, line_width, cv2.LINE_AA)
            (text_width, text_height), baseline = cv2.getTextSize(
                label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, font_thickness
            )
            label_top = max(0, y1 - text_height - baseline - 8)
            label_bottom = min(height - 1, label_top + text_height + baseline + 8)
            label_right = min(width - 1, x1 + text_width + 12)
            cv2.rectangle(annotated, (x1, label_top), (label_right, label_bottom), label_color, -1)
            cv2.putText(
                annotated,
                label,
                (x1 + 6, min(label_bottom - baseline - 3, label_top + text_height + 3)),
                cv2.FONT_HERSHEY_SIMPLEX,
                font_scale,
                (255, 255, 255),
                font_thickness,
                cv2.LINE_AA,
            )

        encoded, jpeg = cv2.imencode(
            ".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 90]
        )
        if not encoded:
            raise RuntimeError("Could not encode the annotated image as JPEG")
        return jpeg.tobytes()

    def _predict(self, image: np.ndarray) -> tuple[list[object], float]:
        started_at = perf_counter()
        with self._inference_lock:
            results = self.model.predict(source=image, verbose=False)
        inference_time_ms = (perf_counter() - started_at) * 1000
        return results, inference_time_ms

    @staticmethod
    def _extract_detections(results: list[object]) -> list[dict[str, object]]:
        detections: list[dict[str, object]] = []
        for result in results:
            names = result.names
            if result.boxes is None:
                continue

            for box in result.boxes:
                class_id = int(box.cls.item())
                if isinstance(names, dict):
                    class_name = str(names[class_id])
                else:
                    class_name = str(names[class_id])

                x1, y1, x2, y2 = (float(value) for value in box.xyxy[0].tolist())
                detections.append(
                    {
                        "class_name": class_name,
                        "confidence": round(float(box.conf.item()), 6),
                        "bounding_box": {
                            "x1": round(x1, 2),
                            "y1": round(y1, 2),
                            "x2": round(x2, 2),
                            "y2": round(y2, 2),
                        },
                    }
                )
        return detections
