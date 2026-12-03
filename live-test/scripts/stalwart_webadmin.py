"""Open Stalwart's admin page on this PC: https://stalwart.localhost/admin (4 Dec).

After its first set-up Stalwart believes its address is https://mail.<domain> and accepts its sign-in page only
from there; opened at http://localhost:38090 the page is refused with "Unknown client id". This gives Stalwart a
local address a browser can really open, https://stalwart.localhost (every browser sends *.localhost to this
PC), with a self-made certificate for it (Stalwart serves the admin pages over https only). The browser warns once
about the certificate: Advanced -> Proceed. The app is not affected: it always talks to Stalwart over its internal
address (http://stalwart:8080) and rewrites the address Stalwart advertises.

Runs INSIDE the api container (it has httpx and cryptography; this PC needs nothing), fed through stdin:

    Get-Content live-test\\scripts\\stalwart_webadmin.py | docker exec -i kxuser-api-1 python - admin:live-test-admin
    docker @dc up -d stalwart        # publishes port 443 (live.yml) and restarts Stalwart with the new address

Then open https://stalwart.localhost/admin and sign in as admin / live-test-admin. Safe to run again (an
existing stalwart.localhost certificate is kept). Tested 4 Dec on a throwaway Stalwart v1.1.1: before, the sign-in
answered "Unknown client id"; after, "authenticated".
"""

import datetime
import sys

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

URL = "http://stalwart:8080/jmap"  # the stack's own name for Stalwart, inside its Docker network
NAME = "stalwart.localhost"
USER, PWD = (sys.argv[1] if len(sys.argv) > 1 else "admin:live-test-admin").split(":", 1)


def call(*calls: list) -> list:
    body = {"using": ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"], "methodCalls": list(calls)}
    r = httpx.post(URL, auth=(USER, PWD), json=body, timeout=30)
    r.raise_for_status()
    return r.json()["methodResponses"]


def self_signed() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, NAME)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(NAME)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem_key = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode(), pem_key.decode()


listed = call(["x:Certificate/get", {"ids": None, "properties": ["id", "subjectAlternativeNames"]}, "a"])
mine = [c["id"] for c in listed[0][1]["list"] if NAME in (c.get("subjectAlternativeNames") or {})]
if mine:
    cert_id = mine[0]
    print(f"certificate for {NAME}: already there")
else:
    cert_pem, key_pem = self_signed()
    made = call(["x:Certificate/set", {"create": {"c1": {
        "certificate": {"@type": "Text", "value": cert_pem},
        "privateKey": {"@type": "Text", "secret": key_pem},
    }}}, "b"])[0][1]
    if "c1" not in (made.get("created") or {}):
        sys.exit(f"Stalwart refused the certificate: {made.get('notCreated')}")
    cert_id = made["created"]["c1"]["id"]
    print(f"certificate for {NAME}: made (self-signed, 825 days)")
done = call(["x:SystemSettings/set", {"update": {"singleton": {
    "defaultCertificateId": cert_id,
    "services/jmap/hostname": NAME,
}}}, "c"])[0][1]
if "singleton" not in (done.get("updated") or {}):
    sys.exit(f"Stalwart refused the address: {done.get('notUpdated')}")
print(f"Stalwart's web address is now https://{NAME}.")
print("Now: docker @dc up -d stalwart   (opens port 443 and restarts Stalwart), then https://stalwart.localhost/admin")
