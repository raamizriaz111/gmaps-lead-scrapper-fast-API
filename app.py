"""Gradio UI for the Google Maps Lead Scraper, served together with the REST API.

The UI is mounted at "/" on the FastAPI app from main.py, so one server gives
both the web interface and the /api/* endpoints the sales dashboard calls.

    python app.py            # http://localhost:7860  (UI)  and  /docs  (API)
"""
import asyncio
import datetime
import os
import re

import gradio as gr
import pandas as pd
import uvicorn

from main import DATA_DIR, LEAD_COLUMNS, app, count_emails, save_csv, scrape_and_enrich

MAX_LIMIT = 120
EMPTY_TABLE = pd.DataFrame(columns=LEAD_COLUMNS)


async def run_scrape(query: str, limit: float):
    """Streams (status, table, csv file) updates while a scrape runs."""
    query = (query or "").strip()
    if not query:
        raise gr.Error("Enter a search query, for example 'dentists in Austin TX'.")
    limit = max(1, min(MAX_LIMIT, int(limit or 10)))

    updates: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(
        scrape_and_enrich(query, limit, headless=True, on_status=lambda _stage, msg: updates.put_nowait(msg))
    )

    try:
        yield "⏳ Starting browser...", EMPTY_TABLE, None
        while not task.done():
            try:
                message = await asyncio.wait_for(updates.get(), timeout=1.0)
                yield f"⏳ {message}", gr.skip(), gr.skip()
            except asyncio.TimeoutError:
                continue

        try:
            df = task.result()
        except Exception as e:
            raise gr.Error(f"Scrape failed: {e}")

        if df.empty:
            yield f"No leads found for **{query}**. Try a broader search.", EMPTY_TABLE, None
            return

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", query).strip("_")[:50] or "leads"
        csv_path = save_csv(df, f"leads_{slug}_{stamp}.csv")

        table = df[[c for c in LEAD_COLUMNS if c in df.columns]]
        yield (
            f"✅ **{len(df)}** leads for **{query}** · **{count_emails(df)}** with email",
            table,
            csv_path,
        )
    finally:
        # The user closed the page or pressed Stop: don't leave Chromium running.
        if not task.done():
            task.cancel()


with gr.Blocks(title="Google Maps Lead Scraper") as demo:
    gr.Markdown(
        "# ⚡ Google Maps Lead Scraper\n"
        "Finds businesses on Google Maps, then visits each website for emails and social profiles. "
        "Expect about 5–10 seconds per lead. REST API docs: [/docs](/docs)."
    )

    with gr.Row(equal_height=True):
        query_in = gr.Textbox(
            label="Search query",
            placeholder="e.g. dentists in Austin TX",
            scale=4,
        )
        limit_in = gr.Slider(1, MAX_LIMIT, value=10, step=1, label="Max leads", scale=2)

    with gr.Row():
        run_btn = gr.Button("Start scraping", variant="primary")
        stop_btn = gr.Button("Stop", variant="stop")

    gr.Examples(
        examples=[["dentists in Austin TX", 5], ["coffee shops in Seattle", 10], ["plumbers in Manchester UK", 10]],
        inputs=[query_in, limit_in],
    )

    status_out = gr.Markdown()
    csv_out = gr.File(label="Download CSV")
    table_out = gr.Dataframe(
        value=EMPTY_TABLE,
        label="Leads",
        wrap=True,
        interactive=False,
    )

    run_event = gr.on(
        triggers=[run_btn.click, query_in.submit],
        fn=run_scrape,
        inputs=[query_in, limit_in],
        outputs=[status_out, table_out, csv_out],
        api_name="scrape",
    )
    stop_btn.click(fn=None, cancels=[run_event])

# Each run starts its own Chromium; keep only a couple running at once.
demo.queue(default_concurrency_limit=int(os.environ.get("MAX_CONCURRENT_SCRAPES", "2")))

# FastAPI routes (/api/*, /docs) were registered first, so they take precedence over "/".
app = gr.mount_gradio_app(app, demo, path="/", allowed_paths=[DATA_DIR])


if __name__ == "__main__":
    port = int(os.environ.get("PORT", os.environ.get("GRADIO_SERVER_PORT", "7860")))
    print(f"Starting server on http://localhost:{port}")
    uvicorn.run(app, host="0.0.0.0", port=port)
