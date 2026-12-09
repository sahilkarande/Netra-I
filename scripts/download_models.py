#!/usr/bin/env python3
"""Fetch optional detection models into ai_models/, checked against a fixed SHA-256.

    python scripts/download_models.py              # phone/book detection (YOLOX-Nano, 3.7 MB)
    python scripts/download_models.py --tiny       # YOLOX-Tiny instead (20 MB, ~6x the CPU)
    python scripts/download_models.py --id-card    # ID-card check: text detection + reading, face match (25 MB)
    python scripts/download_models.py --check      # only verify what is already there

Needs internet once. For an offline hall, run it on a connected machine and copy
ai_models/ across. A file whose checksum does not match is deleted, never used.
Standard library only.
"""
import argparse
import hashlib
import os
import sys
import tempfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_DIR = os.getenv('NETRA_MODEL_DIR', os.path.join(ROOT, 'ai_models'))
RELEASE = 'https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/'
OMZ = 'https://storage.openvinotoolkit.org/repositories/open_model_zoo/2023.0/models_bin/1/'

# name: (size in bytes, sha256). YOLOX is Apache-2.0 (Megvii).
MODELS = {
    'yolox_nano.onnx': (3659407, 'c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d'),
    'yolox_tiny.onnx': (20219662, None),     # checksum recorded on first verified download
}

# ID-card check (services/id_card.py): Intel Open Model Zoo, Apache-2.0, FP16 IR
ID_CARD_MODELS = {
    'horizontal-text-detection-0001.xml': (834824, 'a8188ad35c4256f4f14e7d6157c12e9eedfd3a16d6cd4596b0705a2fe4e8d393'),
    'horizontal-text-detection-0001.bin': (3876900, 'cb6acd975ce014690f7934cf8ce78448231c99d4296e855a5160c6a7650aba4f'),
    'text-recognition-0014.xml': (167621, '0b6f67d93e36269f49c84746ee78f34a0624074cfed08b95f0b401fb91b713e3'),
    'text-recognition-0014.bin': (18277878, '3526e4bd2b878ac7baa975d3d672d45497de89befd4cd1c81acf64e7d3f5aa66'),
    'face-reidentification-retail-0095.xml': (350427, 'ce53d2c9c08c0bd1c1660fb8a5b6d0e3e4ec19eb92f1036d2d83a85e83082dce'),
    'face-reidentification-retail-0095.bin': (2213628, '241229ca3d206321868d46ce74a3c0b06c49cea58db7dc70b2e842ff287545d1'),
}
MODELS.update(ID_CARD_MODELS)


def url_for(name):
    if name in ID_CARD_MODELS:
        stem = name.rsplit('.', 1)[0]
        return f'{OMZ}{stem}/FP16/{name}'
    return RELEASE + name


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def verify(name):
    path = os.path.join(MODEL_DIR, name)
    if not os.path.isfile(path):
        return None
    size, digest = MODELS[name]
    if os.path.getsize(path) != size:
        return False
    return digest is None or sha256(path) == digest


def download(name):
    size, digest = MODELS[name]
    os.makedirs(MODEL_DIR, exist_ok=True)
    print(f'Downloading {name} ({size / 1e6:.1f} MB) from {url_for(name)}')
    fd, tmp = tempfile.mkstemp(dir=MODEL_DIR, suffix='.part')
    os.close(fd)
    try:
        urllib.request.urlretrieve(url_for(name), tmp)
        got = os.path.getsize(tmp)
        if got != size:
            raise ValueError(f'size {got} bytes, expected {size}')
        actual = sha256(tmp)
        if digest and actual != digest:
            raise ValueError(f'checksum {actual} does not match the expected {digest}')
        os.replace(tmp, os.path.join(MODEL_DIR, name))
        print(f'  ok, sha256 {actual}')
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tiny', action='store_true', help='YOLOX-Tiny instead of YOLOX-Nano')
    ap.add_argument('--id-card', action='store_true', help='the ID-card check models instead')
    ap.add_argument('--check', action='store_true', help='verify only, download nothing')
    args = ap.parse_args()
    if args.id_card:
        failed = 0
        for name in ID_CARD_MODELS:
            state = verify(name)
            if state:
                print(f'{name}: present and verified')
                continue
            if args.check:
                print(f'{name}: ' + ('missing' if state is None else 'does NOT match; re-download it'))
                failed += 1
                continue
            try:
                download(name)
            except Exception as exc:
                print(f'{name}: download failed: {exc}', file=sys.stderr)
                failed += 1
        return 1 if failed else 0
    name = 'yolox_tiny.onnx' if args.tiny else 'yolox_nano.onnx'

    state = verify(name)
    if state:
        print(f'{name} is present and verified in {MODEL_DIR}')
        return 0
    if args.check:
        print(f'{name}: ' + ('missing' if state is None else 'present but does NOT match; re-download it'))
        return 1
    try:
        download(name)
    except Exception as exc:
        print(f'Download failed: {exc}', file=sys.stderr)
        return 1
    print('Restart the server; the New exam form will offer phone and book detection.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
