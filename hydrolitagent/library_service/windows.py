"""Local Windows vault binding and private, per-user TLS material."""

import ipaddress
import json
import os
import secrets
import stat
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from hydrolitagent._config import resolve_literature_root
from hydrolitagent.common import Problem
from hydrolitagent.storage.local import Local
from hydrolitagent.topics import vault
from hydrolitagent.topics.config import is_redirected

from .auth import Registry
from .catalog import Library
from .context import is_hex


class WindowsLocal(Local):
    def marker(self):
        # No marker file or other state is written into the user's synced vault.
        root = self.root
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise Problem("UNSAFE_PATH")
        info = root.stat()
        self._same_root(info)
        if not stat.S_ISDIR(info.st_mode) or not info.st_ino:
            raise Problem("VAULT_UNAVAILABLE")
        topics = root / "topics"
        if not topics.is_dir() or is_redirected(topics):
            raise Problem("TOPICS_NOT_FOUND")
        return f"{info.st_dev}:{info.st_ino}:{info.st_birthtime_ns}"

    def _valid_file(self, path, info, fd):
        import msvcrt

        import win32api
        import win32con
        import win32file

        # Check the actual opened handle, not just the name before open.
        final = win32file.GetFinalPathNameByHandle(msvcrt.get_osfhandle(fd), 0)
        if Path(final.removeprefix("\\\\?\\")) != path:
            return False
        if super()._valid_file(path, info, fd):
            return True
        # Drive for desktop reports zero links on its virtual FAT32 volume.
        if info.st_nlink != 0 or not stat.S_ISREG(info.st_mode):
            return False
        label, _, _, flags, fs = win32api.GetVolumeInformation(path.anchor)
        return (
            label == "Google Drive"
            and fs == "FAT32"
            and not flags & win32con.FILE_SUPPORTS_HARD_LINKS
        )


class WindowsLibrary(Library):
    def _reader(self):
        return WindowsLocal(self.source)

    def binding(self):
        return {"root": str(self.source), "marker": self.marker}


def configured_library():
    choice = vault.resolve(None, resolve_literature_root)
    if not choice.confirmed:
        raise Problem("VAULT_SELECTION_REQUIRED")
    choice.require(writing=False)
    return WindowsLibrary.local(
        choice.root, "local", WindowsLocal(choice.root).marker()
    )


def local_registry(config, library):
    if not isinstance(config, dict) or not is_hex(config.get("token"), 64):
        raise Problem("INVALID_AUTH_CONFIG")
    if config.get("binding") != library.binding() or config.get("vault") != library.vault:
        raise Problem("VAULT_MISMATCH")
    return Registry([
        {
            "id": "windows-desktop",
            "type": "local",
            "enabled": True,
            "token_sha256": sha256(config["token"].encode()).hexdigest(),
        }
    ])


def private_home():
    """Create with a non-inheriting user-only DACL. Never adopt a shared folder."""
    import ntsecuritycon
    import win32api
    import win32con
    import win32file
    import win32security as security
    from win32com.shell import shell, shellcon

    home = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, None, 0))
    home /= "MyLibrary-Read"
    token = security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
    )
    try:
        sid = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()
    user = security.ConvertSidToStringSid(sid)
    acl = f"D:P(A;OICI;FA;;;{user})"
    if not home.exists():
        attrs = security.SECURITY_ATTRIBUTES()
        attrs.SECURITY_DESCRIPTOR = (
            security.ConvertStringSecurityDescriptorToSecurityDescriptor(acl, 1)
        )
        try:
            win32file.CreateDirectory(str(home), attrs)
        except win32api.error as exc:
            if exc.winerror != 183:  # concurrent startup
                raise
    if is_redirected(home) or not home.is_dir() or home.resolve() != home:
        raise Problem("PRIVATE_CONFIG_REQUIRED")
    flags = security.DACL_SECURITY_INFORMATION
    descriptor = security.GetNamedSecurityInfo(
        str(home), security.SE_FILE_OBJECT, flags
    )
    # SDDL can serialize the same SID as an account alias. Compare the
    # protected DACL and its single allow entry directly, including inheritance.
    control, _ = descriptor.GetSecurityDescriptorControl()
    dacl = descriptor.GetSecurityDescriptorDacl()
    inherit = win32con.CONTAINER_INHERIT_ACE | win32con.OBJECT_INHERIT_ACE
    if (
        not control & security.SE_DACL_PROTECTED
        or dacl is None
        or dacl.GetAceCount() != 1
        or dacl.GetAce(0)
        != (
            (security.ACCESS_ALLOWED_ACE_TYPE, inherit),
            ntsecuritycon.FILE_ALL_ACCESS,
            sid,
        )
    ):
        raise Problem("PRIVATE_CONFIG_REQUIRED")
    return home


def provision(home, library):
    """Persist credentials only inside the private directory, under the launcher lock."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    config = home / "client.json"
    binding = library.binding()
    if config.exists():
        saved = json.loads(config.read_bytes())
        if saved["binding"] != binding:
            raise Problem("VAULT_MISMATCH")
        cert = x509.load_pem_x509_certificate(saved["ca_pem"].encode())
        if cert.not_valid_after_utc > datetime.now(UTC) + timedelta(days=1):
            return saved

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "MyLibrary")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    data = {
        "binding": binding,
        "vault": library.vault,
        "token": secrets.token_hex(32),
        "ca_pem": cert.public_bytes(pem).decode("ascii"),
    }
    (home / "server.key").write_bytes(
        key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    (home / "server.crt").write_bytes(cert.public_bytes(pem))
    temp = home / "client.tmp"
    temp.write_text(json.dumps(data), encoding="utf8")
    os.replace(temp, config)
    return data
