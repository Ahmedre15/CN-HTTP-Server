from http.server import ThreadingHTTPServer
from server import HOST, PORT, UPLOAD_DIR, SimpleHTTPRequestHandler


def run_server():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    server_address = (HOST, PORT)
    try:
        httpd = ThreadingHTTPServer(server_address, SimpleHTTPRequestHandler)
    except OSError as exc:
        print(f"Unable to start server on http://{HOST}:{PORT}: {exc}")
        print('In PowerShell, try: $env:PORT = "8000"; python main.py')
        raise

    print(f"HTTP server is running at http://{HOST}:{PORT} ...")
    print(f"Uploaded files are stored in: {UPLOAD_DIR}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down the HTTP server.')
    finally:
        httpd.server_close()


if __name__ == '__main__':
    run_server()