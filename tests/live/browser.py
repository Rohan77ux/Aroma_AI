"""Use generated speech as the audio input for a real browser on the local test stack."""

from playwright.sync_api import sync_playwright, TimeoutError
from pathlib import Path
import sys, secrets, uuid, json

root = Path(sys.argv[1])
with sync_playwright() as pw:
    browser = pw.chromium.launch(
        args=[
            "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream",
            "--use-file-for-fake-audio-capture=" + str(root / "voice.wav"),
        ]
    )
    ctx = browser.new_context(permissions=["microphone"])
    t = ctx.new_page()
    t.set_default_timeout(12000)
    events = []

    def frame(data):
        if isinstance(data, str):
            event = json.loads(data)
            events.append(event["type"])
            if event["type"] == "user_transcript":
                print("transcribed", event["text"][:90], flush=True)

    t.on("websocket", lambda ws: ws.on("framereceived", frame))
    t.on("pageerror", lambda exc: print("Browser exception", str(exc)[:90]))
    t.add_init_script("""window.audioCheck={samples:0,played:0,frames:0,loud:0};
    const send=WebSocket.prototype.send;
    WebSocket.prototype.send=function(data){
      if(data instanceof ArrayBuffer){
        window.audioCheck.frames++;
        if(new Int16Array(data).some(x=>Math.abs(x)>500))window.audioCheck.loud++;
      }
      return send.call(this,data)
    };const play=AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start=function(...a){
      if(this.buffer.getChannelData(0).some(n=>Math.abs(n)>.003)){
       window.audioCheck.samples+=this.buffer.length;
       this.addEventListener('ended',()=>window.audioCheck.played++);
      }
      return play.apply(this,a);
    }""")
    t.goto("http://localhost:3000")
    t.get_by_role("button", name="Sign up", exact=True).click()
    t.get_by_label("Email Address").fill(uuid.uuid4().hex + "@example.org")
    pwtest = secrets.token_hex(15)
    t.get_by_label("Password", exact=True).fill(pwtest)
    t.get_by_label("Confirm Password").fill(pwtest)
    t.get_by_role("button", name="Sign up", exact=True).click()
    box = t.get_by_label("Message", exact=True)
    box.wait_for()
    print("PASS browser signup", flush=True)
    ctx.clear_cookies(name="access_token")
    with t.expect_response("**/auth/refresh") as refresh:
        t.reload()
    box.wait_for()
    print("refresh with expired access", refresh.value.status, flush=True)
    ctx.set_offline(True)
    box.fill("This must remain a draft while offline")
    box.press("Enter")
    t.get_by_label("Dismiss").wait_for()
    t.wait_for_function(
        """document.querySelector('[aria-label="Message"]').value.startsWith("This must")"""
    )
    print(
        "offline warning and draft retained",
        box.input_value().startswith("This must"),
        flush=True,
    )
    ctx.set_offline(False)
    box.fill("")
    t.get_by_label("Dismiss").click()
    t.get_by_title("Voice input").click()
    try:
        t.wait_for_function(
            "window.audioCheck.played>0 && document.body.innerText.toLowerCase().includes('paris')",
            timeout=35000,
        )
        print("PASS voice reply contains Paris with audio", flush=True)
    except TimeoutError:
        print("FAIL voice reply or playback", flush=True)
        raise
    print(
        "events", events[:15], "playback", t.evaluate("window.audioCheck"), flush=True
    )
    if t.get_by_title("Stop voice session").is_visible():
        t.get_by_title("Stop voice session").click()
    t.get_by_title("Log out").click()
    t.get_by_label("Email Address").wait_for()
    print("PASS browser logout", flush=True)
    browser.close()
