"""VSL typed value system: rational time, units, colors, vectors, and references."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Dict, Tuple, Union


NAMED_COLORS: Dict[str, Tuple[int, int, int, int]] = {
    "transparent": (0, 0, 0, 0),
    "black": (0, 0, 0, 255),
    "white": (255, 255, 255, 255),
    "red": (255, 0, 0, 255),
    "green": (0, 128, 0, 255),
    "blue": (0, 0, 255, 255),
    "yellow": (255, 255, 0, 255),
    "cyan": (0, 255, 255, 255),
    "magenta": (255, 0, 255, 255),
    "gray": (128, 128, 128, 255),
    "grey": (128, 128, 128, 255),
    "silver": (192, 192, 192, 255),
    "orange": (255, 165, 0, 255),
    "gold": (255, 215, 0, 255),
    "navy": (0, 0, 128, 255),
    "teal": (0, 128, 128, 255),
    "coral": (255, 127, 80, 255),
    "crimson": (220, 20, 60, 255),
    "ivory": (255, 255, 240, 255),
}


def srgb_channel_to_linear(c: float) -> float:
    """IEC 61966-2-1 sRGB to linear-sRGB transfer."""
    c = max(0.0, min(1.0, c))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def linear_channel_to_srgb(c: float) -> float:
    """Linear-sRGB to IEC 61966-2-1 sRGB transfer."""
    c = max(0.0, min(1.0, c))
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def parse_fraction_decimal(text: str) -> Fraction:
    """Parse decimal string into an exact Fraction without binary float error."""
    return Fraction(text.strip())


@dataclass(frozen=True)
class RasterLength:
    """Screen-space length in delivery raster pixels (px) or percentage (%)."""

    value: float
    unit: str = "px"  # "px" or "%"

    def resolve(self, reference: float = 0.0) -> float:
        if self.unit == "%":
            return (self.value / 100.0) * reference
        return self.value

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "raster_length", "value": self.value, "unit": self.unit}


@dataclass(frozen=True)
class WorldDistance:
    """Physical 3D world distance in meters (m) or centimeters (cm)."""

    meters: float
    raw_value: float
    unit: str = "m"

    @classmethod
    def from_unit(cls, value: float, unit: str) -> "WorldDistance":
        if unit == "m":
            return cls(meters=value, raw_value=value, unit="m")
        if unit == "cm":
            return cls(meters=value / 100.0, raw_value=value, unit="cm")
        raise ValueError(f"Unsupported world distance unit: {unit}")

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "world_distance", "meters": self.meters, "unit": self.unit}


@dataclass(frozen=True)
class LensLength:
    """Optical focal/sensor length in millimeters (mm)."""

    mm: float

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "lens_length", "mm": self.mm, "unit": "mm"}


@dataclass(frozen=True)
class FrameRate:
    """Exact positive rational frame rate (e.g. 30/1 or 30000/1001)."""

    num: int
    den: int = 1

    def __post_init__(self) -> None:
        if self.num <= 0 or self.den <= 0:
            raise ValueError(f"Frame rate must be positive, got {self.num}/{self.den}")
        g = math.gcd(self.num, self.den)
        object.__setattr__(self, "num", self.num // g)
        object.__setattr__(self, "den", self.den // g)

    @property
    def fraction(self) -> Fraction:
        return Fraction(self.num, self.den)

    @property
    def as_float(self) -> float:
        return self.num / self.den

    def frame_time(self, frame_index: int) -> Fraction:
        """Exact rational time in seconds for frame n: n * den / num."""
        return Fraction(frame_index * self.den, self.num)

    def frame_count(self, duration: Fraction) -> Tuple[int, bool]:
        """Return (ceil(duration * fps), is_exact_aligned)."""
        exact = duration * self.fraction
        count = math.ceil(exact)
        aligned = exact.denominator == 1
        return count, aligned

    def to_dict(self) -> Dict[str, Any]:
        return {"num": self.num, "den": self.den}


@dataclass(frozen=True)
class RationalTime:
    """Exact rational time in seconds."""

    seconds: Fraction

    @classmethod
    def from_unit(cls, raw: str, unit: str, fps: FrameRate) -> "RationalTime":
        val = parse_fraction_decimal(raw)
        if unit == "s":
            return cls(val)
        if unit == "ms":
            return cls(val / Fraction(1000, 1))
        if unit == "f":
            return cls(val * Fraction(fps.den, fps.num))
        raise ValueError(f"Unsupported time unit: {unit}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "num": self.seconds.numerator,
            "den": self.seconds.denominator,
            "seconds": float(self.seconds),
        }


@dataclass(frozen=True)
class Angle:
    """Angle normalized in degrees."""

    degrees: float

    @classmethod
    def from_unit(cls, value: float, unit: str) -> "Angle":
        if unit == "deg":
            return cls(value)
        if unit == "rad":
            return cls(math.degrees(value))
        raise ValueError(f"Unsupported angle unit: {unit}")

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "angle", "degrees": self.degrees}


@dataclass(frozen=True)
class Color:
    """RGBA color in sRGB [0..1] with linear-sRGB conversion helpers."""

    r: float
    g: float
    b: float
    a: float = 1.0
    space: str = "srgb"

    @classmethod
    def from_hex(cls, hex_str: str) -> "Color":
        h = hex_str.lstrip("#")
        if len(h) == 3:
            r, g, b = (int(c * 2, 16) / 255.0 for c in h)
            return cls(r, g, b, 1.0)
        if len(h) == 4:
            r, g, b, a = (int(c * 2, 16) / 255.0 for c in h)
            return cls(r, g, b, a)
        if len(h) == 6:
            r = int(h[0:2], 16) / 255.0
            g = int(h[2:4], 16) / 255.0
            b = int(h[4:6], 16) / 255.0
            return cls(r, g, b, 1.0)
        if len(h) == 8:
            r = int(h[0:2], 16) / 255.0
            g = int(h[2:4], 16) / 255.0
            b = int(h[4:6], 16) / 255.0
            a = int(h[6:8], 16) / 255.0
            return cls(r, g, b, a)
        raise ValueError(f"Invalid hex color: {hex_str}")

    @classmethod
    def from_name(cls, name: str) -> "Color":
        key = name.lower()
        if key not in NAMED_COLORS:
            raise ValueError(f"Unknown color name: {name}")
        r, g, b, a = NAMED_COLORS[key]
        return cls(r / 255.0, g / 255.0, b / 255.0, a / 255.0)

    def to_linear(self) -> Tuple[float, float, float, float]:
        if self.space == "linear-srgb":
            return (self.r, self.g, self.b, self.a)
        return (
            srgb_channel_to_linear(self.r),
            srgb_channel_to_linear(self.g),
            srgb_channel_to_linear(self.b),
            self.a,
        )

    @classmethod
    def from_linear(cls, r: float, g: float, b: float, a: float) -> "Color":
        return cls(
            linear_channel_to_srgb(r),
            linear_channel_to_srgb(g),
            linear_channel_to_srgb(b),
            max(0.0, min(1.0, a)),
            space="srgb",
        )

    def to_rgba8(self) -> Tuple[int, int, int, int]:
        return (
            int(round(max(0.0, min(1.0, self.r)) * 255)),
            int(round(max(0.0, min(1.0, self.g)) * 255)),
            int(round(max(0.0, min(1.0, self.b)) * 255)),
            int(round(max(0.0, min(1.0, self.a)) * 255)),
        )

    def to_hex(self) -> str:
        r, g, b, a = self.to_rgba8()
        if a == 255:
            return f"#{r:02X}{g:02X}{b:02X}"
        return f"#{r:02X}{g:02X}{b:02X}{a:02X}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": "color",
            "r": round(self.r, 6),
            "g": round(self.g, 6),
            "b": round(self.b, 6),
            "a": round(self.a, 6),
            "hex": self.to_hex(),
            "space": self.space,
        }


@dataclass(frozen=True)
class Vec3:
    """3-component vector with homogeneous unit (m, deg, px, or scalar)."""

    x: float
    y: float
    z: float
    unit: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "vec3", "x": self.x, "y": self.y, "z": self.z, "unit": self.unit}


@dataclass(frozen=True)
class AssetRef:
    """Hash-locked project asset path."""

    path: str

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "asset", "path": self.path}


@dataclass(frozen=True)
class NodeRef:
    """Stable reference to a node or node.channel."""

    path: str

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": "ref", "path": self.path}


VslValue = Union[
    RasterLength,
    WorldDistance,
    LensLength,
    FrameRate,
    RationalTime,
    Angle,
    Color,
    Vec3,
    AssetRef,
    NodeRef,
    float,
    int,
    str,
    bool,
    Tuple[Any, ...],
]
