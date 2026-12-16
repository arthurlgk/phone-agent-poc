// Android client for device protocol v1: reads the Accessibility tree and acts on it.
// The same worker that drives the iPhone drives this phone; only this file is platform code.
package ai.luka.phoneagent

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlin.coroutines.resume

class AgentAccessibilityService : AccessibilityService() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var link: DeviceLink? = null

    /** Recent snapshots, so a command planned on an older screen can be checked (stale_target). */
    private val snapshots = LinkedHashMap<String, Screen>()
    /** Nodes of the latest snapshot, by element id. */
    private var nodes: Map<Int, AccessibilityNodeInfo> = emptyMap()
    private var lastSentId = ""

    override fun onServiceConnected() {
        link = DeviceLink(this, scope).also { it.start() }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent) {
        when (event.eventType) {
            AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED -> scope.launch {
                val s = observe()
                if (s.snapshotId != lastSentId) {
                    lastSentId = s.snapshotId
                    link?.sendEvent("""{"type":"screen_changed","snapshot_id":"${s.snapshotId}"}""")
                }
            }
            // TODO: tell a user tap apart from an agent tap (for example, ignore clicks within 300 ms of our own act),
            // then send {"type":"user_touch"} so the worker stops its plan when the user takes over.
        }
    }

    override fun onInterrupt() {}

    override fun onDestroy() {
        link?.stop()
        scope.cancel()
        super.onDestroy()
    }

    // ---- device.observe ----

    suspend fun observe(): Screen = withContext(Dispatchers.Main) {
        val root = rootInActiveWindow
        val out = mutableListOf<Element>()
        val map = mutableMapOf<Int, AccessibilityNodeInfo>()
        if (root != null) walk(root, out, map)
        val dm = resources.displayMetrics
        val screen = Screen(root?.packageName?.toString() ?: "", dm.widthPixels, dm.heightPixels, out)
        nodes = map
        snapshots[screen.snapshotId] = screen
        while (snapshots.size > 5) snapshots.remove(snapshots.keys.first())
        screen
    }

    private fun walk(n: AccessibilityNodeInfo, out: MutableList<Element>, map: MutableMap<Int, AccessibilityNodeInfo>) {
        if (!n.isVisibleToUser) return
        val r = Rect().also { n.getBoundsInScreen(it) }
        val label = (n.text ?: n.contentDescription ?: "").toString()
        val hint = (n.hintText ?: "").toString()
        val actions = buildList {
            if (n.isClickable) add("tap")
            if (n.isEditable) add("type")
            if (n.isScrollable) add("swipe")
        }
        if (r.width() > 0 && r.height() > 0 && (actions.isNotEmpty() || label.isNotEmpty())) {
            val id = out.size + 1
            out += Element(
                id = id,
                type = n.className?.toString()?.substringAfterLast('.') ?: "View",
                label = label, hint = hint,
                value = if (n.isEditable) (n.text ?: "").toString() else "",
                rect = Rect4(r.left, r.top, r.width(), r.height()),
                enabled = n.isEnabled,
                actions = actions.ifEmpty { listOf("read") },
            )
            map[id] = n
        }
        for (i in 0 until n.childCount) n.getChild(i)?.let { walk(it, out, map) }
    }

    // ---- device.act ----

    suspend fun act(snapshotId: String, cmd: Command): ActResult = withContext(Dispatchers.Main) {
        when (cmd.op) {
            "back" -> ActResult(performGlobalAction(GLOBAL_ACTION_BACK))
            "home" -> ActResult(performGlobalAction(GLOBAL_ACTION_HOME))
            "wait" -> { delay((cmd.ms ?: 500).coerceAtMost(5000).toLong()); ActResult(true) }
            "open" -> openApp(cmd.app ?: "")
            "swipe" -> swipe(cmd.direction ?: "up")
            "tap", "type" -> {
                val current = observe()
                when (val hit = resolveTarget(cmd, snapshots[snapshotId], current)) {
                    is ActResult -> hit
                    is Element -> if (cmd.op == "tap") tap(hit) else type(hit, cmd.text ?: "")
                    else -> ActResult(false, "device_error")
                }
            }
            else -> ActResult(false, "unsupported", cmd.op)
        }
    }

    private suspend fun tap(e: Element): ActResult {
        // Prefer the node action: it works when the element is under an overlay. Fall back to a gesture.
        val node = nodes[e.id]
        if (node != null && node.isClickable && node.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return ActResult(true)
        return gesture(e.rect.cx.toFloat(), e.rect.cy.toFloat(), e.rect.cx.toFloat(), e.rect.cy.toFloat(), 50)
    }

    private fun type(e: Element, text: String): ActResult {
        val node = nodes[e.id] ?: return ActResult(false, "no_target")
        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val args = Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) }
        return ActResult(node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args))
    }

    private suspend fun swipe(direction: String): ActResult {
        val dm = resources.displayMetrics
        val w = dm.widthPixels.toFloat(); val h = dm.heightPixels.toFloat()
        val (x1, y1, x2, y2) = when (direction) {
            "up" -> listOf(w / 2, h * 0.75f, w / 2, h * 0.25f)   // content moves up: finger moves up
            "down" -> listOf(w / 2, h * 0.25f, w / 2, h * 0.75f)
            "left" -> listOf(w * 0.8f, h / 2, w * 0.2f, h / 2)
            else -> listOf(w * 0.2f, h / 2, w * 0.8f, h / 2)
        }
        return gesture(x1, y1, x2, y2, 300)
    }

    private suspend fun gesture(x1: Float, y1: Float, x2: Float, y2: Float, ms: Long): ActResult =
        suspendCancellableCoroutine { cont ->
            val path = Path().apply { moveTo(x1, y1); lineTo(x2, y2) }
            val g = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, ms)).build()
            val ok = dispatchGesture(g, object : GestureResultCallback() {
                override fun onCompleted(d: GestureDescription?) { if (cont.isActive) cont.resume(ActResult(true)) }
                override fun onCancelled(d: GestureDescription?) { if (cont.isActive) cont.resume(ActResult(false, "device_error", "gesture cancelled")) }
            }, null)
            if (!ok && cont.isActive) cont.resume(ActResult(false, "device_error", "gesture refused"))
        }

    private fun openApp(pkg: String): ActResult {
        val intent = packageManager.getLaunchIntentForPackage(pkg) ?: return ActResult(false, "no_target", "no app $pkg")
        startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return ActResult(true)
    }
}
