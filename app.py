import re
from flask import Flask, Response, request
from playwright.sync_api import sync_playwright

app = Flask(__name__)

pw_instance = None
browser = None
page = None
screen_pages = ["Send '#PW start' to open Physics Wallah."]
current_page_idx = 0

def sms_reply(text):
    return Response(text, status=200, mimetype="text/plain; charset=utf-8")

def reset_browser():
    global pw_instance, browser, page
    try:
        if browser:
            browser.close()
        if pw_instance:
            pw_instance.stop()
    except Exception:
        pass
    pw_instance = None
    browser = None
    page = None

def init_browser():
    global pw_instance, browser, page
    if page is not None:
        try:
            if not page.is_closed():
                return
        except Exception:
            pass
    reset_browser()
    pw_instance = sync_playwright().start()
    browser = pw_instance.chromium.launch(
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--no-zygote",
            "--single-process",
            "--renderer-process-limit=1",
            "--disable-extensions",
            "--disable-background-networking",
            "--blink-settings=imagesEnabled=false",
        ],
    )
    context = browser.new_context(
        viewport={"width": 360, "height": 640},
        user_agent="Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    )
    # Block heavy images, fonts, and media to stay well under Render's 512MB RAM limit
    context.route(
        "**/*.{png,jpg,jpeg,gif,webp,svg,woff,woff2,ttf,mp4,mp3}",
        lambda route: route.abort(),
    )
    page = context.new_page()

def sanitize_for_lava(text):
    replacements = {
        "Ω": "ohm",
        "θ": "theta",
        "π": "pi",
        "√": "sqrt",
        "×": "x",
        "÷": "/",
        "≤": "<=",
        "≥": ">=",
        "≠": "!=",
        "°": " deg",
        "⁻": "^-",
        "⁰": "^0",
        "¹": "^1",
        "²": "^2",
        "³": "^3",
        "⁴": "^4",
        "⁵": "^5",
        "⁶": "^6",
        "⁷": "^7",
        "⁸": "^8",
        "⁹": "^9",
        "—": "-",
        "–": "-",
        "’": "'",
        "“": '"',
        "”": '"',
    }
    for bad, good in replacements.items():
        text = text.replace(bad, good)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

def build_pages(full_text, chunk_size=260):
    global screen_pages, current_page_idx
    clean = sanitize_for_lava(full_text)
    if not clean:
        clean = "[Blank screen - try #PW screen]"

    chunks = []
    while len(clean) > chunk_size:
        split_at = clean.rfind("\n", 0, chunk_size)
        if split_at == -1:
            split_at = clean.rfind(" ", 0, chunk_size)
        if split_at == -1:
            split_at = chunk_size
        chunks.append(clean[:split_at].strip())
        clean = clean[split_at:].strip()
    if clean:
        chunks.append(clean)

    total = len(chunks)
    if total > 1:
        screen_pages = [
            f"{chunk}\n\n(Pg {i+1}/{total}: #PW next)" for i, chunk in enumerate(chunks)
        ]
    else:
        screen_pages = chunks
    current_page_idx = 0
    return screen_pages[0]

def read_live_screen():
    global page
    page.wait_for_timeout(1500)

    extracted = page.evaluate(
        """() => {
        document.querySelectorAll('[data-pw-idx]').forEach(el => el.removeAttribute('data-pw-idx'));

        let idx = 1;
        let controls = [];

        const isVisible = (el) => {
            const rect = el.getBoundingClientRect();
            const style = window.getComputedStyle(el);
            return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
        };

        document.querySelectorAll('input:not([type="hidden"]), textarea').forEach(el => {
            if (isVisible(el)) {
                const ph = el.placeholder || el.name || 'text';
                controls.push(`[INPUT: ${ph}]\n-> #PW type <text>`);
            }
        });

        const clickables = document.querySelectorAll('button, a, [role="button"], [role="radio"], label');
        const seenLabels = new Set();

        clickables.forEach(el => {
            if (!isVisible(el)) return;
            let label = (el.innerText || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
            if (!label || label.length < 1 || label.length > 80) return;
            if (seenLabels.has(label)) return;
            seenLabels.add(label);

            el.setAttribute('data-pw-idx', String(idx));
            controls.push(`[${idx}] ${label}`);
            idx++;
        });

        let bodyLines = (document.body.innerText || '')
            .split('\\n')
            .map(l => l.trim())
            .filter(l => l.length > 2 && !seenLabels.has(l));

        let menuText = controls.slice(0, 20).join('\\n');
        let mainText = bodyLines.slice(0, 10).join('\\n');

        let parts = [];
        if (menuText) parts.push(menuText);
        if (mainText) parts.push(mainText);
        parts.push('Reply #PW <num>');

        return parts.join('\\n\\n');
    }"""
    )
    return build_pages(extracted)

@app.route("/", methods=["GET"])
def health():
    return sms_reply("PW SMS Server is running!")

@app.route("/sms", methods=["POST", "GET"])
def handle_sms():
    global page, current_page_idx, screen_pages

    raw_msg = (
        request.values.get("msg")
        or (request.get_json(silent=True) or {}).get("msg")
        or ""
    ).strip()

    cmd = re.sub(r"^#pw\s*", "", raw_msg, flags=re.IGNORECASE).strip()

    try:
        low = cmd.lower()

        if low == "next":
            if current_page_idx + 1 < len(screen_pages):
                current_page_idx += 1
            else:
                current_page_idx = 0
            return sms_reply(screen_pages[current_page_idx])

        if low not in ("", "start", "home", "back", "screen") and not low.startswith("type ") and not cmd.isdigit():
            return sms_reply(
                "Commands:\n"
                "#PW start (open PW)\n"
                "#PW <num> (click item)\n"
                "#PW type <text> (enter phone/OTP)\n"
                "#PW next (next page)\n"
                "#PW back (go back)"
            )

        init_browser()

        if low in ("", "start", "home"):
            page.goto("https://pw.live", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            login_btn = page.locator("button:has-text('Login'), a:has-text('Login')").first
            if login_btn.count() > 0 and login_btn.is_visible():
                login_btn.click()
            return sms_reply(read_live_screen())

        elif low == "back":
            page.go_back(wait_until="domcontentloaded", timeout=20000)
            return sms_reply(read_live_screen())

        elif low == "screen":
            return sms_reply(read_live_screen())

        elif low.startswith("type "):
            text_to_type = cmd[5:].strip()
            inputs = page.locator('input:not([type="hidden"]):visible, textarea:visible')
            count = inputs.count()
            if count == 0:
                return sms_reply("No input box on this screen. Send #PW screen")
            if count >= 4 and len(text_to_type) == count:
                for i in range(count):
                    inputs.nth(i).fill(text_to_type[i])
            else:
                inputs.first.fill(text_to_type)
            page.keyboard.press("Enter")
            return sms_reply(read_live_screen())

        elif cmd.isdigit():
            target = page.locator(f'[data-pw-idx="{cmd}"]')
            if target.count() == 0:
                return sms_reply(f"Option [{cmd}] not found. Send #PW screen")
            target.first.click(timeout=10000)
            return sms_reply(read_live_screen())

    except Exception as e:
        reset_browser()
        return sms_reply(f"PW Error (retrying ready): {str(e)[:90]}")
