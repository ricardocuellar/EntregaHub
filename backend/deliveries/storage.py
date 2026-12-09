import logging
import os
from pathlib import PureWindowsPath
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import FileSystemStorage
from django.core.files.utils import validate_file_name
from django.utils.deconstruct import deconstructible


logger = logging.getLogger(__name__)


@deconstructible
class PrivateFileStorage(FileSystemStorage):
    """Local private files, with server-generated keys and no public URL."""

    def __init__(self):
        super().__init__(allow_overwrite=False)

    @property
    def base_location(self):
        return settings.PRIVATE_FILES_ROOT

    @property
    def location(self):
        # Resolve the setting at use time, including inside override_settings.
        return os.path.abspath(self.base_location)

    def get_valid_name(self, name):
        name = str(name)
        validate_file_name(name)
        if '/' in name or '\\' in name or PureWindowsPath(name).drive:
            raise SuspiciousFileOperation('Only a filename is accepted, not a path.')
        return super().get_valid_name(name)

    def generate_filename(self, filename):
        return self.get_valid_name(filename)

    def get_available_name(self, name, max_length=None):
        filename = self.get_valid_name(name)
        extension = os.path.splitext(filename)[1].lower()
        while True:
            key = f'{uuid4().hex}{extension}'
            if max_length is not None and len(key) > max_length:
                raise SuspiciousFileOperation('The file field is too short for a private key.')
            if not self.exists(key):
                return key

    def url(self, name):
        raise NotImplementedError('Private files have no public URL.')

    def _save(self, name, content):
        # Claim a unique file exclusively, so a partial write can only remove
        # the file owned by this attempt, even when another writer collides.
        os.makedirs(self.location, exist_ok=True)
        while True:
            path = self.path(name)
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                name = self.get_available_name(name)
                continue
            break
        try:
            with os.fdopen(descriptor, 'wb') as destination:
                for chunk in content.chunks():
                    destination.write(chunk)
        except BaseException:
            try:
                self.delete(name)
            except OSError:
                logger.error('No se pudo limpiar una escritura privada incompleta.')
            raise
        return name
