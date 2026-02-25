import asyncio
import os
import shutil
import time
import uuid
from pathlib import Path

import asyncpg
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.converter import convert_accdb_to_sql

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/tmp/accdb2sql"))
MAX_FILE_SIZE = int(os.getenv("MAX_FILE_SIZE_MB", "500")) * 1024 * 1024
JOB_MAX_AGE_SECONDS = 3600

app = FastAPI(title="ACCDB to SQL Converter", version="1.0.0")

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

_jobs: dict[str, dict] = {}


class ExecuteRequest(BaseModel):
    job_id: str
    pg_url: str


async def _cleanup_old_jobs():
    """Remove expired jobs from memory."""
    while True:
        await asyncio.sleep(600)
        now = time.time()
        expired = [
            jid for jid, job in _jobs.items()
            if (now - job["created_at"]) > JOB_MAX_AGE_SECONDS
        ]
        for jid in expired:
            _jobs.pop(jid, None)


@app.on_event("startup")
async def startup():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    asyncio.create_task(_cleanup_old_jobs())


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/convert")
async def convert(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")

    if not file.filename.lower().endswith((".accdb", ".mdb")):
        raise HTTPException(
            status_code=400,
            detail="Invalid file type. Only .accdb and .mdb files are accepted.",
        )

    # Each request gets a unique directory so identical filenames never collide
    job_id = uuid.uuid4().hex
    job_dir = UPLOAD_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    accdb_path = job_dir / file.filename
    sql_filename = Path(file.filename).stem + ".sql"
    sql_path = job_dir / sql_filename

    try:
        size = 0
        with open(accdb_path, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File too large. Maximum size is {MAX_FILE_SIZE // (1024*1024)} MB.",
                    )
                f.write(chunk)

        meta = await convert_accdb_to_sql(str(accdb_path), str(sql_path))
        sql_content = sql_path.read_text(encoding="utf-8")

        _jobs[job_id] = {
            "sql_content": sql_content,
            "sql_filename": sql_filename,
            "created_at": time.time(),
        }

        return {
            "job_id": job_id,
            "original_file": file.filename,
            "sql_file": sql_filename,
            "tables": meta["tables"],
            "table_names": meta["table_names"],
            "total_rows": meta["total_rows"],
            "output_size_bytes": meta["output_size_bytes"],
        }

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=f"Conversion failed: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {e}")
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def _get_job(job_id: str) -> dict:
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found or expired.")
    return job


@app.get("/download/{job_id}")
async def download(job_id: str):
    job = _get_job(job_id)
    return Response(
        content=job["sql_content"],
        media_type="application/sql",
        headers={
            "Content-Disposition": f'attachment; filename="{job["sql_filename"]}"'
        },
    )


@app.post("/execute")
async def execute(req: ExecuteRequest):
    job = _get_job(req.job_id)

    try:
        conn = await asyncpg.connect(req.pg_url)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Could not connect to PostgreSQL: {e}",
        )

    try:
        result = await conn.execute(job["sql_content"])
        parts = result.strip().split("\n") if result else []
        return {"status": "ok", "statements_executed": len(parts)}
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"SQL execution error: {e}",
        )
    finally:
        await conn.close()
