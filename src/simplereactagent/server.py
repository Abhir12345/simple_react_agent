"""Web server: streams the PubMed agent's steps to the browser via Server-Sent Events.

Install:  pip install fastapi uvicorn
Run (from the src folder):  uvicorn simplereactagent.server:app --reload
Open:     http://127.0.0.1:8000
"""

import json
import os
import queue
import threading
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from simplereactagent.agent.agent import DEFAULT_MODEL, PubMedAgent

app = FastAPI(title="PubMed Research Agent")
INDEX_HTML = Path(__file__).parent / "web" / "index.html"


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class QueueDisplay:
    """Same four methods as ConsoleDisplay, but pushes events onto a queue."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def step(self, n):
        self.q.put(("step", {"n": n}))

    def text(self, chunk):
        self.q.put(("text", {"chunk": chunk}))

    def tool_call(self, name, args):
        self.q.put(("tool_call", {"name": name, "args": args}))

    def observation(self, output):
        self.q.put(("observation", {"output": output}))


def event_stream(question: str):
    q: queue.Queue = queue.Queue()

    def work():
        try:
            agent = PubMedAgent(
                model=os.environ.get("AGENT_MODEL", DEFAULT_MODEL), question=question
            )
            agent.run_agent(QueueDisplay(q))
            q.put(("done", {}))
        except Exception as exc:  # surface any failure to the UI
            q.put(("error", {"message": f"{type(exc).__name__}: {exc}"[:600]}))

    threading.Thread(target=work, daemon=True).start()

    while True:
        kind, data = q.get()
        yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"
        if kind in ("done", "error"):
            break


@app.get("/")
def index():
    return FileResponse(INDEX_HTML)


@app.post("/api/ask")
def ask(body: Ask):
    return StreamingResponse(
        event_stream(body.question.strip()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
