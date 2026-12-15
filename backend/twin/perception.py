"""2D perception providers: objects in a photo, as a class, a score and a mask.

One interface, several providers; the rest of the twin never knows which one ran:

| Provider | Classes | Where it runs | Cost |
|----------|---------|---------------|------|
| `none` | — | — | free: objects come from geometry only, labelled "object" |
| `rfdetr-seg-nano` | 80 COCO classes (chair, couch, bed, dining table, tv, laptop, ...) | onnxruntime: CPU, or CUDA when onnxruntime-gpu is installed | ~0.2 s a photo on CPU, 122 MB model |

`TWIN_PERCEPTION` picks one (default `rfdetr-seg-nano`); `TWIN_DEVICE` is `auto`, `cpu` or `cuda`.
Open-vocabulary providers (Grounding DINO + SAM 2.1, both Apache-2.0 with ONNX exports) fit the
same interface; they are not added yet (see README, "Decisions").

The model is downloaded once into $MODELS_DIR (default data/models) and checked against its SHA-256.
"""

import hashlib
import logging
import os
import threading
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from .errors import TwinError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detection:
    label: str
    """In the twin's vocabulary (LABELS), e.g. "table" for COCO's "dining table"."""
    score: float
    mask: np.ndarray
    """bool, the photo's size."""
    box: tuple[float, float, float, float]


class Perception(Protocol):
    name: str
    version: str

    def detect(self, image: np.ndarray) -> list[Detection]: ...


class NoPerception:
    name = "none"
    version = "1"

    def detect(self, image: np.ndarray) -> list[Detection]:
        return []


# COCO classes found indoors, in the twin's words. Anything else a detector finds is dropped:
# people, animals and food are not part of the room.
LABELS = {
    "chair": "chair", "couch": "sofa", "bed": "bed", "dining table": "table", "tv": "monitor",
    "laptop": "laptop", "potted plant": "plant", "backpack": "bag", "handbag": "bag", "suitcase": "suitcase",
    "bottle": "bottle", "cup": "cup", "book": "book", "vase": "vase", "clock": "clock", "bench": "bench",
    "keyboard": "keyboard", "mouse": "mouse", "microwave": "microwave", "oven": "oven", "sink": "sink",
    "refrigerator": "refrigerator", "toilet": "toilet", "umbrella": "umbrella", "teddy bear": "toy",
    "sports ball": "ball", "bowl": "bowl", "cell phone": "phone", "remote": "remote", "toaster": "toaster",
}

COCO_NAMES = {
    1: "person", 2: "bicycle", 3: "car", 4: "motorcycle", 5: "airplane", 6: "bus", 7: "train", 8: "truck",
    9: "boat", 10: "traffic light", 11: "fire hydrant", 13: "stop sign", 14: "parking meter", 15: "bench",
    16: "bird", 17: "cat", 18: "dog", 19: "horse", 20: "sheep", 21: "cow", 22: "elephant", 23: "bear",
    24: "zebra", 25: "giraffe", 27: "backpack", 28: "umbrella", 31: "handbag", 32: "tie", 33: "suitcase",
    34: "frisbee", 35: "skis", 36: "snowboard", 37: "sports ball", 38: "kite", 39: "baseball bat",
    40: "baseball glove", 41: "skateboard", 42: "surfboard", 43: "tennis racket", 44: "bottle",
    46: "wine glass", 47: "cup", 48: "fork", 49: "knife", 50: "spoon", 51: "bowl", 52: "banana",
    53: "apple", 54: "sandwich", 55: "orange", 56: "broccoli", 57: "carrot", 58: "hot dog", 59: "pizza",
    60: "donut", 61: "cake", 62: "chair", 63: "couch", 64: "potted plant", 65: "bed", 67: "dining table",
    70: "toilet", 72: "tv", 73: "laptop", 74: "mouse", 75: "remote", 76: "keyboard", 77: "cell phone",
    78: "microwave", 79: "oven", 80: "toaster", 81: "sink", 82: "refrigerator", 84: "book", 85: "clock",
    86: "vase", 87: "scissors", 88: "teddy bear", 89: "hair drier", 90: "toothbrush",
}


class RfDetrSeg:
    """RF-DETR-Seg Nano (Roboflow, Apache-2.0), ONNX export at 312 × 312."""

    name = "rfdetr-seg-nano"
    version = "1"
    url = "https://huggingface.co/VirnectUnityTeam/RF-DETR-Seg-Nano/resolve/f888a9d103dd11befa90a372e064e534351ba191/rf-detr-seg-nano.onnx"
    sha256 = "8d4ee9744d56cbdfe0de410bd248bbc95362c8709926c079e4ff44645f78df6e"
    file = "rf-detr-seg-nano.onnx"
    size = 312
    _sessions: dict = {}
    _lock = threading.Lock()

    def __init__(self, min_score: float = 0.35, device: str | None = None, session=None):
        self.min_score = min_score
        self.device = device or os.getenv("TWIN_DEVICE", "auto")
        self._session = session

    def session(self):
        if self._session is not None:
            return self._session
        with self._lock:
            if self.device not in self._sessions:
                import onnxruntime

                path = Path(os.getenv("MODELS_DIR", "data/models")) / self.file
                if not path.is_file():
                    download(self.url, self.sha256, path)
                self._sessions[self.device] = onnxruntime.InferenceSession(str(path), providers=execution_providers(self.device))
                log.info("perception %s on %s", self.name, self._sessions[self.device].get_providers()[0])
            return self._sessions[self.device]

    def detect(self, image: np.ndarray) -> list[Detection]:
        height, width = image.shape[:2]
        rgb = cv2.cvtColor(cv2.resize(image, (self.size, self.size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        tensor = ((rgb.astype(np.float32) / 255 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]).astype(np.float32).transpose(2, 0, 1)[None]
        session = self.session()
        outputs = session.run(None, {session.get_inputs()[0].name: tensor})
        # The export's output names are mixed up; tell the outputs apart by shape:
        # boxes (1, 100, 4) normalised cx, cy, w, h; class logits (1, 100, 91); mask logits (1, 100, 78, 78).
        boxes = next(o for o in outputs if o.ndim == 3 and o.shape[-1] == 4)[0]
        logits = next(o for o in outputs if o.ndim == 3 and o.shape[-1] != 4)[0]
        masks = next(o for o in outputs if o.ndim == 4)[0]
        scores = 1 / (1 + np.exp(-logits))
        classes, best = scores.argmax(axis=1), scores.max(axis=1)
        found = []
        for i in np.argsort(-best):
            if best[i] < self.min_score:
                break
            label = LABELS.get(COCO_NAMES.get(int(classes[i]), ""))
            if label is None:
                continue
            mask = cv2.resize(masks[i], (width, height), interpolation=cv2.INTER_LINEAR) > 0
            if not mask.any():
                continue
            cx, cy, w, h = boxes[i]
            box = (float((cx - w / 2) * width), float((cy - h / 2) * height), float((cx + w / 2) * width), float((cy + h / 2) * height))
            found.append(Detection(label, float(best[i]), mask, box))
        return found


PROVIDERS = {"none": NoPerception, "rfdetr-seg-nano": RfDetrSeg}


def get_perception(name: str | None = None) -> Perception:
    name = name or os.getenv("TWIN_PERCEPTION", "rfdetr-seg-nano")
    if name not in PROVIDERS:
        raise TwinError("unknown_perception", f"No perception provider {name!r}.", f"Use one of {', '.join(PROVIDERS)}.")
    return PROVIDERS[name]()


def execution_providers(device: str) -> list[str]:
    """onnxruntime providers for `device`: CUDA only when asked for or available (auto), CPU always last."""
    import onnxruntime

    available = onnxruntime.get_available_providers()
    if device in ("auto", "cuda") and "CUDAExecutionProvider" in available:
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    if device == "cuda":
        log.warning("TWIN_DEVICE=cuda but onnxruntime has no CUDA provider (install onnxruntime-gpu); using the CPU")
    return ["CPUExecutionProvider"]


def download(url: str, sha256: str, path: Path) -> None:
    log.info("downloading %s to %s", url.rsplit("/", 1)[-1], path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as out:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != sha256:
            raise TwinError("model_corrupt", f"{path.name} downloaded wrongly.", "Try again.")
        os.replace(tmp, path)
    except OSError as error:
        raise TwinError("model_unavailable", f"{path.name} could not be downloaded ({error}).", "The server needs internet access once.") from error
    finally:
        tmp.unlink(missing_ok=True)
