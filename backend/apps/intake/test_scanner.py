import io
from unittest.mock import patch
from django.test import SimpleTestCase
from .scanner import ClamAVScanner,ScannerUnavailable

class FakeSocket:
    def __init__(self,response): self.response=response;self.sent=[];self.timeout=None
    def settimeout(self,value): self.timeout=value
    def sendall(self,data): self.sent.append(data)
    def recv(self,size): return self.response
    def __enter__(self): return self
    def __exit__(self,*args): return None

class ClamAVProtocolTests(SimpleTestCase):
    @patch('apps.intake.scanner.socket.create_connection')
    def test_clean_stream_result(self,connect):
        fake=FakeSocket(b'stream: OK\0');connect.return_value=fake
        result=ClamAVScanner(host='127.0.0.1',port=3310).scan_stream(io.BytesIO(b'test data'),100)
        self.assertEqual(result['result'],'clean')
        self.assertEqual(fake.sent[0],b'zINSTREAM\0')
        self.assertEqual(fake.sent[-1],b'\0\0\0\0')
    @patch('apps.intake.scanner.socket.create_connection')
    def test_found_stream_result(self,connect):
        fake=FakeSocket(b'stream: Eicar-Test-Signature FOUND\0');connect.return_value=fake
        result=ClamAVScanner().scan_stream(io.BytesIO(b'virus'),100)
        self.assertEqual(result['result'],'infected')
    @patch('apps.intake.scanner.socket.create_connection')
    def test_empty_scanner_response_is_fail_closed(self,connect):
        fake=FakeSocket(b'');connect.return_value=fake
        with self.assertRaises(ScannerUnavailable):
            ClamAVScanner().scan_stream(io.BytesIO(b'x'),10)
    @patch('apps.intake.scanner.socket.create_connection')
    def test_connection_failure_raises_unavailable(self,connect):
        connect.side_effect=OSError('offline')
        with self.assertRaises(ScannerUnavailable):
            ClamAVScanner().scan_stream(io.BytesIO(b'x'),10)
