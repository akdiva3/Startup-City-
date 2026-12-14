#!/usr/bin/env python3
"""Startup City tester: open a public website with a headless browser, collect
observations + screenshots, and ask Claude to write the agents' report.

Usage:
  python tester.py https://example.com --skip-verify        # your own site, local test
  python tester.py https://example.com --verify-token abc123  # require ownership proof
  python tester.py --ask "Pricing page pe kyun ruke?" --agent Riya   # answer from saved report
"""
import argparse, base64, ipaddress, json, os, re, socket, sys, urllib.request
from pathlib import Path
from urllib.parse import urlparse, urljoin, urldefrag

MODEL = "claude-sonnet-5-5"
HERE = Path(__file__).parent
CTA = re.compile(r"start|sign ?up|get started|try|demo|book|join|learn more", re.I)
ROSTER = "Riya (customer), Dev (QA tester), Meera (marketer), Arjun (sales), Eco (sustainability), Zoya (planner)"

JS_COLLECT = r"""() => {
 const t = s => (s || '').replace(/\s+/g, ' ').trim();
 const txt = q => [...document.querySelectorAll(q)].map(e => t(e.innerText)).filter(Boolean);
 return {
  title: document.title,
  metaDescription: (document.querySelector('meta[name=description]') || {}).content || '',
  h1: txt('h1').slice(0, 5), h2: txt('h2').slice(0, 12),
  buttons: txt('button,[role=button]').slice(0, 25),
  links: [...document.querySelectorAll('a[href]')].slice(0, 200).map(a => ({text: t(a.innerText).slice(0, 60), href: a.href})),
  inputs: [...document.querySelectorAll('input,select,textarea')].slice(0, 25).map(i => ({
    type: i.type || i.tagName, name: i.name || i.id || '', placeholder: i.placeholder || '',
    label: (i.labels && i.labels[0]) ? t(i.labels[0].innerText) : ''})),
  images: document.images.length, imagesWithoutAlt: [...document.images].filter(i => !i.alt).length,
  viewportMeta: !!document.querySelector('meta[name=viewport]'),
  horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
  text: t(document.body.innerText).slice(0, 3500)
 };
}"""
JS_TIMING = """() => { const n = performance.getEntriesByType('navigation')[0];
 return n ? {domContentLoadedMs: Math.round(n.domContentLoadedEventEnd), loadMs: Math.round(n.loadEventEnd)} : {}; }"""


def is_public_host(host):
    """Block localhost / private / link-local targets (SSRF guard)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False
    return True


def check_url(url):
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        sys.exit("URL must start with http:// or https://")
    if not is_public_host(p.hostname):
        sys.exit("Blocked: host is not a public address.")


def verify_ownership(url, token):
    """Owner proves control: meta tag or /.well-known/startup-city.txt containing the token."""
    base = "{0.scheme}://{0.netloc}".format(urlparse(url))
    def get(u):
        try:
            with urllib.request.urlopen(u, timeout=8) as r:
                return r.read(200_000).decode("utf-8", "ignore")
        except Exception:
            return ""
    html = get(base + "/")
    if re.search(r'name=["\']startup-city-verify["\'][^>]*content=["\']%s["\']' % re.escape(token), html):
        return True
    return token in get(base + "/.well-known/startup-city.txt")


def shot(page, path):
    data = page.screenshot(type="jpeg", quality=60)
    Path(path).write_bytes(data)
    return data


def observe(url, out):
    from playwright.sync_api import sync_playwright
    obs, images, blocked = {"url": url, "console_errors": [], "failed_requests": []}, [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})

        def guard(route):
            u = route.request.url
            if u.startswith(("data:", "blob:")) or is_public_host(urlparse(u).hostname or ""):
                route.continue_()
            else:
                blocked.append(u); route.abort()
        ctx.route("**/*", guard)

        page = ctx.new_page()
        page.on("console", lambda m: m.type == "error" and obs["console_errors"].append(m.text[:200]))
        page.on("pageerror", lambda e: obs["console_errors"].append(str(e)[:200]))
        page.on("response", lambda r: r.status >= 400 and obs["failed_requests"].append(f"{r.status} {r.url[:150]}"))

        page.goto(url, wait_until="load", timeout=20000)
        obs["desktop"] = page.evaluate(JS_COLLECT)
        obs["timing"] = page.evaluate(JS_TIMING)
        images.append(("desktop", shot(page, out / "desktop.jpg")))

        # broken internal links (max 8, GET only, no form submits)
        host, seen, broken = urlparse(url).netloc, set(), []
        for ln in obs["desktop"]["links"]:
            href = urldefrag(urljoin(url, ln["href"]))[0]
            if urlparse(href).netloc == host and href not in seen and len(seen) < 8:
                seen.add(href)
                if not is_public_host(urlparse(href).hostname or ""):
                    continue
                try:
                    st = ctx.request.get(href, timeout=8000).status
                    if st >= 400:
                        broken.append(f"{st} {href}")
                except Exception as e:
                    broken.append(f"error {href} ({type(e).__name__})")
        obs["broken_links"] = broken

        # first call-to-action LINK only (never click buttons: they may submit forms)
        link = page.get_by_role("link", name=CTA).first
        if link.count():
            label = (link.inner_text() or "")[:60]
            try:
                link.click(timeout=5000)
                page.wait_for_load_state("load", timeout=10000)
                after = page.evaluate(JS_COLLECT)
                after.pop("links", None)
                obs["after_cta_click"] = {"clicked": label, "now_at": page.url, "page": after}
                images.append(("after CTA click", shot(page, out / "after_cta.jpg")))
            except Exception as e:
                obs["after_cta_click"] = {"clicked": label, "error": type(e).__name__}
        else:
            obs["after_cta_click"] = "not observed: no call-to-action link found"

        # mobile view
        mp = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        mp.route("**/*", guard)
        m = mp.new_page()
        m.goto(url, wait_until="load", timeout=20000)
        obs["mobile"] = {k: v for k, v in m.evaluate(JS_COLLECT).items() if k in ("horizontalOverflow", "viewportMeta")}
        images.append(("mobile", shot(m, out / "mobile.jpg")))
        browser.close()
    obs["blocked_requests"] = blocked[:10]
    obs["desktop"].pop("links", None)
    return obs, images


def load_skill():
    p = HERE / "skill" / "SKILL.md"
    return p.read_text(encoding="utf-8") if p.exists() else "Report only what was observed. Mark the rest 'not observed'."


def extract_json(text):
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e < 0:
        raise ValueError("model did not return JSON")
    return json.loads(text[s:e + 1])


def write_report(obs, images, model):
    import anthropic
    client = anthropic.Anthropic()
    content = []
    for label, data in images:
        content.append({"type": "text", "text": f"Screenshot: {label}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(data).decode()}})
    content.append({"type": "text", "text": (
        "Observations (JSON):\n" + json.dumps(obs, ensure_ascii=False)[:60000] +
        "\n\nWrite the report as ONE JSON object and nothing else, with keys: "
        "summary (3 short strings), scores ({UX,Pricing,Trust,Marketing: {score 0-100, reason}}), "
        "agents (list of {agent, role, notes: [{what, where, why, fix, severity}]}) covering " + ROSTER + ", "
        "top_fixes (5 strings, ordered), bugs (list), not_observed (list), next_tests (3 strings), owner_questions (list). "
        "Use only the observations and screenshots. Write in simple English.")})
    r = client.messages.create(model=model, max_tokens=4000, system=load_skill(),
                               messages=[{"role": "user", "content": content}])
    return extract_json("".join(b.text for b in r.content if b.type == "text"))


def answer(rep, agent, question, model):
    import anthropic
    r = anthropic.Anthropic().messages.create(
        model=model, max_tokens=500,
        system=(f"You are {agent}, one of the testers. Answer the owner using ONLY this report and its observations. "
                "If something was not observed, say so plainly. 2-4 sentences, same language as the question.\n\n"
                + json.dumps(rep, ensure_ascii=False)[:60000]),
        messages=[{"role": "user", "content": question}])
    return "".join(b.text for b in r.content if b.type == "text")


def ask(out, agent, question, model):
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    print(answer(rep, agent, question, model))


def make_feed(report):
    return [{"agent": g.get("agent"), "text": f"{n.get('what')} ({n.get('where')})", "severity": n.get("severity")}
            for g in report.get("agents", []) for n in g.get("notes", [])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--out", default="run")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--verify-token")
    ap.add_argument("--skip-verify", action="store_true", help="local testing on your own site only")
    ap.add_argument("--ask"); ap.add_argument("--agent", default="Riya")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY first.")
    if a.ask:
        return ask(out, a.agent, a.ask, a.model)
    if not a.url:
        sys.exit("Give a URL, or use --ask.")
    check_url(a.url)
    if not a.skip_verify and not (a.verify_token and verify_ownership(a.url, a.verify_token)):
        sys.exit("Ownership not verified. Add <meta name=\"startup-city-verify\" content=\"TOKEN\"> or "
                 "/.well-known/startup-city.txt with the token, then pass --verify-token TOKEN.")
    obs, images = observe(a.url, out)
    report = write_report(obs, images, a.model)
    report["observations"] = obs
    report["feed"] = make_feed(report)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(report.get("summary", [])))
    print({k: v.get("score") for k, v in report.get("scores", {}).items()})
    print(f"Saved: {out/'report.json'} (+ screenshots)")


if __name__ == "__main__":
    main()
