import html
import io
from email.errors import CloseBoundaryNotFoundDefect, StartBoundaryNotFoundDefect
from email.parser import BytesParser
from email.policy import default
from pathlib import Path

from PIL import Image, UnidentifiedImageError


class DataAnalyzer:
    @staticmethod
    def analyze_text_content(self, parsed_data):
        text_list = parsed_data.get('text_content', [''])
        text_to_analyze = text_list[0] if text_list else ''

        char_count = len(text_to_analyze)
        word_count = len(text_to_analyze.split())
        line_count = len(text_to_analyze.splitlines()) if text_to_analyze else 0

        template_path = Path(__file__).resolve().parent / 'public' / 'result.html'

        if template_path.exists():
            html_template = template_path.read_text(encoding='utf-8')
            safe_text = html.escape(text_to_analyze).replace('\n', '<br>')
            formatted_html = html_template.format(
                submitted_text=safe_text,
                char_count=char_count,
                word_count=word_count,
                line_count=line_count,
            )
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(formatted_html.encode('utf-8'))
        else:
            self.send_response(500)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write('<h1>500 Internal Server Error: Result template missing.</h1>'.encode('utf-8'))

    @staticmethod
    def handle_image_upload(self, content_length, max_image_bytes):
        content_type_header = self.headers.get('Content-Type', '')
        if content_length <= 0 or self.headers.get_content_type() != 'multipart/form-data':
            DataAnalyzer._send_image_error(self, 400, 'Missing image data or invalid Content-Type.')
            return

        if not content_type_header:
            DataAnalyzer._send_image_error(self, 400, 'Missing Content-Type header.')
            return

        try:
            mime_headers = (
                f'MIME-Version: 1.0\r\nContent-Type: {content_type_header}\r\n\r\n'
            ).encode('ascii')
        except UnicodeEncodeError:
            DataAnalyzer._send_image_error(self, 400, 'Invalid multipart Content-Type header.')
            return

        try:
            raw_body = self.rfile.read(content_length)
        except TimeoutError:
            self.close_connection = True
            DataAnalyzer._send_image_error(self, 408, 'Timed out while reading the image request.')
            return
        if len(raw_body) != content_length:
            self.close_connection = True
            DataAnalyzer._send_image_error(self, 400, 'Incomplete multipart image request.')
            return

        message = BytesParser(policy=default).parsebytes(mime_headers + raw_body)
        boundary = message.get_boundary()
        if (
            message.get_content_type() != 'multipart/form-data'
            or not message.is_multipart()
            or not boundary
            or len(boundary) > 70
            or any(ord(character) < 32 or ord(character) > 126 for character in boundary)
            or any(isinstance(defect, (CloseBoundaryNotFoundDefect, StartBoundaryNotFoundDefect))
                   for defect in message.defects)
        ):
            DataAnalyzer._send_image_error(self, 400, 'Malformed multipart image request.')
            return

        parts = list(message.iter_parts())
        if len(parts) != 1:
            DataAnalyzer._send_image_error(self, 400, 'Exactly one image file is required.')
            return

        part = parts[0]
        filename = part.get_filename()
        if (
            part.get_content_disposition() != 'form-data'
            or part.get_param('name', header='Content-Disposition') != 'image_file'
            or not filename
            or not part.get_content_type().lower().startswith('image/')
        ):
            DataAnalyzer._send_image_error(self, 400, 'No supported image file was provided.')
            return

        image_data = part.get_payload(decode=True)
        if not isinstance(image_data, bytes) or not image_data:
            DataAnalyzer._send_image_error(self, 400, 'No image data was provided.')
            return

        if len(image_data) > max_image_bytes:
            DataAnalyzer._send_image_error(self, 413, 'The image exceeds the 25 MiB size limit.')
            return

        file_size_kb = round(len(image_data) / 1024, 2)
        image_stream = io.BytesIO(image_data)
        try:
            with Image.open(image_stream) as img:
                file_type = img.format
                width, height = img.size
        except (UnidentifiedImageError, OSError, ValueError):
            DataAnalyzer._send_image_error(self, 400, 'Uploaded file is not a valid image.')
            return

        template_path = Path(__file__).resolve().parent / 'public' / 'image_result.html'
        if template_path.exists():
            html_template = template_path.read_text(encoding='utf-8')
            formatted_html = html_template.format(
                file_type=file_type,
                file_size=f'{file_size_kb} KB',
                dimensions=f'{width} x {height} px',
            )
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(formatted_html.encode('utf-8'))
        else:
            DataAnalyzer._send_image_error(self, 500, 'Image result template missing.')

    @staticmethod
    def _send_image_error(self, status_code, message):
        self.send_response(status_code)
        self.send_header('Content-type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(f'<h1>{status_code} {html.escape(message)}</h1>'.encode('utf-8'))
