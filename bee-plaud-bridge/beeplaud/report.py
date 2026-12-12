"""Local diagnostic logs: one JSON (full detail) + one Markdown (readable) per run."""

from __future__ import annotations

import json
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, signatures as sig

MAC_RE = re.compile(r"\b([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})\b")


def metadata(backend_name: str, simulated: bool) -> dict[str, Any]:
    try:
        from importlib.metadata import version
        bleak_v = version("bleak")
    except Exception:
        bleak_v = None
    return {
        "tool": f"beeplaud {__version__}",
        "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": sys.version.split()[0],
        "bleak": bleak_v,
        "backend": backend_name,
        "simulated": simulated,
        "notice": ("SIMULATED DATA from the mock backend. Not a hardware result." if simulated
                   else "Real Bluetooth data from this PC's adapter."),
    }


def redact(obj: Any) -> Any:
    """Mask addresses, Bee device ids and serial numbers for a report you might share."""
    if isinstance(obj, dict):
        sensitive = obj.get("uuid") in sig.SENSITIVE_CHARS
        out = {}
        for k, v in obj.items():
            if k in {"bee_device_id", "address"} and isinstance(v, str) and v:
                out[k] = v[:5] + "…"
            elif k == "manufacturer_data" and isinstance(v, dict):
                out[k] = {cid: f"<{len(h) // 2} bytes>" for cid, h in v.items()}
            elif sensitive and k in {"value_hex", "value_text"} and v:
                out[k] = "<redacted>"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return MAC_RE.sub(lambda m: m.group(0)[:5] + "…", obj)
    return obj


def save(kind: str, data: dict[str, Any], markdown: str, outdir: Path,
         shareable: bool = False) -> tuple[Path, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = "-SIMULATED" if data.get("simulated") else ""
    if shareable:
        data, markdown, suffix = redact(data), redact(markdown), suffix + "-redacted"
    jp = outdir / f"{kind}-{ts}{suffix}.json"
    mp = outdir / f"{kind}-{ts}{suffix}.md"
    jp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    mp.write_text(markdown, encoding="utf-8")
    return jp, mp


def scan_markdown(data: dict[str, Any]) -> str:
    m = data["meta"]
    lines = [f"# BLE scan ({'SIMULATED' if m['simulated'] else 'real hardware'})", "",
             f"- {m['notice']}", f"- {m['time_utc']} · {m['os']} · bleak {m['bleak']} · {m['tool']}",
             f"- Scan time: {data['timeout']} s · devices seen: {len(data['devices'])}", "",
             "| Kind | Confidence | Name | Address | RSSI | Bee device id | Why |",
             "|---|---|---|---|---|---|---|"]
    for r in data["devices"]:
        a, c = r["advert"], r["classification"]
        if c["kind"] == "other" and not data.get("show_all"):
            continue
        lines.append(f"| {c['kind']} | {c['confidence']} | {a['name'] or ''} | {a['address']} | "
                     f"{a['rssi']} | {c['bee_device_id'] or ''} | {'; '.join(c['reasons'])} |")
    others = sum(1 for r in data["devices"] if r["classification"]["kind"] == "other")
    if others and not data.get("show_all"):
        lines.append(f"\n{others} other device(s) hidden; use `--all` to list them (they are in the JSON).")
    if not any(r["classification"]["kind"] == "bee-candidate" for r in data["devices"]):
        lines += ["", "**No Bee seen.** A bonded Bee advertises only to the phone it is paired with. "
                  "See docs/TROUBLESHOOTING.md → 'Scanner doesn't see my Bee'."]
    return "\n".join(lines) + "\n"


def inspect_markdown(data: dict[str, Any]) -> str:
    m = data["meta"]
    lines = [f"# GATT inspection ({'SIMULATED' if m['simulated'] else 'real hardware'})", "",
             f"- {m['notice']}", f"- Device: {data['address']} · {m['time_utc']} · {m['os']}",
             "- Read-only: no writes, no notification subscriptions; only standard characteristics read.",
             "", f"**Audio/data interface:** {data['audio']['verdict']}", ""]
    for s in data["services"]:
        lines.append(f"## Service {s['uuid']}  {s['known_as'] or s['description']}")
        for c in s["characteristics"]:
            val = ""
            if c.get("value_text"):
                val = f" = {c['value_text']!r}"
            elif c.get("value_hex"):
                val = f" = 0x{c['value_hex']}"
            elif c.get("read_error"):
                val = f" (read failed: {c['read_error']})"
            lines.append(f"- `{c['uuid']}` [{', '.join(c['properties'])}] "
                         f"{c['known_as'] or c['description']}{val}"
                         + (f"  _{c['note']}_" if c.get("note") else ""))
        lines.append("")
    return "\n".join(lines)
