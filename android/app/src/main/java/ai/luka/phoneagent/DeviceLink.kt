// LiveKit side of the Android client: joins the room as the "phone" participant and answers the worker's RPC calls.
// API names follow livekit/client-sdk-android 2.x (registerRpcMethod, publishData). Check them against the version you
// build with; this file is not compiled yet.
package ai.luka.phoneagent

import android.content.Context
import android.util.Log
import io.livekit.android.LiveKit
import io.livekit.android.room.Room
import io.livekit.android.room.participant.RpcInvocationData
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.json.JSONObject

class DeviceLink(private val service: AgentAccessibilityService, private val scope: CoroutineScope) {

    private var room: Room? = null

    fun start() = scope.launch {
        val r = LiveKit.create(service.applicationContext as Context)
        r.connect(BuildConfig.LIVEKIT_URL, BuildConfig.LIVEKIT_TOKEN)
        // Register after connect: the local participant exists only then (same rule as the Python device server).
        r.localParticipant.registerRpcMethod(Protocol.RPC_OBSERVE) { _: RpcInvocationData ->
            service.observe().toJson()
        }
        r.localParticipant.registerRpcMethod(Protocol.RPC_ACT) { data: RpcInvocationData ->
            val req = JSONObject(data.payload)
            val cmd = Command.fromJson(req.getJSONObject("command"))
            service.act(req.optString("snapshot_id"), cmd).toJson()
        }
        // The user talks to the agent through this room too: publish the microphone.
        r.localParticipant.setMicrophoneEnabled(true)
        room = r
        Log.i("phone-agent", "joined LiveKit room")
    }

    fun sendEvent(json: String) {
        val r = room ?: return
        scope.launch { r.localParticipant.publishData(json.toByteArray(), topic = Protocol.EVENT_TOPIC) }
    }

    fun stop() {
        room?.disconnect()
        room = null
    }
}
