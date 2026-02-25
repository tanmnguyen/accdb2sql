# ACCDB to SQL Converter

A web application that converts Microsoft Access database files (`.accdb`, `.mdb`) into SQL files (`.sql`) with CREATE TABLE and INSERT statements.

Built with FastAPI and mdbtools. Packaged in Docker for cloud deployment.

## Features

- Upload `.accdb` or `.mdb` files via drag-and-drop or file picker
- Generates standard PostgreSQL-dialect SQL (CREATE TABLE + INSERT statements)
- Handles concurrent requests safely (each upload gets a unique working directory)
- Files with identical names can be processed simultaneously without conflicts
- Automatic cleanup after download
- 4 Uvicorn workers for parallel request handling

## Quick Start (Docker)

```bash
docker compose up --build -d
```

The app will be available at **http://localhost:8000**.

## Deployment

### Option 1: Any Docker Host (EC2, DigitalOcean, etc.)

```bash
# SSH into your server, clone the repo, then:
docker compose up --build -d
```

### Option 2: AWS ECS / Google Cloud Run / Azure Container Apps

Build and push the image to a container registry:

```bash
# Build the image
docker build -t accdb2sql .

# Tag for your registry (example: Docker Hub)
docker tag accdb2sql yourusername/accdb2sql:latest

# Push
docker push yourusername/accdb2sql:latest
```

Then create a service in your cloud provider pointing to the image, exposing port **8000**.

### Option 3: fly.io (quick deploy)

```bash
# Install flyctl, then:
fly launch --image accdb2sql --internal-port 8000
fly deploy
```

## Configuration

Environment variables (set in `docker-compose.yml` or your cloud provider):

| Variable | Default | Description |
|---|---|---|
| `UPLOAD_DIR` | `/tmp/accdb2sql` | Temp directory for file processing |
| `MAX_FILE_SIZE_MB` | `500` | Maximum upload file size in MB |

## API

### `POST /convert`

Upload a `.accdb` or `.mdb` file as multipart form data.

```bash
curl -F "file=@database.accdb" http://localhost:8000/convert
```

Response:

```json
{
  "job_id": "abc123...",
  "original_file": "database.accdb",
  "sql_file": "database.sql",
  "tables": 5,
  "table_names": ["Users", "Orders", "Products", "Categories", "Settings"],
  "total_rows": 1234,
  "output_size_bytes": 56789
}
```

### `GET /download/{job_id}`

Download the generated SQL file. The file is deleted from the server after download.

### `GET /health`

Health check endpoint. Returns `{"status": "ok"}`.

## Local Development (without Docker)

Requires `mdbtools` installed on your system:

```bash
# macOS
brew install mdbtools

# Ubuntu/Debian
sudo apt-get install mdbtools
```

Then:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Project Structure

```
accdb2sql/
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI application and routes
│   ├── converter.py     # mdbtools wrapper and SQL generation
│   └── templates/
│       └── index.html   # Upload UI
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── README.md
```
