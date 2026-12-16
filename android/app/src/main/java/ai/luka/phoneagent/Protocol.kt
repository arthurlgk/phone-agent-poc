// Device protocol v1, Android side. Must stay in step with phone_agent/protocol.py and PROTOCOL.md.
package ai.luka.phoneagent

import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest

object Protocol {
    const val VERSION = 1
    const val RPC_OBSERVE = "device.observe"
    const val RPC_ACT = "device.act"
    const val EVENT_TOPIC = "device.event"
}

data class Rect4(val x: Int, val y: Int, val w: Int, val h: Int) {
    val cx get() = x + w / 2
    val cy get() = y + h / 2
    fun toJson() = JSONArray(listOf(x, y, w, h))
}

data class Element(
    val id: Int,
    val type: String,
    val label: String = "",
    val value: String = "",
    val hint: String = "",
    val rect: Rect4,
    val enabled: Boolean = true,
    val actions: List<String> = listOf("tap"),
) {
    /** Identity across two snapshots: same type, label and place (same rule as protocol.py Element.key). */
    fun key() = Triple(type, label, rect)

    fun toJson(): JSONObject = JSONObject()
        .put("id", id).put("type", type).put("label", label).put("value", value).put("hint", hint)
        .put("rect", rect.toJson()).put("enabled", enabled).put("actions", JSONArray(actions))
}

data class Screen(val app: String, val width: Int, val height: Int, val elements: List<Element>) {
    val snapshotId: String = run {
        val raw = elements.joinToString("|") { "${it.type}:${it.label}:${it.value}:${it.rect}" }
        MessageDigest.getInstance("SHA-1").digest(raw.toByteArray()).joinToString("") { "%02x".format(it) }.take(10)
    }

    fun byId(id: Int) = elements.firstOrNull { it.id == id }

    fun toJson(): String = JSONObject()
        .put("v", Protocol.VERSION).put("platform", "android").put("app", app)
        .put("width", width).put("height", height).put("snapshot_id", snapshotId)
        .put("elements", JSONArray(elements.map { it.toJson() }))
        .toString()
}

/** One command, as the worker sends it inside device.act: {"op":"tap","target":3} and so on. */
data class Command(
    val op: String,
    val target: Int? = null,
    val text: String? = null,
    val direction: String? = null,
    val app: String? = null,
    val ms: Int? = null,
) {
    companion object {
        fun fromJson(o: JSONObject) = Command(
            op = o.getString("op"),
            target = if (o.has("target")) o.getInt("target") else null,
            text = o.optString("text").takeIf { o.has("text") },
            direction = o.optString("direction").takeIf { o.has("direction") },
            app = o.optString("app").takeIf { o.has("app") },
            ms = if (o.has("ms")) o.getInt("ms") else null,
        )
    }
}

data class ActResult(val ok: Boolean, val error: String? = null, val detail: String? = null) {
    fun toJson(): String = JSONObject().put("ok", ok).apply {
        error?.let { put("error", it) }
        detail?.let { put("detail", it) }
    }.toString()
}

/** Same rule as protocol.py resolve_target: refuse with stale_target when the planned element moved or is gone. */
fun resolveTarget(cmd: Command, planned: Screen?, current: Screen): Any {
    val target = cmd.target ?: return ActResult(false, "no_target", "command needs #N")
    if (planned == null || planned.snapshotId == current.snapshotId) {
        return current.byId(target) ?: ActResult(false, "no_target", "#$target not on screen")
    }
    val old = planned.byId(target) ?: return ActResult(false, "no_target", "#$target not in snapshot ${planned.snapshotId}")
    return current.elements.firstOrNull { it.key() == old.key() }
        ?: ActResult(false, "stale_target", "#$target '${old.label}' moved or is gone")
}
