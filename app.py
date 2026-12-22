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


def trigger_pw_login():
    global page
    # 1. Dismiss any blocking modal/popup if present
    for close_sel in ["[aria-label='Close']", "button:has-text('Close')", "button:has-text('Skip')"]:
        try:
            btn = page.locator(close_sel).first
            if btn.count() > 0 and btn.is_visible():
                btn.click(timeout=1500)
        except Exception:
            pass

    # 2. Try clicking visible login/get-started buttons and check if an input box opens
    direct_selectors = [
        "button:has-text('Login/Register')",
        "a:has-text('Login/Register')",
        "button:has-text('Get Started')",
        "a:has-text('Get Started')",
        "button:has-text('Login')",
        "a:has-text('Login')",
    ]
    for sel in direct_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                loc.click(timeout=5000)
                page.wait_for_timeout(2000)
                if page.locator('input:not([type="hidden"]):visible').count() > 0:
                    return True
        except Exception:
            continue

    # 3. Fallback: open mobile hamburger menu and click Login/Register
    try:
        menu_btn = page.locator("header button, nav button").first
        if menu_btn.count() > 0 and menu_btn.is_visible():
            menu_btn.click(timeout=3000)
            page.wait_for_timeout(1000)
            login_drawer = page.locator("text=/Login\\/Register|Login/i").first
            if login_drawer.count() > 0:
                login_drawer.click(timeout=4000)
                page.wait_for_timeout(2000)
                return True
    except Exception:
        pass

    return False


def read_live_screen():
    global page
    page.wait_for_timeout(1500)

    extracted = page.evaluate(
        """() => {
        document.querySelectorAll('[data-pw-idx]').forEach(el => el.removeAttribute('data-pw-idx'));

        // If a modal/dialog is open, scope controls strictly to that modal
        const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [aria-modal="true"]'))
            .filter(d => d.offsetWidth > 0 && d.offsetHeight > 0);
        const root = dialogs.length > 0 ? dialogs[dialogs.length - 1] : document;

        let idx = 1;
        let controls = [];

        const isActuallyClickable = (el) => {
            const rect = el.getBoundingClientRect();
            const style = window.getComputedStyle(el);
            if (rect.width <= 0 || rect.height <= 0) return false;
            if (style.visibility === 'hidden' || style.display === 'none' || style.opacity === '0') return false;
            // Ignore elements hidden off-screen in closed mobile drawers
            if (rect.right <= 0 || rect.left >= window.innerWidth) return false;
            return true;
        };

        root.querySelectorAll('input:not([type="hidden"]), textarea').forEach(el => {
            if (isActuallyClickable(el)) {
                const ph = el.placeholder || el.name || 'text';
                el.setAttribute('data-pw-idx', String(idx));
                controls.push(`[${idx}] INPUT(${ph}) -> #PW type ${idx} <val>`);
                idx++;
            }
        });

        const clickables = root.querySelectorAll('button, a, [role="button"], [role="radio"], label');
        const seenLabels = new Set();

        clickables.forEach(el => {
            if (!isActuallyClickable(el)) return;
            let label = (el.innerText || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
            if (!label || label.length < 1 || label.length > 80) return;
            if (seenLabels.has(label)) return;
            seenLabels.add(label);

            el.setAttribute('data-pw-idx', String(idx));
            controls.push(`[${idx}] ${label}`);
            idx++;
        });

        let bodyLines = (root.innerText || '')
            .split('\\n')
            .map(l => l.trim())
            .filter(l => l.length > 2 && !seenLabels.has(l));

        let menuText = controls.slice(0, 15).join('\\n');
        let mainText = bodyLines.slice(0, 8).join('\\n');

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

    # Handle both plain SMS ("#PW start") and RCS notification text ("Priti Jio: #PW start")
    match = re.search(r"#pw\b(.*)$", raw_msg, flags=re.IGNORECASE | re.DOTALL)
    if match:
        cmd = match.group(1).strip().splitlines()[0].strip() if match.group(1).strip() else ""
    else:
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
            page.goto("https://pw.live/study", wait_until="networkidle", timeout=45000)
            try:
                page.wait_for_selector("input, button", timeout=10000)
            except Exception:
                pass
            return sms_reply(read_live_screen())



        elif low == "back":
            page.go_back(wait_until="domcontentloaded", timeout=20000)
            return sms_reply(read_live_screen())

        elif low == "screen":
            return sms_reply(read_live_screen())

        elif low.startswith("type "):
            raw_type = cmd[5:].strip()
            parts = raw_type.split(" ", 1)
            if len(parts) == 2 and parts[0].isdigit():
                target_input = page.locator(f'[data-pw-idx="{parts[0]}"]')
                if target_input.count() == 0:
                    return sms_reply(f"Input [{parts[0]}] not found. Send #PW screen")
                target_input.first.fill(parts[1].strip())
            else:
                inputs = page.locator('input:not([type="hidden"]):visible, textarea:visible')
                count = inputs.count()
                if count == 0:
                    return sms_reply("No input box on this screen. Send #PW screen")
                if count >= 4 and len(raw_type) == count:
                    for i in range(count):
                        inputs.nth(i).fill(raw_type[i])
                else:
                    inputs.first.fill(raw_type)
            page.keyboard.press("Enter")
            return sms_reply(read_live_screen())

        elif cmd.isdigit():
            target = page.locator(f'[data-pw-idx="{cmd}"]').first
            if target.count() == 0:
                return sms_reply(f"Option [{cmd}] not found. Send #PW screen")
            try:
                target.scroll_into_view_if_needed(timeout=3000)
                target.click(timeout=5000)
            except Exception:
                # Fallback: trigger native DOM click if an overlay intercepts pointer events
                target.evaluate("el => el.click()")
            page.wait_for_timeout(2000)
            return sms_reply(read_live_screen())

    except Exception as e:
        reset_browser()
        return sms_reply(f"PW Error (retrying ready): {str(e)[:90]}")
