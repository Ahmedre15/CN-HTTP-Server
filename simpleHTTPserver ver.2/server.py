import os
import html
import mimetypes
import re
import tempfile
import time
from datetime import datetime
from email.parser import BytesHeaderParser
from email.policy import default
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, quote, urlparse
from analyzer import DataAnalyzer
from monitor import RequestMonitor, PUBLIC_DIR

HOST = os.environ.get('HOST', '127.0.0.1')
PORT = int(os.environ.get('PORT', '8080'))
PROJECT_ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = PROJECT_ROOT / 'uploads'
UPLOAD_STAGING_DIR = UPLOAD_DIR / '.incomplete'
UPLOAD_LOCK = Lock()
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_UPLOAD_BYTES + 64 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024
UPLOAD_FIELD_NAME = 'upload_file'
REQUEST_TIMEOUT_SECONDS = 30


class UploadRequestError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code


class ContentLengthReader:
    def __init__(self, stream, length):
        self.stream = stream
        self.remaining = length

    def read(self, size):
        try:
            data = self.stream.read(min(size, self.remaining))
        except TimeoutError as exc:
            raise UploadRequestError(408, 'Upload timed out while reading the request body.') from exc
        self.remaining -= len(data)
        return data

    def readline(self, limit):
        try:
            data = self.stream.readline(min(limit, self.remaining))
        except TimeoutError as exc:
            raise UploadRequestError(408, 'Upload timed out while reading the request body.') from exc
        self.remaining -= len(data)
        return data


class SimpleHTTPRequestHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(REQUEST_TIMEOUT_SECONDS)
        super().setup()

    def send_response(self, code, message=None):
        super().send_response(code, message)
        if not getattr(self, '_request_recorded', False):
            start_time = getattr(self, '_start_time', None)
            elapsed_ms = (time.perf_counter() - start_time) * 1000 if start_time is not None else 0.0
            request_path = getattr(self, 'path', None)
            command = getattr(self, 'command', None)
            route = urlparse(request_path).path if request_path else '<malformed>'
            RequestMonitor.record(command, route, code, elapsed_ms)
            self._request_recorded = True

    def handle_one_request(self):
        self._request_recorded = False
        self._start_time = time.perf_counter()
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            self.close_connection = True
            self.log_message('Connection ended while handling request/response: %s', exc)
        except TimeoutError as exc:
            self.close_connection = True
            self.log_message('Request timed out: %s', exc)

    def do_GET(self):
        parsed_url = urlparse(self.path)
        requested_path = parsed_url.path or '/'

        if requested_path in ('/dashboard', '/dashboard.html'):
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(RequestMonitor.dashboard_html().encode('utf-8'))
            return

        if requested_path == '/files':
            self._send_file_transfer_page()
            return

        if requested_path == '/download':
            self._handle_file_download(parse_qs(parsed_url.query, keep_blank_values=True))
            return

        if requested_path in ('/result.html', '/image_result.html'):
            self._send_text_response(404, '<h1>404 Not Found: Result templates are only available after submission.</h1>')
            return

        if requested_path == '/':
            requested_path = '/index.html'

        safe_path = self._resolve_public_path(requested_path)
        if safe_path is None or not safe_path.exists() or not safe_path.is_file():
            escaped_path = html.escape(self.path)
            self._send_text_response(404, f"<h1>404 Not Found: {escaped_path} does not exist.</h1>")
            return

        content_type, _ = mimetypes.guess_type(str(safe_path))
        if not content_type:
            content_type = 'application/octet-stream'

        self.send_response(200)
        self.send_header('Content-type', f'{content_type}; charset=utf-8' if content_type.startswith('text/') else content_type)
        self.send_header('Content-Length', str(safe_path.stat().st_size))
        self.end_headers()
        with safe_path.open('rb') as file:
            while chunk := file.read(UPLOAD_CHUNK_SIZE):
                self.wfile.write(chunk)

    def do_POST(self):
        route = urlparse(self.path).path
        supported_routes = (
            '/upload',
            '/submit',
            '/submit.html',
            '/image-upload',
            '/image-upload.html',
        )
        if route not in supported_routes:
            self.close_connection = True
            self._send_text_response(400, '<h1>400 Bad Request: Unknown Action</h1>')
            return

        if self.headers.get_all('Transfer-Encoding', []):
            self._send_post_error(route, 400, 'Transfer-Encoding is not supported.')
            return

        content_length, error_message = self._validated_content_length()
        if error_message:
            self._send_post_error(route, 400, error_message)
            return

        if content_length > MAX_REQUEST_BYTES:
            self._send_post_error(route, 413, 'The POST request exceeds the size limit.')
            return

        if route == '/upload':
            self._handle_file_upload(content_length)
            return

        if route in ('/submit', '/submit.html'):
            try:
                raw_post_data = self.rfile.read(content_length)
            except TimeoutError:
                self._send_post_error(route, 408, 'Timed out while reading the request body.')
                return

            if len(raw_post_data) != content_length:
                self.close_connection = True
                self._send_post_error(route, 400, 'Incomplete request body.')
                return

            post_data_str = raw_post_data.decode('utf-8', errors='replace')
            parsed_data = parse_qs(post_data_str)
            DataAnalyzer.analyze_text_content(self, parsed_data)
            return

        if route in ('/image-upload', '/image-upload.html'):
            DataAnalyzer.handle_image_upload(self, content_length, MAX_UPLOAD_BYTES)
            return

    def _validated_content_length(self):
        values = self.headers.get_all('Content-Length', [])
        if not values:
            return None, 'Missing Content-Length header.'
        if len(values) != 1:
            return None, 'Multiple Content-Length headers are not allowed.'

        value = values[0].strip()
        if not value.isascii() or not value.isdigit():
            return None, 'Invalid Content-Length header.'

        try:
            return int(value), None
        except ValueError:
            return None, 'Invalid Content-Length header.'

    def _send_post_error(self, route, status_code, message):
        self.close_connection = True
        if route == '/upload':
            self._send_upload_error(status_code, message)
            return
        label = 'Request Timeout' if status_code == 408 else 'Request Error'
        self._send_text_response(
            status_code,
            f'<h1>{status_code} {label}: {html.escape(message)}</h1>',
        )

    def _handle_file_upload(self, content_length):
        if content_length <= 0:
            self.close_connection = True
            self._send_upload_error(400, 'The upload request is empty or missing Content-Length.')
            return

        if content_length > MAX_REQUEST_BYTES:
            self.close_connection = True
            self._send_upload_error(413, 'The upload exceeds the 25 MiB file-size limit.')
            return

        boundary_text = self.headers.get_boundary()
        if self.headers.get_content_type() != 'multipart/form-data' or not boundary_text:
            self.close_connection = True
            self._send_upload_error(400, 'Expected a multipart file-upload request.')
            return

        try:
            boundary = boundary_text.encode('ascii')
        except UnicodeEncodeError:
            self.close_connection = True
            self._send_upload_error(400, 'Invalid multipart boundary.')
            return

        if len(boundary) > 70 or b'\r' in boundary or b'\n' in boundary:
            self.close_connection = True
            self._send_upload_error(400, 'Invalid multipart boundary.')
            return

        body = ContentLengthReader(self.rfile, content_length)
        destination = None
        temporary_path = None
        output = None
        try:
            initial_boundary = body.readline(1024)
            if initial_boundary != b'--' + boundary + b'\r\n':
                raise UploadRequestError(400, 'Malformed multipart upload.')

            header_lines = []
            header_bytes = 0
            while True:
                line = body.readline(4096)
                header_bytes += len(line)
                if not line or header_bytes > 8192:
                    raise UploadRequestError(400, 'Malformed or oversized multipart headers.')
                if line == b'\r\n':
                    break
                header_lines.append(line)

            part_headers = BytesHeaderParser(policy=default).parsebytes(
                b''.join(header_lines) + b'\r\n'
            )
            disposition = part_headers.get('Content-Disposition', '')
            filename = part_headers.get_param('filename', header='Content-Disposition')
            field_name = part_headers.get_param('name', header='Content-Disposition')
            if not disposition.startswith('form-data') or field_name != UPLOAD_FIELD_NAME:
                raise UploadRequestError(400, 'No upload file field was provided.')
            if filename is None or filename == '':
                raise UploadRequestError(400, 'Choose a file before uploading.')

            safe_filename = self._sanitize_upload_filename(filename)
            temporary_path, output = self._create_temporary_upload()
            file_size = self._copy_multipart_file(body, boundary, output)
            output.close()
            output = None
            destination = self._commit_temporary_upload(temporary_path, safe_filename)
            temporary_path = None

            message = (
                f'Uploaded {destination.name} '
                f'({self._format_file_size(file_size)}).'
            )
            self._send_file_transfer_page(message, status_code=201)
        except UploadRequestError as exc:
            self.close_connection = self.close_connection or body.remaining > 0
            self._send_upload_error(exc.status_code, str(exc))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise
        except OSError as exc:
            self.close_connection = self.close_connection or body.remaining > 0
            self.log_error('File upload failed while accessing server storage: %s', exc)
            self._send_upload_error(500, 'The server could not save the uploaded file.')
        finally:
            if output is not None:
                output.close()
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    self.log_error('Could not remove incomplete upload: %s', temporary_path)

    def _copy_multipart_file(self, body, boundary, output):
        marker = b'\r\n--' + boundary
        buffer = bytearray()
        total_written = 0

        while True:
            chunk = body.read(UPLOAD_CHUNK_SIZE)
            if not chunk:
                raise UploadRequestError(400, 'Upload ended before its multipart boundary.')
            buffer.extend(chunk)
            marker_index = buffer.find(marker)

            if marker_index >= 0:
                file_chunk = buffer[:marker_index]
                total_written += len(file_chunk)
                if total_written > MAX_UPLOAD_BYTES:
                    raise UploadRequestError(413, 'The upload exceeds the 25 MiB file-size limit.')
                output.write(file_chunk)

                trailing_data = bytes(buffer[marker_index + len(marker):])
                while body.remaining:
                    extra = body.read(min(UPLOAD_CHUNK_SIZE, body.remaining))
                    if not extra:
                        raise UploadRequestError(400, 'Upload ended unexpectedly.')
                    trailing_data += extra
                    if len(trailing_data) > 4:
                        raise UploadRequestError(400, 'Only one uploaded file is supported per request.')

                if trailing_data not in (b'--', b'--\r\n'):
                    raise UploadRequestError(400, 'Malformed multipart closing boundary.')
                return total_written

            safe_length = len(buffer) - (len(marker) - 1)
            if safe_length > 0:
                total_written += safe_length
                if total_written > MAX_UPLOAD_BYTES:
                    raise UploadRequestError(413, 'The upload exceeds the 25 MiB file-size limit.')
                output.write(buffer[:safe_length])
                del buffer[:safe_length]

    def _sanitize_upload_filename(self, filename):
        filename = str(filename).replace('\\', '/').rsplit('/', 1)[-1]
        filename = ''.join(
            '_' if ord(character) < 32 or character in '<>:"/\\|?*' else character
            for character in filename
        ).strip().rstrip('.')
        if filename in ('', '.', '..'):
            raise UploadRequestError(400, 'The filename is not valid.')
        if len(filename) > 180:
            stem = Path(filename).stem[:140]
            suffix = Path(filename).suffix[:20]
            filename = f'{stem}{suffix}'
        return filename

    def _create_temporary_upload(self):
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        UPLOAD_STAGING_DIR.mkdir(parents=True, exist_ok=True)
        output = tempfile.NamedTemporaryFile(
            mode='wb',
            dir=UPLOAD_STAGING_DIR,
            prefix='in-progress-',
            suffix='.tmp',
            delete=False,
        )
        return Path(output.name), output

    def _commit_temporary_upload(self, temporary_path, filename):
        original = Path(filename)
        with UPLOAD_LOCK:
            for index in range(10000):
                candidate_name = (
                    filename if index == 0
                    else f'{original.stem} ({index}){original.suffix}'
                )
                candidate = UPLOAD_DIR / candidate_name
                try:
                    reservation = candidate.open('xb')
                except FileExistsError:
                    continue
                reservation.close()
                try:
                    os.replace(temporary_path, candidate)
                except OSError:
                    candidate.unlink(missing_ok=True)
                    raise
                return candidate
        raise OSError('Could not reserve a unique upload filename.')

    def _handle_file_download(self, query):
        filenames = query.get('filename', [])
        if len(filenames) != 1 or not self._is_safe_download_name(filenames[0]):
            self._send_text_response(400, '<h1>400 Bad Request: Invalid download filename.</h1>')
            return

        try:
            with UPLOAD_LOCK:
                upload_root = UPLOAD_DIR.resolve()
                candidate = UPLOAD_DIR / filenames[0]
                safe_path = candidate.resolve(strict=True)
                safe_path.relative_to(upload_root)
                if not safe_path.is_file():
                    raise FileNotFoundError(safe_path)
                file_size = safe_path.stat().st_size
                download_file = safe_path.open('rb')
        except (OSError, ValueError):
            self._send_text_response(404, '<h1>404 Not Found: Uploaded file does not exist.</h1>')
            return

        content_type, _ = mimetypes.guess_type(safe_path.name)
        self.send_response(200)
        self.send_header('Content-Type', content_type or 'application/octet-stream')
        self.send_header('Content-Length', str(file_size))
        fallback_name = re.sub(r'[^A-Za-z0-9._-]', '_', safe_path.name) or 'download'
        self.send_header(
            'Content-Disposition',
            f"attachment; filename=\"{fallback_name}\"; filename*=UTF-8''{quote(safe_path.name)}",
        )
        self.end_headers()
        with download_file:
            while chunk := download_file.read(UPLOAD_CHUNK_SIZE):
                self.wfile.write(chunk)

    @staticmethod
    def _is_safe_download_name(filename):
        return (
            filename not in ('', '.', '..')
            and '/' not in filename
            and '\\' not in filename
            and not any(ord(character) < 32 for character in filename)
        )

    @staticmethod
    def _format_file_size(size):
        if size < 1024:
            return f'{size} B'
        if size < 1024 * 1024:
            return f'{size / 1024:.1f} KB'
        return f'{size / (1024 * 1024):.1f} MB'

    def _file_transfer_html(self, message=''):
        template_path = PUBLIC_DIR / 'file_transfer.html'
        template = template_path.read_text(encoding='utf-8')
        rows = []
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        with UPLOAD_LOCK:
            for file_path in sorted(UPLOAD_DIR.iterdir(), key=lambda path: path.name.casefold()):
                try:
                    resolved = file_path.resolve(strict=True)
                    resolved.relative_to(UPLOAD_DIR.resolve())
                except (OSError, ValueError):
                    continue
                if not resolved.is_file():
                    continue
                name = html.escape(resolved.name)
                href = '/download?filename=' + quote(resolved.name, safe='')
                rows.append(
                    '<li class="file-row">'
                    f'<div><strong>{name}</strong><span>{self._format_file_size(resolved.stat().st_size)}</span></div>'
                    f'<a class="btn btn-secondary" href="{html.escape(href, quote=True)}">Download</a>'
                    '</li>'
                )
        file_rows = ''.join(rows) or '<li class="empty-state">No files have been uploaded yet.</li>'
        safe_message = html.escape(message)
        return template.replace('{{UPLOAD_MESSAGE}}', safe_message).replace('{{FILE_ROWS}}', file_rows)

    def _send_file_transfer_page(self, message='', status_code=200):
        body = self._file_transfer_html(message).encode('utf-8')
        self.send_response(status_code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_upload_error(self, status_code, message):
        self._send_file_transfer_page(message, status_code=status_code)

    def _resolve_public_path(self, requested_path):
        normalized = requested_path.strip('/')
        if normalized == '':
            normalized = 'index.html'

        candidate = PUBLIC_DIR / normalized
        try:
            resolved = candidate.resolve(strict=False)
        except (OSError, RuntimeError):
            return None

        public_root = PUBLIC_DIR.resolve(strict=False)
        try:
            resolved.relative_to(public_root)
        except ValueError:
            return None
        return resolved

    def _send_text_response(self, status_code, message):
        self.send_response(status_code)
        self.send_header('Content-type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(message.encode('utf-8'))

    def log_message(self, format, *args):
        message = format % args
        safe_message = ''.join(
            character
            if character.isascii() and character.isprintable()
            else character.encode('unicode_escape').decode('ascii')
            for character in message
        )
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        print(f"[{timestamp}] [{self.address_string()}] {safe_message}")
