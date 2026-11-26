import csv
import io
import json
from pathlib import Path
from rest_framework.exceptions import ValidationError

ALLOWED_EXTENSIONS = {'.csv':'csv','.json':'json','.txt':'text'}

def validate_upload(upload, max_bytes):
    if not upload or not getattr(upload,'name',None):
        raise ValidationError({'file':'A file is required.'})
    if upload.size <= 0:
        raise ValidationError({'file':'Empty files are not accepted.'})
    if upload.size > max_bytes:
        raise ValidationError({'file':f'File exceeds the {max_bytes}-byte limit.'})
    ext=Path(upload.name).suffix.lower()
    detected=ALLOWED_EXTENSIONS.get(ext)
    if not detected:
        raise ValidationError({'file':'Unsupported file extension. Accepted formats: CSV, JSON, TXT.'})
    sample=upload.read(8192)
    upload.seek(0)
    if b'\x00' in sample:
        raise ValidationError({'file':'Binary/null-byte content is not accepted for these formats.'})
    try:
        text=sample.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValidationError({'file':'Text files must use UTF-8 encoding.'})
    if detected=='json':
        try:
            upload.seek(0)
            json_bytes=upload.read(max_bytes+1)
            if len(json_bytes)>max_bytes:
                raise ValueError('JSON exceeds the limit.')
            payload=json.loads(json_bytes.decode('utf-8-sig'))
            if not isinstance(payload,(dict,list)):
                raise ValueError('JSON root must be an object or array.')
        except (ValueError,UnicodeDecodeError,RecursionError):
            raise ValidationError({'file':'Invalid JSON or unsupported JSON structure.'})
        finally:
            upload.seek(0)
    elif detected=='csv':
        try:
            rows=csv.reader(io.StringIO(text),strict=True)
            first=next(rows,None)
            if first is None or not first or not any(cell.strip() for cell in first):
                raise ValueError('No header/row content.')
        except (csv.Error,ValueError):
            raise ValidationError({'file':'CSV could not be read as UTF-8 text.'})
    return detected


def hash_upload(upload, max_bytes, detected_format):
    import codecs
    import hashlib
    digest=hashlib.sha256()
    decoder=codecs.getincrementaldecoder('utf-8-sig')() if detected_format in {'csv','text'} else None
    counted=0
    upload.seek(0)
    for chunk in upload.chunks():
        counted += len(chunk)
        if counted > max_bytes:
            raise ValidationError({'file':'File exceeds configured upload limit.'})
        if b'\\x00' in chunk and detected_format in {'csv','text'}:
            raise ValidationError({'file':'Null-byte content is not accepted for text formats.'})
        if decoder is not None:
            try:
                decoder.decode(chunk,final=False)
            except UnicodeDecodeError:
                raise ValidationError({'file':'Text files must use valid UTF-8 encoding.'})
        digest.update(chunk)
    if decoder is not None:
        try:
            decoder.decode(b'',final=True)
        except UnicodeDecodeError:
            raise ValidationError({'file':'Text files must use valid UTF-8 encoding.'})
    upload.seek(0)
    return digest.hexdigest(), counted
