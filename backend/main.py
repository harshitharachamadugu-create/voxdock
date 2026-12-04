import asyncio, json, os
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
import erp

MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-2.5-flash-native-audio-preview-09-2025")
SYSTEM = """You are VoxDock, a hands-free warehouse assistant for gloved operators.
Understand Hindi, Kannada, Tamil, Telugu, English and code-mixed speech; reply in the operator's language, briefly.
Flow: extract intent and entities (PO, material, quantity, bin, damaged cartons) -> call check_po / query_stock ->
call post_receipt or transfer_stock with confirmed=false to get a preview -> READ BACK the transaction and ask for
explicit consent -> only after a clear yes call the tool again with confirmed=true. Never post without a yes.
If a tool returns pending_supervisor_approval, tell the operator a supervisor must approve.
Use search_sop for procedure questions. Use log_exception for problems you cannot resolve. Never invent data."""

def _decl(fn):
    import inspect
    props, req = {}, []
    t = {int: "INTEGER", str: "STRING", bool: "BOOLEAN"}
    for n, p in inspect.signature(fn).parameters.items():
        props[n] = {"type": t[p.annotation]}
        if p.default is inspect._empty:
            req.append(n)
    return {"name": fn.__name__, "description": (fn.__doc__ or fn.__name__), "parameters": {"type": "OBJECT", "properties": props, "required": req}}

CONFIG = types.LiveConnectConfig(
    response_modalities=["AUDIO"],
    system_instruction=SYSTEM,
    tools=[{"function_declarations": [_decl(f) for f in erp.TOOLS.values()]}],
    input_audio_transcription=types.AudioTranscriptionConfig(),
    output_audio_transcription=types.AudioTranscriptionConfig(),
)

app = FastAPI(title="VoxDock")

@app.get("/api/state")
def get_state():
    return erp.state()

@app.post("/api/approve/{exception_id}")
def approve(exception_id: str):
    return erp.approve(exception_id)

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    client = genai.Client(
        vertexai=True,
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.getenv("GOOGLE_CLOUD_LOCATION", "asia-south1")
    )
    try:
        async with client.aio.live.connect(model=MODEL, config=CONFIG) as session:
            async def up():
                while True:
                    m = await ws.receive()
                    if m.get("type") == "websocket.disconnect":
                        return
                    if m.get("bytes"):
                        await session.send_realtime_input(audio=types.Blob(data=m["bytes"], mime_type="audio/pcm;rate=16000"))
                    elif m.get("text"):
                        await session.send_realtime_input(text=json.loads(m["text"])["text"])

            async def down():
                while True:
                    async for msg in session.receive():
                        if msg.data:
                            await ws.send_bytes(msg.data)
                        sc = msg.server_content
                        if sc:
                            if sc.input_transcription and sc.input_transcription.text:
                                await ws.send_json({"type": "user", "text": sc.input_transcription.text})
                            if sc.output_transcription and sc.output_transcription.text:
                                await ws.send_json({"type": "agent", "text": sc.output_transcription.text})
                            if sc.interrupted:
                                await ws.send_json({"type": "interrupted"})
                            if sc.turn_complete:
                                await ws.send_json({"type": "turn"})
                        if msg.tool_call:
                            resps = []
                            for fc in msg.tool_call.function_calls:
                                try:
                                    res = erp.TOOLS[fc.name](**(fc.args or {}))
                                except Exception as e:  # bad args etc. go back to the model
                                    res = {"status": "error", "reason": str(e)}
                                resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response=res))
                                await ws.send_json({"type": "tool", "name": fc.name, "args": fc.args, "result": res})
                            await session.send_tool_response(function_responses=resps)
                            await ws.send_json({"type": "state", "state": erp.state()})

            tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in tasks:
                t.cancel()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "text": str(e)})
        except Exception:
            pass

@app.get("/")
def index():
    return FileResponse("static/index.html")

app.mount("/static", StaticFiles(directory="static"), name="static")
