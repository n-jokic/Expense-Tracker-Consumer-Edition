package expo.modules.pinnedhttp

import expo.modules.kotlin.exception.CodedException
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition

class PinnedHttpModule : Module() {
  override fun definition() = ModuleDefinition {
    Name("PinnedHttp")

    AsyncFunction("request") { url: String, method: String, headers: Map<String, String>, body: String?, fingerprint: String ->
      try {
        val (status, text) = pinnedRequest(url, method, headers, body, fingerprint)
        mapOf("status" to status, "body" to text)
      } catch (error: Exception) {
        val changed = generateSequence<Throwable>(error) { it.cause }.any { it is CertificateChangedException }
        throw CodedException(
          if (changed) "ERR_CERTIFICATE_CHANGED" else "ERR_PINNED_HTTP",
          error.message ?: error.toString(),
          error
        )
      }
    }
  }
}
