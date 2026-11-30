"""Finds the person in a picture (for effects that touch only the person, like a white silhouette flash).
Uses MediaPipe's small selfie segmenter (about 16 MB, fetched once on first use into the models folder).
person(frame) -> float32 array h x w: 1.0 where the person is, 0.0 for the background."""
import os
import urllib.request

import numpy as np

URL = "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite"
_seg = None


class NoCutout(Exception):
    pass


def _models():
    try:
        import kit
        return os.path.join(kit.KIT, "models")
    except Exception:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")


def _model():
    path = os.path.join(_models(), "selfie_multiclass_256x256.tflite")
    if os.path.isfile(path) and os.path.getsize(path) > 100000:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with urllib.request.urlopen(URL, timeout=90) as r, open(path + ".part", "wb") as f:
            while True:
                b = r.read(65536)
                if not b:
                    break
                f.write(b)
        os.replace(path + ".part", path)
    except Exception as e:
        raise NoCutout("the person cut-out file could not be downloaded (%s)" % e)
    return path


def person(frame):
    global _seg
    try:
        import mediapipe as mp
        from mediapipe.tasks import python as mpp
        from mediapipe.tasks.python import vision
    except Exception as e:
        raise NoCutout("MediaPipe is not installed (%s)" % e)
    if _seg is None:
        opts = vision.ImageSegmenterOptions(base_options=mpp.BaseOptions(model_asset_path=_model()),
                                            running_mode=vision.RunningMode.IMAGE,
                                            output_category_mask=True, output_confidence_masks=True)
        _seg = vision.ImageSegmenter.create_from_options(opts)
    # fast: look at a small copy (the model works at 256 px anyway). Every frame: a person's hands move, skipping frames leaves a ghost.
    import cv2
    h, w = frame.shape[:2]
    k = min(1.0, 320.0 / max(h, w))
    small = cv2.resize(frame, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else frame
    res = _seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(small)))
    conf = res.confidence_masks
    if conf:        # soft edge: person = 1 - "background" confidence (no blocky staircase)
        m = 1.0 - np.squeeze(np.asarray(conf[0].numpy_view(), dtype=np.float32))
        m = np.clip((m - 0.2) / 0.6, 0.0, 1.0)
    else:
        m = (np.asarray(res.category_mask.numpy_view()) != 0).astype(np.float32)
    if m.shape != (h, w):
        m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
    return m
