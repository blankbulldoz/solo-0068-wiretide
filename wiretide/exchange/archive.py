"""Publish complete content-addressed bundles using an atomic replacement."""
import os
from pathlib import Path
import re
import tempfile

from wiretide.contracts import InputError

from .codec import decode, encode

CHECKSUM = re.compile(r'[0-9a-f]{64}\Z')


class Archive:
    def __init__(self, root):
        self.root = Path(root)

    def _path(self, checksum):
        if not isinstance(checksum, str) or not CHECKSUM.fullmatch(checksum):
            raise InputError('交接件编号无效')
        return self.root / f'{checksum}.json'

    def put(self, bundle):
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(bundle['checksum'])
        with tempfile.NamedTemporaryFile(dir=self.root, prefix='.wire-', delete=False) as handle:
            pending = Path(handle.name)
            try:
                handle.write(encode(bundle))
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(pending, path)
            finally:
                pending.unlink(missing_ok=True)
        return bundle['checksum']

    def get(self, checksum):
        path = self._path(checksum)
        try:
            return decode(path.read_bytes())
        except FileNotFoundError as exc:
            raise LookupError('未找到该交接件') from exc
