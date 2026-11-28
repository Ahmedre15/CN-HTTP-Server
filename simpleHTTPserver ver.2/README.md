## Project Team

This project was developed as part of the CS3001 – Computer Networks course at FAST National University, Karachi.

| Team Member | Roll Number |
|---|---|
| Ahmed Affan | 24K-0786 |
| Heo Juseong | 22K-4576 |
# Local HTTP Data Analyzer and File Transfer

A local educational web server for the CS3001 Computer Networks project. It demonstrates HTTP GET and POST, local static-file serving, text and image analysis, request monitoring, and HTTP-based file upload and download.

## Requirements

- Python 3.10 or newer
- Pillow, for image metadata analysis

Install the project dependency from the project folder:

```powershell
python -m pip install -r requirements.txt
```

## Run in VS Code

1. Open the `simpleHTTPserver ver.2` folder in VS Code.
2. Open **Terminal → New Terminal**.
3. Start the HTTP server:

   ```powershell
   python main.py
   ```

4. Open the URL printed in the terminal (default: `http://127.0.0.1:8080/`).
5. Keep the terminal open while testing. Press **Ctrl+C** to stop the server.

If Windows blocks the default port, set another port in the same PowerShell terminal:

```powershell
$env:PORT = "8000"
python main.py
```

Then browse to `http://127.0.0.1:8000/`. Do not open `public/index.html` directly from File Explorer; `file://` access bypasses the Python HTTP server and its routes.

## Pages and routes

| URL | Method | Purpose |
|---|---|---|
| `/` | GET | Home page |
| `/about.html` | GET | Project overview |
| `/dashboard` or `/dashboard.html` | GET | In-memory request/status totals and average server processing time |
| `/submit.html` | GET | Text submission form |
| `/submit` | POST | Analyze text and return its result |
| `/image_submit.html` | GET | Image submission form |
| `/image-upload` | POST | Inspect uploaded image format, size, and dimensions |
| `/files` | GET | List previously uploaded files and show the upload form |
| `/upload` | POST | Upload a file into server storage |
| `/download?filename=<name>` | GET | Download one stored file |
| `/style.css` | GET | Shared page styling |
| `/favicon.ico` | GET | Browser tab icon |

## HTTP file transfer

The file-transfer page is available at `http://127.0.0.1:<port>/files` and from the home-page navigation. Choose a file and submit the form. The server streams the multipart body in bounded chunks and saves it in the project-root `uploads` directory. This directory is created automatically and uploaded files persist across server restarts.

Files up to 25 MiB (26,214,400 bytes) are accepted; empty files are allowed. Image-analysis uploads use the same image-payload limit. POST request bodies are capped at 25 MiB plus 64 KiB for multipart overhead. The server sanitizes submitted names, keeps files inside `uploads`, and chooses a numbered name (for example, `report (1).pdf`) rather than overwriting a duplicate. The page lists filenames and readable sizes. Download links use an HTTP GET route with attachment headers. Upload storage is not exposed as static website content.

## Manual tests

With the server running, check basic routes in PowerShell (replace `8080` with `8000` if using the fallback):

```powershell
Invoke-WebRequest http://127.0.0.1:8080/ -UseBasicParsing
Invoke-WebRequest http://127.0.0.1:8080/files -UseBasicParsing
Invoke-WebRequest http://127.0.0.1:8080/dashboard -UseBasicParsing
```

For file transfers, visit `/files` in the browser, upload a TXT file and a binary file, upload one of them again to test duplicate naming, then download each listed file. Compare the downloaded files with their originals. Also try an empty file and a missing download URL. Attempts to use directory separators in a download filename are rejected.

For a direct download test in PowerShell:

```powershell
Invoke-WebRequest "http://127.0.0.1:8080/download?filename=example.txt" -OutFile "$env:TEMP\example.txt"
```

## Current limitations

- The maximum HTTP file and image payload is 25 MiB (26,214,400 bytes); POST request bodies allow up to 64 KiB of multipart overhead beyond that.
- Files are stored on local disk without authentication; use this server only for local class demonstrations and do not expose it to untrusted networks.
- Duplicate files are preserved under numbered filenames. There are no delete or rename controls.
- Dashboard counters are in memory and reset when the server restarts. Average server processing time is measured before response headers are sent, not as full network transfer time.
- Image analysis requires Pillow. Uploaded images for analysis are inspected in memory and are not saved.
