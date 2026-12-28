"""
make_cert.py — Generate the self-signed TLS certificate used for LAN HTTPS.

Run:  python make_cert.py

Creates certs/cert.pem and certs/key.pem under the configured application
state directory (RSA 2048, SHA-256,
valid for 825 days). Safe to run on every server start: it no-ops when both
files form a valid matching pair, so the certificate is generated once and
reused until you delete the files.

The certificate is self-signed with CN = this machine's hostname and a
SubjectAlternativeName covering "localhost", the hostname, and every
non-loopback IPv4 of this machine — the trust check of a browser finds a
matching SAN regardless of which address is used to connect. Because it is
self-signed, a browser shows a one-time certificate warning that must be
accepted. The phone app does not use the SAN: it compares the fingerprint of
the certificate with the one in the pairing QR code.

Standalone on purpose: it imports neither streamlit nor utils, so it can run
before the app's dependencies are fully checked out. The `cryptography`
import is deferred into the generation function and only needed when a new
certificate is actually created (the system Python 3.12.10 ships it, and the
.venv uses system-site-packages).
"""

import ipaddress
import os
import socket
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from app_paths import state_dir

CERT_DIR  = os.path.join(state_dir(), "certs")
CERT_FILE = os.path.join(CERT_DIR, "cert.pem")
KEY_FILE  = os.path.join(CERT_DIR, "key.pem")
_CERT_LOCK = threading.Lock()


@contextmanager
def _generation_lock(cert_dir):
    """Hold an OS lock; the operating system releases it after a crash."""
    lock_path = os.path.join(cert_dir, ".cert-generation.lock")
    os.makedirs(cert_dir, exist_ok=True)
    with open(lock_path, "a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            if not os.path.getsize(lock_path):
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    import time
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _cert_paths():
    # The desktop launcher names the folder, so that its own process and the
    # sync API use the same certificate.
    directory = (os.environ.get("EXPENSE_TRACKER_CERT_DIR")
                 or os.path.join(os.path.abspath(os.path.expandvars(os.path.expanduser(
                     os.environ.get("EXPENSE_TRACKER_DATA_DIR") or state_dir()))), "certs"))
    return directory, os.path.join(directory, "cert.pem"), os.path.join(directory, "key.pem")


def _complete_pair(cert_file, key_file):
    try:
        if os.path.getsize(cert_file) <= 0 or os.path.getsize(key_file) <= 0:
            return False
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        with open(cert_file, "rb") as stream:
            certificate = x509.load_pem_x509_certificate(stream.read())
        with open(key_file, "rb") as stream:
            private_key = serialization.load_pem_private_key(stream.read(), password=None)
        return certificate.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ) == private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    except (OSError, ValueError, TypeError):
        return False


def _host_ips():
    """Every non-loopback IPv4 of this machine, best effort."""
    ips = set()
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    try:
        # Best-effort hint of the primary outbound interface.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        pass
    return sorted(ips)


def ensure_cert():
    """Create the self-signed cert/key pair if missing; return their paths.

    No-op only when both files are present, parseable, and key-matched, so this
    can be called on every server start without reusing a broken pair.
    """
    cert_dir, cert_file, key_file = _cert_paths()
    with _CERT_LOCK:
        with _generation_lock(cert_dir):
            if _complete_pair(cert_file, key_file):
                return cert_file, key_file
            # The lock is held now, so an interrupted prior generation can be
            # repaired safely.  Never inspect or remove the pair before lock
            # ownership: another process may still be writing it.
            for path in (cert_file, key_file):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
            return _generate_cert(cert_dir, cert_file, key_file)


def cert_fingerprint():
    """SHA-256 of the certificate (DER), as 64 hex digits."""
    import hashlib
    import ssl
    cert_file, _key_file = ensure_cert()
    with open(cert_file, encoding="ascii") as stream:
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(stream.read())).hexdigest()


def _generate_cert(cert_dir, cert_file, key_file):

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        raise SystemExit(
            "make_cert.py needs the 'cryptography' package to generate a "
            "certificate.\nInstall it with:  pip install cryptography"
        )

    hostname = socket.gethostname()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])

    san = [x509.DNSName("localhost"), x509.DNSName(hostname)]
    for ip in _host_ips():
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass  # skip anything that isn't a parseable IP

    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)  # self-signed
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)

    key_fd, key_tmp = tempfile.mkstemp(prefix="key-", suffix=".tmp", dir=cert_dir)
    cert_fd, cert_tmp = tempfile.mkstemp(prefix="cert-", suffix=".tmp", dir=cert_dir)
    try:
        with os.fdopen(key_fd, "wb") as f:
            f.write(key_pem); f.flush(); os.fsync(f.fileno())
        with os.fdopen(cert_fd, "wb") as f:
            f.write(cert_pem); f.flush(); os.fsync(f.fileno())
        os.replace(key_tmp, key_file)
        os.replace(cert_tmp, cert_file)
    finally:
        for temporary in (key_tmp, cert_tmp):
            try:
                os.remove(temporary)
            except FileNotFoundError:
                pass

    # Best-effort restrictive permissions for the private key (a no-op on
    # most Windows setups, but correct where the FS honours it).
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass

    return cert_file, key_file


if __name__ == "__main__":
    cert_file, key_file = ensure_cert()
    print(f"Certificate: {cert_file}")
    print(f"Private key: {key_file}")
