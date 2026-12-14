"""Extract the avatar textures from the Unity Addressables bundles.
Pure logic: ``load_bundle(prefix)`` returns the bytes of the bundle whose file
name starts with ``prefix`` (or None). UnityPy and Pillow are imported when
extraction runs, so a missing or broken layer is reported as a failure of
the extraction, not of importing this module.
"""
from __future__ import annotations
import io
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

try:
    from . import placeholders
except ImportError:  # Lambda: handler.py sits at the asset root
    import placeholders  # type: ignore


@dataclass(frozen=True)
class Spec:
    """One output file: which bundle, which texture, and the PNG mode and size."""
    output: str          # file name under avatars/
    bundle_prefix: str   # bundle file name up to the content hash
    texture: str         # Texture2D name inside the bundle
    mode: str            # "RGBA" or "RGB"
    size: int            # width == height


def specs() -> List[Spec]:
    out: List[Spec] = []
    for ch in placeholders.CHARACTERS:
        prefix = f"character_{ch.lower()}_assets_all_"
        out.append(Spec(f"{ch}.diffuse.png", prefix, f"{ch}_idle_Diffuse_001", "RGBA", placeholders.SPRITE_SIZE))
        out.append(Spec(f"{ch}.mask.png", prefix, f"{ch}_idle_Mask_001", "RGB", placeholders.SPRITE_SIZE))
    for co in placeholders.COACHES:
        gender, colour = co.lower().split("_")
        out.append(Spec(f"{co}.png", f"coach_{gender}_{colour}_assets_all_",
                        f"coach_{gender}_idle_{colour}_00000", "RGBA", placeholders.COACH_SIZE))
    return out


def extract(load_bundle: Callable[[str], Optional[bytes]],
            log: Callable[[str], None] = print) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """Return (outputs, problems): PNG bytes per file name, and a reason per file not produced."""
    outputs: Dict[str, bytes] = {}
    problems: Dict[str, str] = {}
    try:
        import UnityPy  # type: ignore
    except Exception as e:  # noqa: BLE001
        return outputs, {s.output: f"UnityPy could not be loaded: {e}" for s in specs()}
    by_bundle: Dict[str, List[Spec]] = {}
    for s in specs():
        by_bundle.setdefault(s.bundle_prefix, []).append(s)
    for prefix, wanted in by_bundle.items():
        try:
            data = load_bundle(prefix)
            if data is None:
                raise LookupError(f"no bundle named {prefix}*.bundle")
            env = UnityPy.load(data)
            textures = {}
            for obj in env.objects:
                if obj.type.name == "Texture2D":
                    tex = obj.read()
                    textures[tex.m_Name] = tex
        except Exception as e:  # noqa: BLE001
            for s in wanted:
                problems[s.output] = f"{prefix}*: {e}"
            continue
        for s in wanted:
            try:
                tex = textures.get(s.texture)
                if tex is None:
                    raise LookupError(f"texture {s.texture} not found")
                img = tex.image
                if img.size != (s.size, s.size):
                    raise ValueError(f"texture {s.texture} is {img.size[0]}x{img.size[1]}, expected {s.size}x{s.size}")
                buf = io.BytesIO()
                img.convert(s.mode).save(buf, format="PNG")
                outputs[s.output] = buf.getvalue()
            except Exception as e:  # noqa: BLE001
                problems[s.output] = f"{s.texture}: {e}"
    return outputs, problems
