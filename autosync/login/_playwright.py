"""Automate the VNG / Zing login for one account with a real browser (Playwright),
so the game's localhost callback logs the client in without anyone typing.

Ported from the proven revlogin/login_auto.py prototype. The only change from the
prototype is that credentials (user/password) and the per-account profile directory
are passed in directly instead of being read from accounts.json -- the orchestrator
(login_account) already holds the account dict.

TWO MODES (choose per account):
  sso   : use a PERSISTENT browser profile per account. Log in by hand ONCE in that
          profile; afterwards VNG's SSO cookie usually lets the OAuth URL auto-complete
          with NO password and NO reCAPTCHA.
  fill  : auto-fill user+password each time and submit (reCAPTCHA v3 runs invisibly in
          the real browser). More robust to cookie expiry.

The game handoff is a background request to http://127.0.0.1:<port> (the callback the
game is listening on). The Zing flow often does not navigate the page, so detection is
deliberately lenient: give login a short window, detect what we can, then ALWAYS close
the browser -- never cry "failed" just because the handoff was not visible.
"""
from __future__ import annotations

import os
import time

# Zing account field is input#u ("Tai khoan"), password input#p, submit is a LINK
# (a#login-btn "Dang nhap"), not a <button>. These are confirmed against the live page.
SELECTORS = {
    "email": ["input[name=u]", "input[name=e]", "input[type=email]", "input#u",
              "input[type=text].form-control", "input[name=email]", "#email"],
    "pass": ["input[name=p]", "input[type=password]", "input#p", "input[name=password]", "#password"],
    "submit": ["#login-btn", "a#login-btn", "a.btn-primary", "button[type=submit]",
               "button:has-text('Login')"],
}
# Login is done when the browser reaches the callback / localhost handoff.
DONE_URL_HINTS = ["pc_default_callback", "127.0.0.1", "callback"]


def _emit(on_status, msg: str) -> None:
    print(msg)
    if on_status:
        try:
            on_status(msg)
        except Exception:
            pass


def _first_selector(page, kinds):
    for sel in kinds:
        try:
            el = page.query_selector(sel)
            if el:
                return el
        except Exception:
            pass
    return None


def login(url: str, user: str, password: str, profile_dir: str,
          mode: str = "fill", visibility: str = "hidden", on_status=None) -> bool:
    """Open the captured OAuth URL in a persistent per-account browser context, fill
    and submit the login form, wait briefly for the game handoff, then close the browser.

    Returns True once the login attempt completed and the browser was closed cleanly
    (matching the prototype, which never false-fails). Raises RuntimeError if Playwright
    is not installed.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError(
            "playwright not installed. Run: pip install playwright && playwright install chromium"
        ) from e

    os.makedirs(profile_dir, exist_ok=True)

    # visibility: show=visible | hidden=headed but off-screen (invisible, best reCAPTCHA)
    #             | headless=no window (lightest, reCAPTCHA may block)
    launch_kwargs: dict = {}
    if visibility == "headless":
        launch_kwargs["headless"] = True
    elif visibility == "hidden":
        launch_kwargs["headless"] = False
        launch_kwargs["args"] = ["--window-position=-32000,-32000", "--window-size=1280,900"]
    else:  # show
        launch_kwargs["headless"] = False

    with sync_playwright() as p:
        # persistent context = keeps VNG cookies per account (warms reCAPTCHA score + enables sso)
        ctx = p.chromium.launch_persistent_context(profile_dir, **launch_kwargs)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        # The game handoff is a background request to http://127.0.0.1:<port> (not a
        # navigation), so watch network requests, not just page.url.
        handoff = {"hit": False}

        def _on_req(req):
            try:
                if "127.0.0.1" in (req.url or "") or "localhost" in (req.url or ""):
                    handoff["hit"] = True
            except Exception:
                pass

        ctx.on("request", _on_req)
        _emit(on_status, f"[*] opening OAuth URL (mode={mode})...")
        page.goto(url, wait_until="domcontentloaded")

        if mode == "fill":
            time.sleep(1.5)
            email_el = _first_selector(page, SELECTORS["email"])
            pass_el = _first_selector(page, SELECTORS["pass"])
            if not email_el or not pass_el:
                _emit(on_status, "[!] could not find login fields -- the page layout may have changed.")
            else:
                email_el.fill(user or "")
                pass_el.fill(password or "")
                submit = _first_selector(page, SELECTORS["submit"])
                if submit:
                    submit.click()
                else:
                    page.keyboard.press("Enter")
                _emit(on_status, "[*] submitted; reCAPTCHA v3 scores this invisibly...")

        # Give login a short window to finish, detect what we can, then ALWAYS close the
        # browser -- and don't cry "failed" just because the handoff wasn't visible.
        _emit(on_status, "[*] completing login (up to 15s), then closing the browser...")
        ok = False
        for _ in range(15):
            cur = (page.url or "").lower()
            if handoff["hit"] or any(h in cur for h in DONE_URL_HINTS):
                ok = True
                break
            time.sleep(1.0)
        time.sleep(3)   # let the game pick up the session
        try:
            ctx.close()   # closes the off-screen/headless browser
        except Exception:
            pass
        if ok:
            _emit(on_status, "[OK] handoff seen; browser closed. The game should be at Start.")
        else:
            _emit(on_status, "[~] credentials submitted; no explicit handoff seen (normal for Zing).")
            _emit(on_status, "    Browser closed -- if the game shows Start, login worked. Press Start.")
    return True
