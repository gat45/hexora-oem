package com.hexora.harness

/** Protocole Messenger entre le processus principal (BridgeService) et :qwen. */
object QwenIpc {
    const val MSG_ENSURE_STARTED = 1
    const val MSG_STATUS = 2
    const val MSG_ENSURE_VISION = 3
    const val MSG_STOP = 4
    const val MSG_CANCEL = 5
    const val MSG_TELEMETRY = 6
    const val MSG_RESET_TELEMETRY = 7
    const val MSG_HANDOFF_SET = 8
    const val MSG_HANDOFF_GET = 9
    const val MSG_GET_KEY = 10
}
