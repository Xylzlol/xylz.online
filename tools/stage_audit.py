"""Visual audit captures for the site served on localhost: headless Chrome over CDP, like the project's own tools.
Usage: audit.py <outdir> <mode> [base]
  mode: static | fields | mobile | load | all
"""
import shutil, base64, json, pathlib, subprocess, sys, tempfile, time, urllib.request
import websocket
from PIL import Image
import io

out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
mode = sys.argv[2] if len(sys.argv) > 2 else "all"
base = sys.argv[3] if len(sys.argv) > 3 else "http://localhost:8765/"
chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
profile = pathlib.Path(tempfile.mkdtemp(prefix="site-audit-"))
proc = subprocess.Popen([chrome, "--headless=new", "--hide-scrollbars", "--no-first-run",
                         "--remote-allow-origins=*", "--remote-debugging-port=0",
                         f"--user-data-dir={profile}", "about:blank"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
try:
    pf = profile / "DevToolsActivePort"
    for _ in range(100):
        if pf.exists() and pf.read_text().strip():
            break
        time.sleep(0.1)
    port = pf.read_text().splitlines()[0]
    tgt = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if t["type"] == "page")
    ws = websocket.create_connection(tgt["webSocketDebuggerUrl"], timeout=60)
    n = 0
    EXC = []
    WORKERS = []

    def call(m, p=None):
        global n
        n += 1
        i = n
        ws.send(json.dumps({"id": i, "method": m, "params": p or {}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("method") == "Target.attachedToTarget":
                # a worker (or a worker's worker): listen for its exceptions too
                s = msg["params"]["sessionId"]
                WORKERS.append(msg["params"]["targetInfo"].get("url", "").split("/")[-1].split("?")[0])
                for mm, pp in (("Runtime.enable", {}), ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})):
                    n += 1
                    ws.send(json.dumps({"id": n, "method": mm, "params": pp, "sessionId": s}))
            if msg.get("method") == "Runtime.exceptionThrown":
                d = msg["params"]["exceptionDetails"]
                EXC.append(((d.get("exception") or {}).get("description") or d.get("text", ""))[:300])
            if msg.get("method") == "Runtime.consoleAPICalled" and msg["params"]["type"] in ("error", "assert"):
                EXC.append("console: " + " ".join(str(a.get("value", a.get("description", ""))) for a in msg["params"]["args"])[:300])
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def js(e):
        return call("Runtime.evaluate", {"expression": e, "returnByValue": True, "awaitPromise": True})["result"].get("value")

    def move(x, y):
        call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "pointerType": "mouse"})

    def glide(x0, y0, x1, y1, steps=14, dt=0.016):
        for k in range(1, steps + 1):
            t = k / steps
            move(round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t))
            time.sleep(dt)

    def png():
        return base64.b64decode(call("Page.captureScreenshot", {"format": "png"})["data"])

    def shot(name):
        (out / f"{name}.png").write_bytes(png())

    def view(w, h, mobile=False):
        call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": mobile})
        call("Emulation.setTouchEmulationEnabled", {"enabled": bool(mobile), "maxTouchPoints": 5 if mobile else 1})

    def go(hash_="", wait=1.8):
        call("Page.navigate", {"url": "about:blank"})
        time.sleep(0.2)
        call("Page.navigate", {"url": base + hash_})
        time.sleep(wait)

    call("Page.enable")
    call("Runtime.enable")
    call("Network.enable")
    call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "no-preference"}]})
    report = {}

    GEOM = """(() => { const r = (s) => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
      return { field: document.documentElement.dataset.field, cls: document.documentElement.className, vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight,
        name: r('.name'), caption: r('.caption'), targets: r('.targets'), note: r('.list-note'), say: r('.lock-say'), lock: r('.lock'), cur: r('.target.current'), curName: r('.target.current .t-name') }; })()"""

    FIT = """(() => {
      const R = (e) => e.getBoundingClientRect();
      const name = R(document.querySelector('.name'));
      const note = R(document.querySelector('.list-note > *') || document.querySelector('.list-note'));
      const tg = [...document.querySelectorAll('.targets .target')].map(R);
      const fold = Math.round(Math.max(...tg.map((r) => r.bottom)) - innerHeight);
      const say = R(document.querySelector('.lock-say'));
      const sayShown = getComputedStyle(document.querySelector('.lock-say')).display !== 'none';
      // the text of the locked target, word by word
      const cur = document.querySelector('.target.current');
      let over = 0;
      if (cur && sayShown) {
        const w = document.createTreeWalker(cur, NodeFilter.SHOW_TEXT);
        const rg = document.createRange();
        for (let n = w.nextNode(); n; n = w.nextNode()) {
          if (!n.data.trim() || n.parentElement.closest('.t-open')) continue;
          rg.selectNodeContents(n);
          for (const r of rg.getClientRects()) {
            const ox = Math.min(r.right, say.right) - Math.max(r.left, say.left);
            const oy = Math.min(r.bottom, say.bottom) - Math.max(r.top, say.top);
            if (ox > 0 && oy > 0) over = Math.max(over, Math.round(ox * oy));
          }
        }
      }
      // the l is the only letter that reaches the top of the name's box: it starts 0.618 of the width in
      const lLeft = name.left + name.width * 0.618;
      const noteHitsL = note.right > lLeft - 4 && note.bottom > name.top - 4 && note.left < name.left + name.width * 0.72;
      return { vw: innerWidth, vh: innerHeight, nameW: Math.round(name.width), nameTop: Math.round(name.top), noteBottom: Math.round(note.bottom), noteRight: Math.round(note.right), lLeft: Math.round(lLeft),
        noteHitsL, belowFold: fold, sayOverText: over, sw: document.documentElement.scrollWidth, touch: document.documentElement.classList.contains('touch-ui') };
    })()"""

    if mode == "errors":
        # the page and every worker: load, stir the name, settle on each destination (four pours),
        # scroll down and back, then on a phone; any exception or console error is listed
        import math
        call("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
        view(1440, 900)
        go(wait=2.5)
        for k in range(120):
            move(round(200 + 900 * (0.5 + 0.5 * math.sin(k / 9))), round(260 + 160 * math.sin(k / 13)))
            time.sleep(0.016)
        fields = []
        for key in ["immunefi", "work", "x", "github"]:
            c = js(f"(() => {{ const b = document.querySelector('[data-key={key}]').getBoundingClientRect(); return [Math.round(b.left + b.width/2), Math.round(b.top + b.height/2)]; }})()")
            glide(700, 400, c[0], c[1])
            time.sleep(1.8)
            fields.append(js("document.documentElement.dataset.field"))
        gaze = js("[document.documentElement.classList.contains('gazing'), document.querySelector('.tracker > .gaze-say .xy').textContent]")
        for dy in [300] * 8 + [-300] * 8:
            call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 700, "y": 450, "deltaX": 0, "deltaY": dy})
            time.sleep(0.12)
        time.sleep(1.0)
        view(390, 844, mobile=True)
        go(wait=2.5)
        js("scrollTo(0, 900)")
        time.sleep(1.0)
        view(1440, 900)
        print("workers seen:", sorted(set(WORKERS)))
        print("fields after settling on immunefi, work, x, github:", fields)
        print("gaze after pointer input [gazing, readout]:", gaze)
        report = {}

    if mode == "seq":
        # every frame of a plain load, recorded in the page: what is on screen in which order
        src = """(() => { const log = []; window.__seq = log; const t0 = performance.now();
          const tick = () => { const d = document, r = d.documentElement; if (d.body) {
            const q = (s) => d.querySelector(s); const vis = (e) => { if (!e) return 0; const c = getComputedStyle(e); const b = e.getBoundingClientRect(); return c.display !== 'none' && c.visibility !== 'hidden' && +c.opacity > 0 && b.width > 2 && b.height > 2 ? 1 : 0; };
            const lk = q('.lock'), cap = q('.caption'), nt = q('.name-text'), nd = q('.name-dots'), gn = q('.gaze-node.now'), nm = q('.name');
            const lb = lk ? lk.getBoundingClientRect() : null;
            log.push([Math.round(performance.now() - t0), r.className, cap ? Math.round(cap.getBoundingClientRect().top) : -1, nm ? Math.round(nm.getBoundingClientRect().height) : -1,
              nt && getComputedStyle(nt).clipPath === 'none' ? 1 : 0, vis(nd), lb && +getComputedStyle(lk).opacity > 0 ? [Math.round(lb.left), Math.round(lb.top), Math.round(lb.width)] : null,
              gn && +getComputedStyle(gn).opacity > 0 ? [Math.round(gn.getBoundingClientRect().left), Math.round(gn.getBoundingClientRect().top)] : null]); }
            if (performance.now() - t0 < 2500) requestAnimationFrame(tick); };
          requestAnimationFrame(tick); })();"""
        ident = call("Page.addScriptToEvaluateOnNewDocument", {"source": src})["identifier"]
        for (w, h) in [(1440, 900), (1024, 768)]:
            view(w, h)
            go(wait=3.0)
            log = js("window.__seq")
            last = None
            print(f"--- {w}x{h}: {len(log)} frames. t, classes, captionTop, nameH, textShown, dotsShown, lock[x,y,w], gazeNode[x,y]")
            for row in log:
                key = json.dumps(row[1:])
                if key != last:
                    print("  ", row)
                    last = key
        call("Page.removeScriptToEvaluateOnNewDocument", {"identifier": ident})
        report = {}

    if mode == "fit":
        sizes = [(1920, 950, 0), (1536, 730, 0), (1440, 900, 0), (1440, 560, 0), (1366, 650, 0), (1280, 720, 0), (1280, 600, 0), (1100, 700, 0), (1024, 768, 0), (1024, 600, 0),
                 (900, 700, 0), (861, 700, 0), (800, 600, 0), (640, 700, 0), (500, 800, 0),
                 (844, 390, 1), (740, 360, 1), (700, 1000, 1), (430, 932, 1), (390, 844, 1), (375, 667, 1), (360, 740, 1), (360, 640, 1), (320, 640, 1), (320, 568, 1)]
        for (w, h, m) in sizes:
            view(w, h, mobile=bool(m))
            go(wait=1.2)
            report[f"{w}x{h}{'t' if m else ''}"] = js(FIT)
        view(1440, 900)
        for k, v in report.items():
            print(f"{k:>11}  nameW {v['nameW']:>4}  nameTop {v['nameTop']:>3}  noteBottom {v['noteBottom']:>3}  noteHitsL {str(v['noteHitsL']):>5}  belowFold {v['belowFold']:>4}  sayOverText {v['sayOverText']:>5}  hscroll {v['sw'] - v['vw']}")
        report = {}

    if mode in ("static", "all"):
        for (w, h) in [(1440, 900), (1920, 1080), (1280, 720), (1024, 768), (900, 700)]:
            view(w, h)
            go()
            shot(f"d{w}-top")
            report[f"d{w}-top"] = js(GEOM)
        view(1440, 900)
        go()
        y = js("Math.round(document.querySelector('#public-work').getBoundingClientRect().top + scrollY - 40)")
        js(f"scrollTo(0,{y})")
        time.sleep(0.9)
        shot("d1440-work")
        js("scrollTo(0, document.documentElement.scrollHeight)")
        time.sleep(0.9)
        shot("d1440-end")

    if mode in ("fields", "all"):
        view(1440, 900)
        for key in ["immunefi", "work", "x"]:
            go()
            c = js(f"(() => {{ const b = document.querySelector('[data-key={key}]').getBoundingClientRect(); return [Math.round(b.left + b.width/2), Math.round(b.top + b.height/2)]; }})()")
            glide(700, 300, c[0], c[1])
            time.sleep(2.2)
            shot(f"d1440-field-{key}")
            report[f"field-{key}"] = js(GEOM)

    if mode in ("mobile", "all"):
        for (name, w, h) in [("m390", 390, 844), ("m320", 320, 640), ("m844x390", 844, 390), ("t700", 700, 1000)]:
            view(w, h, mobile=True)
            go()
            shot(f"{name}-top")
            report[f"{name}-top"] = js(GEOM)
            if name == "m390":
                y = js("Math.round(document.querySelector('#public-work').getBoundingClientRect().top + scrollY - 20)")
                js(f"scrollTo(0,{y})")
                time.sleep(0.9)
                shot("m390-work")
                js("scrollTo(0, document.documentElement.scrollHeight)")
                time.sleep(0.9)
                shot("m390-end")
        view(1440, 900)

    if mode in ("load", "all"):
        # a cold load on a throttled main thread and network: what shows, frame by frame
        view(1440, 900)
        call("Network.setCacheDisabled", {"cacheDisabled": True})
        call("Emulation.setCPUThrottlingRate", {"rate": 4})
        call("Network.emulateNetworkConditions", {"offline": False, "latency": 60, "downloadThroughput": 500000, "uploadThroughput": 250000})
        call("Page.navigate", {"url": "about:blank"})
        time.sleep(0.3)
        t0 = time.time()
        call("Page.navigate", {"url": base})
        frames = []
        while time.time() - t0 < 3.6:
            t = time.time() - t0
            try:
                data = png()
                st = js("document.documentElement.className + ' | ' + (document.querySelector('.lock') ? document.querySelector('.lock').getBoundingClientRect().left|0 : '')")
            except RuntimeError:
                time.sleep(0.02)
                continue
            frames.append((int(t * 1000), data, st))
        call("Emulation.setCPUThrottlingRate", {"rate": 1})
        call("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
        call("Network.setCacheDisabled", {"cacheDisabled": False})
        # keep the frames where the picture changed
        keep = []
        last = None
        for (t, data, st) in frames:
            im = Image.open(io.BytesIO(data)).convert("RGB")
            small = im.resize((180, 112))
            sig = small.tobytes()
            if last is None or sum(abs(a - b) for a, b in zip(sig[::7], last[::7])) > 2500:
                keep.append((t, im, st))
                last = sig
        report["load-frames"] = [(t, st) for (t, _, st) in frames]
        report["load-kept"] = [(t, st) for (t, _, st) in keep]
        keep = keep[:12]
        tw, th = 720, 450
        cols = 3
        rows = (len(keep) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * tw, rows * th), (40, 40, 40))
        for i, (t, im, st) in enumerate(keep):
            sheet.paste(im.resize((tw - 4, th - 4)), ((i % cols) * tw + 2, (i // cols) * th + 2))
            im.save(out / f"load-{i:02d}-{t:04d}ms.png")
        sheet.save(out / "load-sheet.png")

    (out / f"report-{mode}.json").write_text(json.dumps(report, indent=1), newline="\n")
    print(json.dumps(report, indent=1))
    print("EXCEPTIONS", EXC)
finally:
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except Exception:
        pass
    shutil.rmtree(profile, ignore_errors=True)
