"""Scraping pipeline and REST API.

The pipeline (scrape_and_enrich) is shared by the REST API below and by the
Gradio UI in app.py, which mounts itself on this FastAPI app. Run the whole
thing with `python app.py`.
"""
import asyncio
import datetime
import os
import uuid
from typing import Callable, Dict, Optional

import httpx
import pandas as pd
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from enricher import WebsiteEnricher
from maps_scraper import GoogleMapsScraper

app = FastAPI(
    title="Google Maps Lead Scraper API 2.0",
    description="Google Maps Scraping & Website Contact Enrichment",
    version="2.1.0",
)

# Enable CORS for all frontends (React, Vue, Next.js, etc.)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory storage for jobs
jobs_db: Dict[str, dict] = {}
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports")
os.makedirs(DATA_DIR, exist_ok=True)

LEAD_COLUMNS = [
    "name", "category", "phone", "email", "website",
    "linkedin", "facebook", "instagram", "twitter",
    "rating", "review_count", "address", "maps_url",
]

# Each scrape runs its own Chromium; cap how many run at once to fit in memory.
MAX_CONCURRENT_SCRAPES = int(os.environ.get("MAX_CONCURRENT_SCRAPES", "2"))
_scrape_slots = asyncio.Semaphore(MAX_CONCURRENT_SCRAPES)

StatusCallback = Callable[[str, str], None]


class ScrapeRequest(BaseModel):
    query: str = Field(..., example="dentists in Austin TX")
    limit: int = Field(default=10, ge=1, le=120, example=10)
    headless: bool = Field(default=True, example=True)


async def enrich_lead_task(enricher: WebsiteEnricher, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, lead: dict) -> dict:
    website = lead.get("website", "")
    if not website or website == "N/A" or not website.startswith("http"):
        lead["email"] = ""
        lead["linkedin"] = ""
        lead["facebook"] = ""
        lead["instagram"] = ""
        lead["twitter"] = ""
        return lead

    async with semaphore:
        enriched = await enricher.enrich(client, website)
        emails = enriched.get("emails", [])
        lead["email"] = "\n".join(emails) if emails else ""
        lead["linkedin"] = enriched.get("linkedin", "")
        lead["facebook"] = enriched.get("facebook", "")
        lead["instagram"] = enriched.get("instagram", "")
        lead["twitter"] = enriched.get("twitter", "")
        return lead


async def scrape_and_enrich(
    query: str,
    limit: int,
    headless: bool = True,
    on_status: Optional[StatusCallback] = None,
) -> pd.DataFrame:
    """Scrapes Google Maps for `query`, enriches each website with emails and
    socials, and returns the leads as a DataFrame (empty if nothing was found).

    on_status(stage, message) receives progress updates along the way.
    """
    def report(stage: str, message: str) -> None:
        if on_status:
            on_status(stage, message)

    if _scrape_slots.locked():
        report("queued", "Waiting for another scrape to finish...")

    async with _scrape_slots:
        # Step 1: Google Maps scraping
        report("scraping_maps", f"Scraping Google Maps for '{query}'...")
        scraper = GoogleMapsScraper(headless=headless, max_results=limit)
        raw_leads = await scraper.scrape(
            query,
            on_progress=lambda done, total: report(
                "scraping_maps", f"Extracting business details ({done}/{total})..."
            ),
        )

    if not raw_leads:
        return pd.DataFrame(columns=LEAD_COLUMNS)

    # Step 2: website email & social enrichment
    report("enriching_websites", f"Extracted {len(raw_leads)} listings. Enriching websites for emails and socials...")
    enricher = WebsiteEnricher()
    semaphore = asyncio.Semaphore(5)
    done = 0

    async def enrich_one(client: httpx.AsyncClient, lead: dict) -> dict:
        nonlocal done
        result = await enrich_lead_task(enricher, client, semaphore, lead)
        done += 1
        report("enriching_websites", f"Enriching websites for emails and socials ({done}/{len(raw_leads)})...")
        return result

    async with httpx.AsyncClient(timeout=12.0, verify=False) as client:
        enriched_leads = await asyncio.gather(*(enrich_one(client, lead) for lead in raw_leads))

    df = pd.DataFrame(enriched_leads)
    existing_cols = [c for c in LEAD_COLUMNS if c in df.columns]
    remaining_cols = [c for c in df.columns if c not in existing_cols]
    return df[existing_cols + remaining_cols].fillna("")


def save_csv(df: pd.DataFrame, filename: str) -> str:
    """Writes df to the exports folder and returns the file's path."""
    path = os.path.join(DATA_DIR, filename)
    df.to_csv(path, index=False)
    return path


def count_emails(df: pd.DataFrame) -> int:
    return int((df["email"] != "").sum()) if "email" in df.columns else 0


async def run_scraper_background(job_id: str, query: str, limit: int, headless: bool):
    job = jobs_db[job_id]

    def on_status(stage: str, message: str) -> None:
        job["stage"] = stage
        job["message"] = message

    try:
        job["status"] = "running"
        df = await scrape_and_enrich(query, limit, headless, on_status)

        job["status"] = "completed"
        job["stage"] = "finished"
        job["completed_at"] = datetime.datetime.now().isoformat()
        if df.empty:
            job["message"] = "No leads found for query."
            job["leads"] = []
            return

        job["csv_file"] = save_csv(df, f"leads_{job_id}.csv")
        job["message"] = f"Successfully extracted and enriched {len(df)} leads."
        job["leads"] = df.to_dict(orient="records")
        job["total_leads"] = len(df)
        job["emails_found"] = count_emails(df)

    except Exception as e:
        job["status"] = "failed"
        job["stage"] = "error"
        job["message"] = f"Error: {str(e)}"
        job["completed_at"] = datetime.datetime.now().isoformat()


@app.post("/api/scrape", summary="Start a new scraping job")
async def start_scrape(req: ScrapeRequest, background_tasks: BackgroundTasks):
    job_id = str(uuid.uuid4())
    jobs_db[job_id] = {
        "job_id": job_id,
        "query": req.query,
        "limit": req.limit,
        "status": "pending",
        "stage": "queued",
        "message": "Job queued for processing...",
        "total_leads": 0,
        "emails_found": 0,
        "leads": [],
        "created_at": datetime.datetime.now().isoformat(),
        "completed_at": None,
        "csv_file": None,
    }
    background_tasks.add_task(run_scraper_background, job_id, req.query, req.limit, req.headless)
    return {
        "job_id": job_id,
        "status": "pending",
        "message": f"Scrape job started for '{req.query}' (limit: {req.limit})",
    }


@app.get("/api/jobs/{job_id}", summary="Check status & results of a job")
async def get_job_status(job_id: str):
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found")
    return jobs_db[job_id]


@app.get("/api/jobs/{job_id}/download", summary="Download CSV file for a job")
async def download_job_csv(job_id: str):
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found")
    job = jobs_db[job_id]
    if job["status"] != "completed" or not job.get("csv_file"):
        raise HTTPException(status_code=400, detail="Job is not completed yet or has no data")

    return FileResponse(
        path=job["csv_file"],
        media_type="text/csv",
        filename=f"leads_{job['query'].replace(' ', '_')}_{job_id[:8]}.csv",
    )


@app.get("/api/jobs", summary="List all scraping jobs")
async def list_jobs():
    return [
        {
            "job_id": j["job_id"],
            "query": j["query"],
            "limit": j["limit"],
            "status": j["status"],
            "stage": j["stage"],
            "total_leads": j["total_leads"],
            "emails_found": j["emails_found"],
            "created_at": j["created_at"],
            "completed_at": j["completed_at"],
        }
        for j in reversed(list(jobs_db.values()))
    ]
