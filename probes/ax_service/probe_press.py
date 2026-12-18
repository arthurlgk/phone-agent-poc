"""Way-2 probe: read and press iPhone UI elements through the developer accessibility service
(com.apple.accessibility.axAuditDaemon), with no XCTest/WebDriverAgent. macOS: rides Apple's own tunnel.

Usage: uv run python probe_press.py "Wi-Fi"
"""
import asyncio
import sys
import time

from pymobiledevice3.remote import native_tunnel
from pymobiledevice3.services.accessibilityaudit import AccessibilityAudit


async def items(service):
    out = []
    async for focus in service.iter_elements():
        out.append(focus)
    return out


async def main(target: str) -> None:
    t0 = time.perf_counter()
    rsd = await native_tunnel.establish_native_rsd()
    t1 = time.perf_counter()
    async with AccessibilityAudit(rsd) as service:
        t2 = time.perf_counter()
        before = await items(service)
        t3 = time.perf_counter()
        print(f"connect {1e3*(t1-t0):.0f} ms, service {1e3*(t2-t1):.0f} ms, read {len(before)} items {1e3*(t3-t2):.0f} ms")
        hit = next((f for f in before if (f.caption or "").split(",")[0].strip() == target), None)
        if hit is None:
            print("target not found:", target, "| got:", " | ".join((f.caption or "")[:30] for f in before)); return
        print("press:", hit.caption)
        t4 = time.perf_counter()
        await service.perform_press(hit.element.identifier)
        t5 = time.perf_counter()
        await asyncio.sleep(0.8)
        after = await items(service)
        t6 = time.perf_counter()
        print(f"press {1e3*(t5-t4):.0f} ms, read after {len(after)} items {1e3*(t6-t5-0.8):.0f} ms")
        print("after:", " | ".join((f.caption or "")[:40] for f in after[:10]))


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "Wi-Fi"))
