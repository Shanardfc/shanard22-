"""Command line: python -m beeplaud <command> [options]"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import analysis, ble, report

DIAG = Path("diagnostics")


def _print(path_pair, simulated: bool) -> None:
    tag = "SIMULATED" if simulated else "real hardware"
    print(f"\nSaved ({tag}):\n  {path_pair[0]}\n  {path_pair[1]}")


def cmd_scan(a) -> int:
    backend = ble.get_backend(a.mock)
    print(f"Scanning {a.timeout:.0f} s with the {backend.name} backend"
          f"{' (SIMULATED)' if backend.simulated else ''}…")
    try:
        devices = ble.run(ble.scan(backend, a.timeout))
    except Exception as e:  # no adapter, Bluetooth off, BlueZ/WinRT unavailable, permission denied
        print(f"Bluetooth scan failed: {type(e).__name__}: {e or 'no detail'}\n"
              "Is Bluetooth switched on and does this PC have a BLE adapter? Run `python -m beeplaud doctor`.\n"
              "See docs/TROUBLESHOOTING.md → 'Scan fails immediately'.")
        return 1
    data = {"meta": report.metadata(backend.name, backend.simulated), "simulated": backend.simulated,
            "timeout": a.timeout, "show_all": a.all, "devices": devices}
    md = report.scan_markdown(data)
    print(md)
    _print(report.save("scan", data, md, a.out, a.shareable), backend.simulated)
    return 0


def cmd_inspect(a) -> int:
    backend = ble.get_backend(a.mock)
    if not backend.simulated and not a.yes_connect:
        print("Connecting to a Bee from this PC needs the Bee in pairing mode, and pairing a new\n"
              "device can unpair it from your iPhone (you'd re-pair it in the Bee app).\n"
              "This tool will not write anything to the device. Re-run with --yes-connect to proceed.")
        return 2
    print(f"Connecting to {a.address} (read-only)…")
    try:
        result = ble.run(ble.inspect(backend, a.address, a.timeout, read_safe=not a.no_read))
    except Exception as e:
        print(f"Could not inspect {a.address}: {type(e).__name__}: {e}\n"
              "See docs/TROUBLESHOOTING.md → 'Connect fails / times out'.")
        return 1
    data = {"meta": report.metadata(backend.name, backend.simulated),
            "simulated": backend.simulated, **result}
    md = report.inspect_markdown(data)
    print(md)
    _print(report.save("inspect", data, md, a.out, a.shareable), backend.simulated)
    return 0


def cmd_analyze(a) -> int:
    hw = None
    if a.report:
        hw = json.loads(Path(a.report).read_text(encoding="utf-8"))
        hw["_path"] = str(a.report)
    md = analysis.to_markdown(hw)
    print(md)
    a.out.mkdir(parents=True, exist_ok=True)
    p = a.out / "compatibility.md"
    p.write_text(md, encoding="utf-8")
    print(f"Saved: {p}")
    return 0


def cmd_feed(a) -> int:
    from . import bee_export, plaud_feed

    if a.from_json:
        convs = bee_export.load_json_dir(a.from_json)
    else:
        client = bee_export.BeeClient(bee_export.default_runner(a.bee))
        convs = (client.get(i) for i in client.list_ids(a.limit))
    state = plaud_feed.FeedState(a.out / ".beeplaud-exported.json")
    results = plaud_feed.feed(convs, a.out, tts=a.tts, state=state)
    for r in results:
        print(f"  bee-{r['id']}: {r['status']}")
        for f in r.get("files", []):
            print(f"      {f}")
    n = sum(r["status"] == "exported" for r in results)
    print(f"\n{n} conversation(s) exported to {a.out}")
    if a.tts and n:
        print("Import the *_SYNTHESIZED.wav files into Plaud: Plaud Web → Import audio, or the Plaud app\n"
              "→ Record → Import Audio → From Files. They are synthesized speech, not original audio.")
    return 0


def cmd_doctor(a) -> int:
    from .doctor import run_checks

    rows = run_checks()
    for r in rows:
        print(f"[{r['status']:^4}] {r['check']}" + (f": {r['detail']}" if r["detail"] else ""))
    return 1 if any(r["status"] == "FAIL" for r in rows) else 0


def cmd_selftest(a) -> int:
    """End-to-end run on the mock backend. Proves the code paths, not the hardware."""
    print("SELF-TEST (SIMULATED: mock BLE devices built from documented Bee formats)\n")
    backend = ble.get_backend(mock=True)
    devices = ble.run(ble.scan(backend, 1))
    bees = [d for d in devices if d["classification"]["kind"] == "bee-candidate"]
    print(f"scan: {len(devices)} simulated devices, {len(bees)} Bee candidate(s)")
    for d in bees:
        print(f"  {d['advert']['address']} id={d['classification']['bee_device_id']} "
              f"conf={d['classification']['confidence']}")
    gatt = ble.run(ble.inspect(backend, bees[0]["advert"]["address"]))
    print(f"inspect: {len(gatt['services'])} services; audio: {gatt['audio']['verdict']}")
    v = analysis.verdict()
    print(f"analysis: direct Plaud pairing feasible = {v['direct_plaud_pairing_feasible']}")
    ok = len(bees) == 2 and gatt["audio"]["bee_encrypted_audio_char"] and not v["direct_plaud_pairing_feasible"]
    print("\nSELF-TEST", "PASSED (simulated)" if ok else "FAILED")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="beeplaud", description="Bee Eclipse × Plaud investigation toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, out=DIAG):
        sp.add_argument("--out", type=Path, default=out, help=f"output folder (default: {out})")

    s = sub.add_parser("scan", help="scan for BLE devices and flag Bee/Plaud candidates")
    s.add_argument("--timeout", type=float, default=15.0)
    s.add_argument("--all", action="store_true", help="also list non-Bee devices")
    s.add_argument("--mock", action="store_true", help="use simulated devices")
    s.add_argument("--shareable", action="store_true", help="mask addresses/ids in the saved report")
    common(s)
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("inspect", help="list a device's GATT services (read-only)")
    s.add_argument("address", help="BLE address from `scan` (on Windows a MAC like AA:BB:...)")
    s.add_argument("--timeout", type=float, default=20.0)
    s.add_argument("--no-read", action="store_true", help="don't read even standard characteristics")
    s.add_argument("--yes-connect", action="store_true", help="confirm you accept the pairing caveat")
    s.add_argument("--mock", action="store_true")
    s.add_argument("--shareable", action="store_true")
    common(s)
    s.set_defaults(fn=cmd_inspect)

    s = sub.add_parser("analyze", help="Plaud compatibility analysis (optionally with a scan/inspect JSON)")
    s.add_argument("report", nargs="?", help="a scan-*.json or inspect-*.json from diagnostics/")
    common(s)
    s.set_defaults(fn=cmd_analyze)

    s = sub.add_parser("feed", help="export Bee conversations as Plaud-importable files")
    s.add_argument("--limit", type=int, default=10, help="most recent N conversations")
    s.add_argument("--tts", action="store_true", help="also write synthesized-speech WAV for Plaud import")
    s.add_argument("--from-json", type=Path, help="folder of saved `bee conversations get --json` files")
    s.add_argument("--bee", help="path to the bee CLI if it is not on PATH")
    common(s, Path("plaud-import"))
    s.set_defaults(fn=cmd_feed)

    sub.add_parser("doctor", help="check Python, Bleak, adapter roles, Bee CLI").set_defaults(fn=cmd_doctor)
    sub.add_parser("selftest", help="simulated end-to-end check").set_defaults(fn=cmd_selftest)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    a = build_parser().parse_args(argv)
    return a.fn(a)
