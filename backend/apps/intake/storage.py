from django.conf import settings
from django.core.files.storage import FileSystemStorage

class QuarantineStorage(FileSystemStorage):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('location', settings.SDIX_PRIVATE_UPLOAD_ROOT)
        kwargs.setdefault('base_url', None)
        super().__init__(*args, **kwargs)
    def url(self, name):
        raise ValueError('Quarantine objects do not have public URLs.')

quarantine_storage = QuarantineStorage()
