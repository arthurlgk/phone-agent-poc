"""Variant: walk the focus until it sits on the target, then press it at once (focus stays on it)."""
import asyncio, sys, time
from pymobiledevice3.remote import native_tunnel
from pymobiledevice3.services.accessibilityaudit import AccessibilityAudit

async def main(target):
    rsd = await native_tunnel.establish_native_rsd()
    async with AccessibilityAudit(rsd) as service:
        hit = None
        async for f in service.iter_elements():
            if (f.caption or "").split(",")[0].strip() == target:
                hit = f
                break
        if not hit:
            print("not found"); return
        print("focused:", hit.caption)
        await service.perform_press(hit.element.identifier)
        await asyncio.sleep(1.5)
        print("pressed")
asyncio.run(main(sys.argv[1]))
