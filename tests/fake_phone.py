"""A fake phone with two screens (a ride app), for tests and for a local demo without a real device."""

from phone_agent.protocol import ActResult, Command, Element, Screen, resolve_target


class FakePhone:
    def __init__(self) -> None:
        self.page = "home"
        self.typed = ""
        self.log: list[str] = []
        self.snapshots: dict[str, Screen] = {}

    def _screen(self) -> Screen:
        if self.page == "home":
            els = [Element(1, "TextField", "Where to?", value=self.typed, rect=(20, 100, 350, 44), actions=["tap", "type"]),
                   Element(2, "Button", "Search", rect=(20, 160, 350, 44))]
        else:
            els = [Element(1, "Cell", "UberX $24", rect=(20, 100, 350, 60)),
                   Element(2, "Cell", "UberXL $32", rect=(20, 170, 350, 60)),
                   Element(3, "Button", "Request UberXL", rect=(20, 700, 350, 50))]
        s = Screen("ios", "com.ubercab.UberClient", 390, 844, els)
        self.snapshots[s.snapshot_id] = s
        return s

    async def observe(self) -> Screen:
        return self._screen()

    async def act(self, snapshot_id: str, cmd: Command) -> ActResult:
        current = self._screen()
        if cmd.op in ("tap", "type"):
            el = resolve_target(cmd, self.snapshots.get(snapshot_id), current)
            if isinstance(el, ActResult):
                return el
            if cmd.op == "type":
                self.typed = cmd.text or ""
            elif el.label == "Search":
                self.page = "rides"
            self.log.append(f"{cmd.op} {el.label}")
            return ActResult(True)
        if cmd.op == "back":
            self.page = "home"
            self.log.append("back")
            return ActResult(True)
        return ActResult(False, "unsupported", cmd.op)
