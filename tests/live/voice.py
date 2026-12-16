"""Test interruption using synthetic 16 kHz speech and a real connection."""

import asyncio, json, wave, httpx
from websockets.asyncio.client import connect
from journey import account, new, root


async def run():
    c, _, _ = account(None)
    with wave.open(str(root / "question.wav")) as wav:
        assert wav.getframerate() == 16000 and wav.getnchannels() == 1
        audio = wav.readframes(160000)
    async with connect(
        "ws://127.0.0.1:8000/ws/voice?session_id=" + new(),
        origin="http://localhost:3000",
        additional_headers={"Cookie": "access_token=" + c.cookies["access_token"]},
    ) as ws:
        assert json.loads(await ws.recv())["type"] == "ready"

        async def speak():
            data = audio + bytes(32000)
            for i in range(0, len(data), 3200):
                await ws.send(data[i : i + 3200])
                await asyncio.sleep(0.1)

        await speak()
        cancelled = answer = played = False
        async with asyncio.timeout(35):
            async for packet in ws:
                if isinstance(packet, bytes):
                    played = cancelled and any(packet)
                else:
                    event = json.loads(packet)
                    kind = event["type"]
                    if kind not in ["llm_token", "status"]:
                        print(kind, flush=True)
                    if kind == "user_transcript" and not cancelled:
                        await ws.send(json.dumps({"type": "cancel_turn"}))
                    if kind == "turn_cancelled" and not cancelled:
                        cancelled = True
                        await asyncio.sleep(0.5)
                        await speak()
                    if kind == "agent_done":
                        answer = "paris" in event["text"].lower()
                if answer and played and cancelled:
                    print("PASS interruption and second spoken answer")
                    break
        assert answer and played
        refresh = c.cookies["refresh_token"]

        async def rotate():
            async with httpx.AsyncClient(cookies={"refresh_token": refresh}) as client:
                return (
                    await client.post("http://127.0.0.1:8000/auth/refresh")
                ).status_code

        assert sorted(await asyncio.gather(rotate(), rotate())) == [200, 401]
        print("PASS concurrent refresh", flush=True)
        assert c.post("/auth/logout").is_success
        async with asyncio.timeout(22):
            while ws.close_code is None:
                try:
                    await ws.recv()
                except Exception:
                    break
        print("Logout during voice", ws.close_code)
        assert ws.close_code == 1008


asyncio.run(run())
