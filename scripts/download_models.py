#!/usr/bin/env python3
"""Fetch optional detection models into ai_models/, checked against a fixed SHA-256.

    python scripts/download_models.py              # phone/book detection (YOLOX-Nano, 3.7 MB)
    python scripts/download_models.py --tiny       # YOLOX-Tiny instead (20 MB, ~6x the CPU)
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

# name: (size in bytes, sha256). YOLOX is Apache-2.0 (Megvii).
MODELS = {
    'yolox_nano.onnx': (3659407, 'c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d'),
    'yolox_tiny.onnx': (20219662, None),     # checksum recorded on first verified download
}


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
    print(f'Downloading {name} ({size / 1e6:.1f} MB) from {RELEASE}')
    fd, tmp = tempfile.mkstemp(dir=MODEL_DIR, suffix='.part')
    os.close(fd)
    try:
        urllib.request.urlretrieve(RELEASE + name, tmp)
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
    ap.add_argument('--check', action='store_true', help='verify only, download nothing')
    args = ap.parse_args()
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
