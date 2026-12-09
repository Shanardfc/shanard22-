"""Nexus command line.

  python -m nexus run            start engine + dashboard (http://127.0.0.1:8765)
  python -m nexus doctor         check Ollama, GPU/whisper, Telegram, Bee
  python -m nexus import FILE    import + analyse one file now
  python -m nexus demo           analyse a built-in sample conversation (end-to-end test)
  python -m nexus telegram-test  send a test message to your phone
  python -m nexus backup-key     print the encryption key (store it in a password manager)
"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import load_config

SAMPLE = """Manager (Dana): Thanks for jumping on. Three things for this week. First, can you send the Q3 vendor report to finance by Thursday at noon?
Me: Sure, Thursday noon.
Manager (Dana): Second, loop in Priya on the onboarding doc before you publish it - she owns the HR sections. And third, the client call on Friday got moved to 2pm, so please update the deck with the new pricing.
Me: Got it. Should the deck have the old pricing too, for comparison?
Manager (Dana): No, just new pricing. Actually, hmm, maybe keep a comparison slide at the end. Whatever you think is cleaner.
Me: Okay, I'll just do new pricing then.
Manager (Dana): Also, it'd be great if the onboarding doc was done sooner rather than later.
Me: Yeah, yeah, no problem, I'll get to it.
Manager (Dana): Great, thanks."""


def setup_logging(home: Path, verbose: bool = False) -> None:
    home.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fh = RotatingFileHandler(home / "nexus.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:  # pythonw has no console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # never log bot-token URLs


def cmd_run(cfg, args):
    import uvicorn
    from .engine import Engine
    from .web.app import create_app

    engine = Engine(cfg)
    app = create_app(engine)
    if not engine.store.get_setting("telegram_chat_id") and engine.bot:
        print(f"\n  Telegram pairing: send  /start {engine.bot.pair_code}  to your bot\n")
    print(f"  Dashboard: http://{cfg.host}:{cfg.port}\n")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")


def cmd_doctor(cfg, args):
    import httpx
    from .llm import OllamaLLM
    from .transcribe import Transcriber

    ok = True
    print(f"Data folder : {cfg.home}")
    h = OllamaLLM(cfg.ollama_url, cfg.ollama_model).health()
    if not h["ok"]:
        ok = False
        print(f"[FAIL] Ollama not reachable at {cfg.ollama_url}: {h.get('error')}\n       Install from https://ollama.com and start it.")
    elif not h["model_present"]:
        ok = False
        print(f"[FAIL] Ollama running but model '{cfg.ollama_model}' missing -> run: ollama pull {cfg.ollama_model}")
    else:
        print(f"[ OK ] Ollama + model {cfg.ollama_model}")
    if Transcriber.available():
        print(f"[ OK ] faster-whisper installed ({'NVIDIA CUDA available' if Transcriber.cuda_available() else 'CPU only - CUDA libraries not found'})")
    else:
        print("[WARN] faster-whisper not installed (audio import disabled; text transcripts still work)")
    if cfg.telegram_token:
        try:
            r = httpx.get(f"{cfg.telegram_api_base}/bot{cfg.telegram_token}/getMe", timeout=10).json()
            if r.get("ok"):
                print(f"[ OK ] Telegram bot @{r['result']['username']}")
            else:
                ok = False
                print(f"[FAIL] Telegram token rejected: {r.get('description')}")
        except Exception as exc:
            ok = False
            print(f"[FAIL] Telegram unreachable: {type(exc).__name__}")
    else:
        print("[WARN] TELEGRAM_BOT_TOKEN not set (no phone notifications)")
    import os
    if os.environ.get("BEE_ENABLED") == "1":
        from .integrations.bee import BeeClient
        try:
            BeeClient(cfg.bee_api_base, cfg.bee_api_key).me()
            print("[ OK ] Bee API reachable")
        except Exception as exc:
            ok = False
            print(f"[FAIL] Bee API: {exc}\n       Is `bee proxy` running? See docs/BEE.md")
    else:
        print("[ -- ] Bee disabled (BEE_ENABLED=0)")
    return 0 if ok else 1


def _process_now(engine, cid):
    if not cid:
        print("Already imported (duplicate).")
        return 0
    engine.process_one()
    c = engine.store.get_conversation(cid, with_transcript=False)
    a = engine.store.latest_analysis(cid)
    print(f"\nConversation #{cid}: {c['status']}  {c.get('error') or ''}")
    if a:
        print("\n--- Message for your phone ---\n" + a["message"])
        print(f"\n(notification: {a['notify_status']})")
    return 0 if c["status"] == "analyzed" else 1


def cmd_import(cfg, args):
    from .engine import Engine
    engine = Engine(cfg)
    cid = engine.ingest_path(Path(args.file), args.source)
    return _process_now(engine, cid)


def cmd_demo(cfg, args):
    from .engine import Engine
    engine = Engine(cfg)
    cid = engine.ingest_text("manual", SAMPLE, "Demo: weekly check-in with manager", consent="confirmed")
    return _process_now(engine, cid)


def cmd_telegram_test(cfg, args):
    from .engine import Engine
    engine = Engine(cfg)
    if not engine.bot:
        print("Set TELEGRAM_BOT_TOKEN in .env first.")
        return 1
    if not engine.bot.chat_id:
        print(f"Not paired. Start `python -m nexus run`, then send /start {engine.bot.pair_code} to your bot.")
        return 1
    ok = engine.bot.send("Test from Nexus 👋 If this shows on your iPhone, notifications work.")
    print("Sent." if ok else "Failed - see data/nexus.log")
    return 0 if ok else 1


def cmd_backup_key(cfg, args):
    from .crypto import _load_or_create_key
    print(_load_or_create_key(cfg.home).decode())
    print("Store this in a password manager. Without it, encrypted transcripts can't be read.", file=sys.stderr)


def main(argv=None):
    p = argparse.ArgumentParser(prog="nexus", description="Nexus AI personal assistant")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("doctor")
    sub.add_parser("demo")
    sub.add_parser("telegram-test")
    sub.add_parser("backup-key")
    pi = sub.add_parser("import")
    pi.add_argument("file")
    pi.add_argument("--source", default="upload", choices=["plaud", "bee", "upload", "other"])
    args = p.parse_args(argv)
    cfg = load_config()
    cfg.ensure_dirs()
    setup_logging(cfg.home, args.verbose)
    fn = {"run": cmd_run, "doctor": cmd_doctor, "import": cmd_import, "demo": cmd_demo,
          "telegram-test": cmd_telegram_test, "backup-key": cmd_backup_key}[args.cmd]
    sys.exit(fn(cfg, args) or 0)


if __name__ == "__main__":
    main()
