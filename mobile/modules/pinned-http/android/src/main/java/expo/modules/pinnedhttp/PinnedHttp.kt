package expo.modules.pinnedhttp

import java.net.URL
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

internal class CertificateChangedException : CertificateException("Unexpected certificate")

/**
 * Accepts one certificate only: the one whose SHA-256 was in the pairing QR
 * code. It replaces the check of the issuer, the host name and the dates,
 * because the PC makes its own certificate and its address can change.
 */
private class PinnedCertificate(private val fingerprint: String) : X509TrustManager {
  override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
    val actual = MessageDigest.getInstance("SHA-256").digest(chain[0].encoded)
      .joinToString("") { "%02x".format(it) }
    if (actual != fingerprint) throw CertificateChangedException()
  }

  override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
    throw CertificateException("Not a server")

  override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

/** Sends one request and returns the status and the body of the response. */
internal fun pinnedRequest(
  url: String,
  method: String,
  headers: Map<String, String>,
  body: String?,
  fingerprint: String
): Pair<Int, String> {
  val tls = SSLContext.getInstance("TLS")
  tls.init(null, arrayOf(PinnedCertificate(fingerprint)), null)
  // The cast fails for any other scheme, so nothing is sent in plain text.
  val connection = URL(url).openConnection() as HttpsURLConnection
  try {
    connection.sslSocketFactory = tls.socketFactory
    connection.setHostnameVerifier { _, _ -> true }
    connection.instanceFollowRedirects = false
    connection.connectTimeout = 10_000
    connection.readTimeout = 60_000
    connection.requestMethod = method
    headers.forEach { (name, value) -> connection.setRequestProperty(name, value) }
    if (body != null) {
      connection.doOutput = true
      connection.outputStream.use { it.write(body.toByteArray()) }
    }
    val status = connection.responseCode
    val stream = if (status < 400) connection.inputStream else connection.errorStream
    return status to (stream?.use { it.readBytes().decodeToString() } ?: "")
  } finally {
    connection.disconnect()
  }
}
