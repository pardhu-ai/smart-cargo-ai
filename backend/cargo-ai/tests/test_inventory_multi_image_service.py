"""Schema and service tests for multi-image inventory foundations."""

import unittest
from uuid import uuid4

from pydantic import ValidationError

from inventory.schemas import (
    AddCartonRequest,
    CreateInventoryRequest,
    CreateMultiImageInventoryRequest,
    InventoryImageInput,
    InventoryImageRecord,
    InventorySession,
    SourceDetectionResult,
)
from inventory.service import InventoryImageNotFound, InventoryService


def detection_result(width: int, height: int, boxes: list[dict[str, float]], model="yolo26n"):
    return SourceDetectionResult.model_validate({
        "model_name": model,
        "image_width": width,
        "image_height": height,
        "total_carton_detections": len(boxes),
        "detections": [
            {"class_name": "Carton", "confidence": 0.9, "bounding_box": box}
            for box in boxes
        ],
        "inference_time_ms": 10.0,
    })


def image_input(filename, width, height, boxes):
    return InventoryImageInput(
        original_filename=filename,
        source_detection=detection_result(width, height, boxes),
    )


class MultiImageInventoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = InventoryService()

    def test_legacy_single_image_creation_creates_one_image_and_links_yolo_cartons(self):
        result = detection_result(640, 480, [
            {"x1": 10, "y1": 10, "x2": 100, "y2": 100},
            {"x1": 120, "y1": 20, "x2": 200, "y2": 150},
        ])
        session = self.service.create(CreateInventoryRequest(source_detection=result))

        self.assertEqual(session.image_count, 1)
        self.assertEqual(session.primary_image_id, session.images[0].image_id)
        self.assertEqual(session.model_name, session.images[0].model_name)
        self.assertEqual((session.image_width, session.image_height), (640, 480))
        self.assertEqual(session.images[0].original_filename, "unknown")
        self.assertEqual(session.images[0].carton_count, 2)
        self.assertEqual(session.carton_count, 2)
        self.assertTrue(all(c.source_image_id == session.images[0].image_id for c in session.cartons))

    def test_multi_image_creation_generates_unique_images_and_associates_detections(self):
        request = CreateMultiImageInventoryRequest(images=[
            image_input("front.jpg", 640, 480, [{"x1": 10, "y1": 10, "x2": 100, "y2": 100}]),
            image_input("side.jpg", 800, 600, [
                {"x1": 20, "y1": 30, "x2": 120, "y2": 130},
                {"x1": 200, "y1": 200, "x2": 300, "y2": 350},
            ]),
        ])

        session = self.service.create_multi(request)

        self.assertEqual(session.image_count, 2)
        self.assertEqual(session.carton_count, 3)
        self.assertEqual([image.carton_count for image in session.images], [1, 2])
        self.assertEqual((session.image_width, session.image_height), (640, 480))
        self.assertEqual(session.primary_image_id, session.images[0].image_id)
        self.assertEqual(
            [carton.source_image_id for carton in session.cartons],
            [session.images[0].image_id, session.images[1].image_id, session.images[1].image_id],
        )

    def test_manual_carton_uses_selected_image_and_null_yolo_confidence(self):
        session = self.service.create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("one.jpg", 640, 480, []),
            image_input("two.jpg", 900, 700, []),
        ]))

        updated = self.service.add_carton(
            session.inventory_id,
            AddCartonRequest(
                class_name="Missed carton",
                bounding_box={"x1": 700, "y1": 500, "x2": 850, "y2": 650},
                source_image_id=session.images[1].image_id,
            ),
        )
        manual = updated.cartons[0]

        self.assertEqual(manual.source, "manual")
        self.assertIsNone(manual.confidence)
        self.assertIsNone(manual.original_detection)
        self.assertEqual(manual.source_image_id, session.images[1].image_id)
        self.assertEqual([image.carton_count for image in updated.images], [0, 1])

    def test_manual_carton_defaults_to_primary_image_and_counts_update_after_removal(self):
        session = self.service.create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("one.jpg", 640, 480, []), image_input("two.jpg", 900, 700, [])
        ]))
        updated = self.service.add_carton(session.inventory_id, AddCartonRequest())
        carton = updated.cartons[0]
        self.assertEqual(carton.source_image_id, session.primary_image_id)

        self.service.remove_carton(session.inventory_id, carton.carton_id)
        refreshed = self.service.get(session.inventory_id)
        self.assertEqual([image.carton_count for image in refreshed.images], [0, 0])

    def test_later_image_addition_and_primary_selection_update_legacy_aliases(self):
        session = self.service.create(CreateInventoryRequest(
            source_detection=detection_result(640, 480, [])
        ))
        added = self.service.add_image(
            session.inventory_id,
            image_input("later.png", 1200, 900, [{"x1": 5, "y1": 5, "x2": 50, "y2": 50}]),
        )
        self.assertEqual(added.image_count, 2)
        self.assertEqual(added.carton_count, 1)
        self.assertEqual(added.images[1].carton_count, 1)

        selected = self.service.set_primary_image(session.inventory_id, added.images[1].image_id)
        self.assertEqual(selected.primary_image_id, added.images[1].image_id)
        self.assertEqual((selected.model_name, selected.image_width, selected.image_height),
                         ("yolo26n", 1200, 900))

    def test_safe_image_lookup_is_scoped_to_inventory(self):
        first = self.service.create(CreateInventoryRequest(
            source_detection=detection_result(640, 480, [])
        ))
        second = self.service.create(CreateInventoryRequest(
            source_detection=detection_result(640, 480, [])
        ))
        image = self.service.get_image(first.inventory_id, first.images[0].image_id)
        self.assertEqual(image.image_id, first.images[0].image_id)
        with self.assertRaises(InventoryImageNotFound):
            self.service.get_image(second.inventory_id, first.images[0].image_id)

    def test_bbox_validation_uses_associated_image_dimensions(self):
        session = self.service.create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("small.jpg", 640, 480, []), image_input("large.jpg", 900, 700, [])
        ]))
        self.service.add_carton(session.inventory_id, AddCartonRequest(
            bounding_box={"x1": 700, "y1": 500, "x2": 850, "y2": 650},
            source_image_id=session.images[1].image_id,
        ))
        with self.assertRaises(ValueError):
            self.service.add_carton(session.inventory_id, AddCartonRequest(
                bounding_box={"x1": 700, "y1": 500, "x2": 850, "y2": 650},
                source_image_id=session.images[0].image_id,
            ))

    def test_edit_bbox_validation_uses_the_cartons_source_image_dimensions(self):
        session = self.service.create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("small.jpg", 640, 480, [
                {"x1": 10, "y1": 10, "x2": 100, "y2": 100}
            ]),
            image_input("large.jpg", 900, 700, []),
        ]))
        carton = session.cartons[0]
        from inventory.schemas import UpdateCartonRequest
        with self.assertRaises(ValueError):
            self.service.update_carton(
                session.inventory_id,
                carton.carton_id,
                UpdateCartonRequest(bounding_box={"x1": 10, "y1": 10, "x2": 850, "y2": 650}),
            )

    def test_missing_image_reference_is_rejected(self):
        session = self.service.create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("one.jpg", 640, 480, [])
        ]))
        with self.assertRaises(InventoryImageNotFound):
            self.service.add_carton(session.inventory_id, AddCartonRequest(source_image_id=uuid4()))

    def test_total_carton_cap_applies_across_images(self):
        boxes = [{"x1": 0, "y1": 0, "x2": 10, "y2": 10}] * 250
        request = CreateMultiImageInventoryRequest(images=[
            image_input("one.jpg", 640, 480, boxes),
            image_input("two.jpg", 640, 480, boxes),
            image_input("three.jpg", 640, 480, [{"x1": 0, "y1": 0, "x2": 10, "y2": 10}]),
        ])
        with self.assertRaisesRegex(ValueError, "500"):
            self.service.create_multi(request)


class MultiImageInventorySchemaTests(unittest.TestCase):
    def test_duplicate_image_ids_are_rejected(self):
        image_id = uuid4()
        image = InventoryImageRecord(
            image_id=image_id,
            original_filename="image.jpg",
            image_width=100,
            image_height=100,
            model_name="yolo26n",
            carton_count=0,
        )
        with self.assertRaises(ValidationError):
            InventorySession(
                inventory_id=uuid4(), status="draft", model_name="yolo26n",
                image_width=100, image_height=100, carton_count=0, cartons=[],
                images=[image, image], primary_image_id=image_id,
            )

    def test_carton_referencing_missing_image_is_rejected(self):
        session = InventoryService().create(CreateInventoryRequest(
            source_detection=detection_result(100, 100, [{"x1": 1, "y1": 1, "x2": 20, "y2": 20}])
        ))
        data = session.model_dump()
        data["cartons"][0]["source_image_id"] = str(uuid4())
        with self.assertRaises(ValidationError):
            InventorySession.model_validate(data)

    def test_per_image_bbox_bounds_are_validated_against_source_dimensions(self):
        session = InventoryService().create_multi(CreateMultiImageInventoryRequest(images=[
            image_input("small.jpg", 100, 100, []), image_input("large.jpg", 500, 500, [])
        ]))
        from inventory.schemas import CartonRecord
        carton = CartonRecord(
            carton_id=uuid4(), source="manual", class_name="Carton", confidence=None,
            bounding_box={"x1": 10, "y1": 10, "x2": 120, "y2": 120},
            original_detection=None, review_status="pending", source_image_id=session.images[0].image_id,
        )
        data = session.model_dump()
        data["carton_count"] = 1
        data["cartons"] = [carton.model_dump()]
        with self.assertRaises(ValidationError):
            InventorySession.model_validate(data)


if __name__ == "__main__":
    unittest.main()
