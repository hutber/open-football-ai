"""Colour controls for one camera in a clip download. Inputs and outputs are BGR8."""

import base64

import cv2
import numpy as np
from PIL import Image, ImageFilter


def colour_grade(settings):
    """Validate once per camera. Neutral settings keep stream-copy downloads available."""
    if settings is None:
        return None
    if not isinstance(settings, dict) or settings.keys() - {
        "brightness", "contrast", "saturation", "warmth", "sharpness", "strength", "cube"
    }:
        raise ValueError("Invalid colour controls.")

    def slider(key, low, high, default=0):
        value = settings.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Choose {key} between {low} and {high}.")
        return value / 100

    strength = slider("strength", 0, 100, 100)
    brightness = slider("brightness", -50, 50)
    contrast = slider("contrast", -50, 50)
    warmth = slider("warmth", -50, 50)
    saturation = slider("saturation", -100, 100)
    sharpness = slider("sharpness", 0, 100)
    cube = None
    if "cube" in settings:
        # Standard .cube tables store RGB with red changing fastest.
        encoded = settings["cube"]
        if not isinstance(encoded, str) or len(encoded) > 4 * 65**3:
            raise ValueError("Invalid 3D LUT.")
        try:
            rgb = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ValueError("Invalid 3D LUT.") from exc
        size = round((len(rgb) / 3) ** (1 / 3))
        if not 2 <= size <= 65 or len(rgb) != 3 * size**3:
            raise ValueError("Invalid 3D LUT dimensions.")
        table = np.frombuffer(rgb, dtype=np.uint8).astype(np.float32) / 255
        cube = ImageFilter.Color3DLUT(size, table)
    if not strength or not any((cube, brightness, contrast, warmth, saturation, sharpness)):
        return None

    # A per-channel lookup table lifts midtones without blowing out the sky.
    tone = None
    if brightness or contrast or warmth:
        x = np.linspace(0, 1, 256)[:, None]
        curve = x ** (2 ** (-1.8 * brightness))
        curve = curve + curve * (1 - curve) * (
            contrast * 4 * (curve - 0.5) + warmth * np.array([-0.85, 0, 0.85])
        )
        tone = np.rint(255 * np.clip(curve, 0, 1)).astype(np.uint8).reshape(256, 1, 3)
    # Mix towards or away from Rec. 709 luma, keeping neutral colours neutral.
    matrix = (1 + saturation) * np.eye(3) - saturation * np.array([0.0722, 0.7152, 0.2126])
    matrix = matrix.astype(np.float32)

    def apply(source):
        picture = source
        if cube is not None:
            rgb = Image.fromarray(cv2.cvtColor(picture, cv2.COLOR_BGR2RGB))
            picture = cv2.cvtColor(np.asarray(rgb.filter(cube)), cv2.COLOR_RGB2BGR)
        if tone is not None:
            picture = cv2.LUT(picture, tone)
        if saturation:
            picture = cv2.transform(picture, matrix)
        if sharpness:
            soft = cv2.GaussianBlur(picture, (5, 5), 1.2)
            picture = cv2.addWeighted(picture, 1 + sharpness, soft, -sharpness, 0)
        if strength < 1:
            picture = cv2.addWeighted(source, 1 - strength, picture, strength, 0)
        return picture

    return apply
