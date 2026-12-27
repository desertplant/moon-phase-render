"""Output dimensions supported by Blender 5.x, independent of map resolution."""

MIN_WIDTH = 4
MAX_WIDTH = 65536
DEFAULT_WIDTH = 512


def validate_width(width):
    if (isinstance(width, bool) or not isinstance(width, int)
            or not MIN_WIDTH <= width <= MAX_WIDTH):
        raise ValueError(f"width must be an integer between {MIN_WIDTH} and {MAX_WIDTH}")
    return width
