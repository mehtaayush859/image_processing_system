"""Legacy interactive CLI client (original project), preserved and typed.

Change from the original: results are written to an output directory and their paths printed,
instead of `os.startfile` (Windows-only), which made the client unusable on macOS/Linux
(audit bug B3). The client is replaced by a new CLI in milestone M1.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import grpc

from sightguard.legacy import image_processor_pb2, image_processor_pb2_grpc

DEFAULT_TARGET = "localhost:50051"
InputFn = Callable[[str], str]


class GrpcImageClient:
    def __init__(
        self,
        server_address: str = DEFAULT_TARGET,
        output_dir: Path | None = None,
        input_fn: InputFn = input,
    ) -> None:
        self.channel = grpc.insecure_channel(server_address)
        self.stub = image_processor_pb2_grpc.ImageProcessorStub(self.channel)
        self.output_dir = output_dir or Path.cwd()
        self.input = input_fn
        self.current_image_data = b""
        self.operations: list[str] = []
        self.rotate_degrees = 0
        self.resize_width = 0
        self.resize_height = 0
        self.generate_thumbnail = False
        self.thumb_width = 30
        self.thumb_height = 30

    def load_image(self, image_path: str) -> None:
        """Load image bytes from a local path, re-prompting until the path is readable."""
        while True:
            try:
                self.current_image_data = Path(image_path).read_bytes()
            except FileNotFoundError:
                print("Error: File not found. Please enter a valid image path.")
            except OSError as e:
                print(f"Error: {e}. Please enter a valid image path.")
            else:
                print("Loaded Original Image.")
                return
            image_path = self.input("Enter the image file path: ").strip()

    def save_output(self, image_data: bytes, filename: str) -> Path:
        """Write a result image to the output directory and return its path."""
        path = self.output_dir / filename
        path.write_bytes(image_data)
        print(f"Saved '{path}'")
        return path

    def process_image(self) -> None:
        """Send a single API call to process the image with all selected operations."""
        print("\nOperations to be applied:")
        for op in self.operations:
            print(f"   - {op.replace('_', ' ').capitalize()}")
        if self.rotate_degrees:
            print(f"   - Rotate {self.rotate_degrees} degrees")
        if self.resize_width and self.resize_height:
            print(f"   - Resize to {self.resize_width}x{self.resize_height}")
        if self.generate_thumbnail:
            print(f"   - Generate Thumbnail ({self.thumb_width}x{self.thumb_height})")
        print("Processing the image... \n")

        request = image_processor_pb2.ImageRequest(
            image_data=self.current_image_data,
            operations=self.operations,
            rotate_degrees=self.rotate_degrees,
            resize_width=self.resize_width,
            resize_height=self.resize_height,
            generate_thumbnail=self.generate_thumbnail,
            thumbnail_width=self.thumb_width,
            thumbnail_height=self.thumb_height,
        )
        response = self.stub.ProcessImage(request)

        if response.message != "Success":
            print(f"Error from server: {response.message}")
            return

        self.save_output(response.processed_image, "final_processed_image.png")
        if self.generate_thumbnail and response.thumbnail_image:
            self.save_output(response.thumbnail_image, "final_thumbnail.png")

    def _choose_thumbnail(self) -> None:
        self.generate_thumbnail = True
        while True:
            choice = self.input("Use default size (300x300)? (yes/no): ").strip().lower()
            if choice == "yes":
                self.thumb_width, self.thumb_height = 300, 300
                return
            if choice == "no":
                try:
                    self.thumb_width = int(self.input("Enter thumbnail width: "))
                    self.thumb_height = int(self.input("Enter thumbnail height: "))
                except ValueError:
                    print("Invalid input! Please enter valid numbers for width and height.")
                else:
                    return
            else:
                print("Invalid input! Please enter 'yes' or 'no'.")

    def interactive_loop(self) -> None:
        """Run an interactive loop to allow the user to apply transformations."""
        self.load_image(self.input("Enter the image file path: ").strip())

        while True:
            print("\nAvailable operations:")
            print("1. Flip Horizontal")
            print("2. Flip Vertical")
            print("3. Rotate (custom degrees)")
            print("4. Convert to Grayscale")
            print("5. Resize")
            print("6. Generate Thumbnail")
            print("7. Rotate Left (-90 degrees)")
            print("8. Rotate Right (90 degrees)")
            print("Type 'done' to finish and process the image.")

            choice = self.input("Enter operation number (or 'done' to finish): ").strip()

            if choice.lower() == "done":
                break
            if choice == "1":
                self.operations.append("flip_horizontal")
            elif choice == "2":
                self.operations.append("flip_vertical")
            elif choice == "3":
                self.rotate_degrees = int(self.input("Enter degrees to rotate: "))
                self.operations.append("rotate")
            elif choice == "4":
                self.operations.append("grayscale")
            elif choice == "5":
                self.resize_width = int(self.input("Enter new width: "))
                self.resize_height = int(self.input("Enter new height: "))
                self.operations.append("resize")
            elif choice == "6":
                self._choose_thumbnail()
            elif choice == "7":
                self.rotate_degrees = -90
                self.operations.append("rotate")
            elif choice == "8":
                self.rotate_degrees = 90
                self.operations.append("rotate")
            else:
                print("Invalid choice! Please try again.")

        self.process_image()


def main() -> None:
    target = os.environ.get("SIGHTGUARD_LEGACY_TARGET", DEFAULT_TARGET)
    GrpcImageClient(target).interactive_loop()


if __name__ == "__main__":
    main()
