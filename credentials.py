"""Create the certificate and token that keep NOCA's controller private to this laptop."""
import datetime, ipaddress, os, secrets, subprocess
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "creds")
if os.path.exists(os.path.join(folder, "token")):
    raise SystemExit("creds already exist, keeping them")
os.makedirs(folder, exist_ok=True)
subprocess.run(["icacls", folder, "/inheritance:r", "/grant:r", os.environ["USERNAME"] + ":(OI)(CI)F"], check=True, capture_output=True)
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256()))
with open(os.path.join(folder, "server-key.pem"), "wb") as f:
    f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
with open(os.path.join(folder, "server-cert.pem"), "wb") as f:
    f.write(cert.public_bytes(serialization.Encoding.PEM))
with open(os.path.join(folder, "token"), "w") as f:
    f.write(secrets.token_urlsafe(32) + "\n")
print("creds created")
