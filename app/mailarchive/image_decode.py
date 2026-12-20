"""Decode untrusted image frames in an isolated child, without database access."""
import sys
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError


def decode(source, limit, minimum):
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    with Image.open(source) as image:
        for i in range(limit):
            try:
                image.seek(i)
            except EOFError:
                break
            if max(image.size) < minimum:
                continue
            frame = ImageOps.exif_transpose(image.copy())
            if frame.mode not in ("RGB", "L"):
                frame = frame.convert("RGB")
            frame.save(f"{i:06}.png")


if __name__ == "__main__":
    try:
        decode(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
    except UnidentifiedImageError:
        sys.exit(2)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombWarning,
            Image.DecompressionBombError) as exc:
        print(str(exc)[:300], file=sys.stderr)
        sys.exit(3)
