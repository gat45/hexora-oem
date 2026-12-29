package com.hexora.harness

import android.content.Context
import android.system.Os
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.Locale

/** Explicit opt-in under noBackupFilesDir. Never change adapters on a live context. */
internal object R4Session {
    private const val PATH = "HEXORA_R4_PATH"
    private const val ACK = "HEXORA_R4_ACK"
    private var used = false
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    private fun sha(file: File, cancel: () -> Boolean): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(1024 * 1024)
            while (true) {
                check(!cancel()) { "R4 annulé" }
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return hex(md.digest())
    }

    private fun validate(data: ByteArray, bundle: String) {
        val b = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        fun u32(n: Int) = require(b.int == n)
        fun u64(n: Long) = require(b.long == n)
        fun raw(s: String) {
            for (v in s.toByteArray(Charsets.US_ASCII)) require(b.get() == v)
        }
        fun str(s: String) { u64(s.length.toLong()); raw(s) }
        fun kv(k: String, v: String) { str(k); u32(8); str(v) }
        fun pad() { while (b.position() % 32 != 0) require(b.get().toInt() == 0) }
        raw("GGUF"); u32(3); u64(2); u64(5)
        kv("general.type", "adapter")
        kv("general.architecture", "qwen4exp")
        kv("adapter.type", "lora")
        kv("hexora.bundle_sha256", bundle)
        str("adapter.lora.alpha"); u32(6); require(b.float == 4f)
        str("output.weight.lora_a"); u32(2); u64(2048); u64(4); u32(0); u64(0)
        str("output.weight.lora_b"); u32(2); u64(4)
        val v = b.long
        require(v in 2L..1000000L)
        u32(0); u64(32768); pad()
        repeat(4 * (2048 + v.toInt())) { require(b.float.isFinite()) }
        pad(); require(!b.hasRemaining())
    }

    class Ticket(val file: File, val digest: String) {
        fun verify() {
            check(System.getenv(ACK) == file.absolutePath) { "R4 non confirmé par libmobiinfer" }
        }
    }

    fun configure(ctx: Context, model: File, experts: File, reload: Boolean,
                  cancel: () -> Boolean): Ticket? {
        check(!used) { "R4 exige un nouveau processus :qwen" }
        Os.unsetenv(PATH)
        Os.unsetenv(ACK)
        Os.unsetenv("HEXORA_R4_CONTEXT")
        val dir = File(ctx.noBackupFilesDir, "qwen-r4")
        val request = File(dir, "active.sha256")
        if (!request.exists()) return null
        check(!reload && request.isFile && request.length() in 64L..66L)
        val id = request.readText().trim()
        require(Regex("[a-f0-9]{64}").matches(id))
        val file = File(dir, "$id.gguf")
        require(file.isFile && file.canonicalFile.parentFile == dir.canonicalFile)
        require(file.length() in 1L..33554432L && model.length() == 13408242336L)
        val data = file.readBytes()
        require(hex(MessageDigest.getInstance("SHA-256").digest(data)) == id)
        val sums = StringBuilder(sha(model, cancel))
        repeat(40) { i ->
            val layer = File(experts, String.format(Locale.ROOT, "layer_%03d.bin", i))
            require(layer.length() == 452984832L)
            sums.append(sha(layer, cancel))
        }
        validate(data, hex(MessageDigest.getInstance("SHA-256").digest(
            sums.toString().toByteArray(Charsets.US_ASCII))))
        check(sha(file, cancel) == id)
        used = true
        Os.setenv(PATH, file.absolutePath, true)
        return Ticket(file, id)
    }
}
