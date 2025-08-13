import os, uuid, pathlib
from typing import List, Optional, AsyncIterator
from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
import httpx

# ==== 环境变量 ====
DIFY_BASE = os.getenv("DIFY_BASE", "https://api.dify.ai/v1")
DIFY_KEY  = os.getenv("DIFY_KEY", "")
BASE_URL  = os.getenv("BASE_URL", "")
ALLOW_ORIGINS = [o.strip() for o in os.getenv("ALLOW_ORIGINS", "*").split(",")]

app = FastAPI(title="Dify Proxy")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = pathlib.Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

class FrontendFile(BaseModel):
    url: str
    type: Optional[str] = None
    name: Optional[str] = None
    size: Optional[int] = None

class ChatReq(BaseModel):
    text: str = ""
    conversation_id: Optional[str] = None
    user: str = "demo-user"
    files: Optional[List[FrontendFile]] = None

def auth_headers() -> dict:
    if not DIFY_KEY:
        raise RuntimeError("DIFY_KEY 未设置")
    return {"Authorization": f"Bearer {DIFY_KEY}", "Content-Type": "application/json"}

def files_to_dify(files: Optional[List[FrontendFile]]) -> Optional[list]:
    if not files:
        return None
    out = []
    for f in files:
        if (f.type or "").startswith("image/"):
            out.append({"type":"image","transfer_method":"remote_url","url":f.url})
    return out or None

@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    ext = pathlib.Path(file.filename).suffix
    safe = f"{uuid.uuid4().hex}{ext}"
    dest = UPLOAD_DIR / safe
    content = await file.read()
    dest.write_bytes(content)
    return {"url": f"{BASE_URL}/uploads/{safe}", "type": file.content_type, "name": file.filename, "size": len(content)}

@app.post("/api/chat")
async def chat(req: ChatReq):
    payload = {
        "inputs": {},
        "query": req.text or "",
        "response_mode": "blocking",
        "conversation_id": req.conversation_id,
        "user": req.user,
    }
    f = files_to_dify(req.files)
    if f: payload["files"] = f

    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(f"{DIFY_BASE}/chat-messages", headers=auth_headers(), json=payload)
    if r.status_code >= 400:
        try:
            return JSONResponse(content=r.json(), status_code=r.status_code)
        except Exception:
            return JSONResponse(content={"error": r.text}, status_code=r.status_code)

    data = r.json()
    return {"reply": data.get("answer", ""), "conversation_id": data.get("conversation_id")}

@app.post("/api/chat/stream")
async def chat_stream(req: ChatReq):
    payload = {
        "inputs": {},
        "query": req.text or "",
        "response_mode": "streaming",
        "conversation_id": req.conversation_id,
        "user": req.user,
        "files": files_to_dify(req.files),
    }
    async def event_source() -> AsyncIterator[bytes]:
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{DIFY_BASE}/chat-messages", headers=auth_headers(), json=payload) as r:
                async for chunk in r.aiter_bytes():
                    yield chunk
    return StreamingResponse(event_source(), media_type="text/event-stream; charset=utf-8")
