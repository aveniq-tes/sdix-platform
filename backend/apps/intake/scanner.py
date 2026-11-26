import socket
import struct
from django.conf import settings

class ScannerUnavailable(RuntimeError):
    pass

class ClamAVScanner:
    def __init__(self, host=None, port=None, timeout=None):
        self.host=host or settings.SDIX_CLAMAV_HOST
        self.port=port or settings.SDIX_CLAMAV_PORT
        self.timeout=timeout or settings.SDIX_CLAMAV_TIMEOUT
    def _command(self,command):
        try:
            with socket.create_connection((self.host,self.port),timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(b'z'+command.encode('ascii')+b'\0')
                chunks=[]
                while True:
                    data=sock.recv(4096)
                    if not data: break
                    chunks.append(data)
                    if b'\0' in data: break
                return b''.join(chunks).split(b'\0',1)[0].decode('utf-8','replace')
        except OSError as exc:
            raise ScannerUnavailable(f'ClamAV connection failed: {exc.__class__.__name__}') from exc
    def ping(self):
        return self._command('PING')
    def version(self):
        return self._command('VERSION')
    def scan_stream(self,file_obj,max_bytes):
        total=0
        try:
            with socket.create_connection((self.host,self.port),timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(b'zINSTREAM\0')
                file_obj.seek(0)
                for chunk in iter(lambda:file_obj.read(1024*1024),b''):
                    total+=len(chunk)
                    if total>max_bytes:
                        raise ValueError('Artifact exceeds scanner stream limit.')
                    sock.sendall(struct.pack('!I',len(chunk)))
                    sock.sendall(chunk)
                sock.sendall(struct.pack('!I',0))
                response=[]
                while True:
                    part=sock.recv(4096)
                    if not part: break
                    response.append(part)
                    if b'\0' in part: break
                result=b''.join(response).split(b'\0',1)[0].decode('utf-8','replace')
                if not result:
                    raise ScannerUnavailable('ClamAV closed the stream without a result.')
        except OSError as exc:
            raise ScannerUnavailable(f'ClamAV scan failed: {exc.__class__.__name__}') from exc
        finally:
            file_obj.seek(0)
        if result.endswith(' OK'):
            return {'result':'clean','response':result,'bytes_scanned':total}
        if result.endswith(' FOUND'):
            return {'result':'infected','response':result,'bytes_scanned':total}
        if result.endswith(' ERROR') or 'ERROR' in result:
            raise ScannerUnavailable('ClamAV returned an error response.')
        raise ScannerUnavailable('ClamAV returned an unrecognized response.')
