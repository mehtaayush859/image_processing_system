"""Legacy gRPC image server (original project), preserved and typed.

Behaviour is intentionally unchanged apart from the bind address (now localhost by default,
audit finding S4). Known bugs are pinned by tests in tests/legacy and fixed in milestone M1.
"""

from __future__ import annotations

import io
import os
from concurrent.futures import ThreadPoolExecutor
from typing import override

import grpc
from PIL import Image, ImageOps

from sightguard.legacy import image_processor_pb2, image_processor_pb2_grpc

DEFAULT_BIND = "127.0.0.1:50051"


class ImageProcessor:
    def __init__(self, request: image_processor_pb2.ImageRequest) -> None:
        self.request = request
        self.image: Image.Image | None = None
        self.intermediate_images: list[bytes] = []

    def process_image(self) -> image_processor_pb2.ImageResponse:
        try:
            self.image = Image.open(io.BytesIO(self.request.image_data))

            for operation in self.request.operations:
                print(f"Applying operation: {operation}")
                self._apply_operation(operation)

            processed_image_bytes = self._image_to_bytes(self.image)

            thumbnail_bytes = b""
            if self.request.generate_thumbnail:
                thumbnail_bytes = self._generate_thumbnail(self.image)

            return image_processor_pb2.ImageResponse(
                processed_image=processed_image_bytes,
                thumbnail_image=thumbnail_bytes,
                message="Success",
                intermediate_images=self.intermediate_images,
            )
        # Legacy behaviour: every failure is reported in-band. Replaced by status codes in M1.
        except Exception as e:  # noqa: BLE001
            return image_processor_pb2.ImageResponse(
                message=f"Error processing image on server side: {e!s}"
            )

    def _apply_operation(self, operation: str) -> None:
        assert self.image is not None  # noqa: S101 - set by process_image before ops run
        intermediate_image = self.image.copy()

        if operation == "flip_horizontal":
            intermediate_image = ImageOps.mirror(intermediate_image)
        elif operation == "flip_vertical":
            intermediate_image = ImageOps.flip(intermediate_image)
        elif operation == "rotate":
            intermediate_image = intermediate_image.rotate(self.request.rotate_degrees, expand=True)
        elif operation == "grayscale":
            intermediate_image = ImageOps.grayscale(intermediate_image)
        elif (
            operation == "resize"
            and self.request.resize_width > 0
            and self.request.resize_height > 0
        ):
            intermediate_image = intermediate_image.resize(
                (self.request.resize_width, self.request.resize_height)
            )

        self._store_intermediate_image(intermediate_image)
        self.image = intermediate_image

    def _store_intermediate_image(self, intermediate_image: Image.Image) -> None:
        self.intermediate_images.append(self._image_to_bytes(intermediate_image))

    @staticmethod
    def _image_to_bytes(image: Image.Image) -> bytes:
        img_byte_arr = io.BytesIO()
        image.save(img_byte_arr, format="PNG")
        return img_byte_arr.getvalue()

    def _generate_thumbnail(self, image: Image.Image) -> bytes:
        thumbnail = image.copy()
        thumb_width = self.request.thumbnail_width if self.request.thumbnail_width > 0 else 30
        thumb_height = self.request.thumbnail_height if self.request.thumbnail_height > 0 else 30
        thumbnail.thumbnail((thumb_width, thumb_height))
        return self._image_to_bytes(thumbnail)


class ImageProcessorServicer(image_processor_pb2_grpc.ImageProcessorServicer):
    @override
    def ProcessImage(
        self,
        request: image_processor_pb2.ImageRequest,
        context: grpc.ServicerContext,
    ) -> image_processor_pb2.ImageResponse:
        return ImageProcessor(request).process_image()


def create_server(address: str) -> tuple[grpc.Server, int]:
    """Build (but do not start) the server. Returns the server and the bound port."""
    server = grpc.server(ThreadPoolExecutor(max_workers=10))
    image_processor_pb2_grpc.add_ImageProcessorServicer_to_server(ImageProcessorServicer(), server)
    port = server.add_insecure_port(address)
    return server, port


def main() -> None:
    address = os.environ.get("SIGHTGUARD_LEGACY_BIND", DEFAULT_BIND)
    server, port = create_server(address)
    server.start()
    print(f"Server is running on {address} (port {port})...")
    server.wait_for_termination()


if __name__ == "__main__":
    main()
