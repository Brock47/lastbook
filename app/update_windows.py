"""Update now, on Windows: download the published installer, check it, then open it.

Nothing here runs until the person presses Update now, and the button stays off until installer recovery and signed QA
pass (ENABLED below). While it is off, About keeps Open download page, as it does today.

When the button is on, a press (POST /api/update/now, engine/update.py) does this and nothing earlier:
  - one GET of the same app-v1.json the check uses, through engine/setup/download.py,
  - the windows entry's own url, size and sha256, for https://downloads.lastbook.org/Lastbook-<version>-Setup.exe only,
  - a download of that file into %LOCALAPPDATA%\\Lastbook\\updates\\,
  - the size and SHA-256 must match the feed,
  - a timestamped Authenticode signature whose signer is PUBLISHER (not a certificate thumbprint),
  - then the existing Setup window, with no /S. Install and Open Lastbook stay the installer's own buttons.
A failed check deletes the file and does not start it. Lastbook keeps running.

PUBLISHER is a placeholder. Maintainers set it to the release signer's certificate subject (or its CN) before turning
ENABLED on. WinVerifyTrust asks for no network: revocation is not fetched, and URL retrieval is cache-only.
"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import traceback
import urllib.parse
from pathlib import Path

from engine import update
from engine.setup import download

# The Windows button. Leave this false until the installer keeps the previous app when a copy fails (docs/UPDATE-NOW-WINDOWS.md)
# and a signed build has been checked. True also needs PUBLISHER and a Windows app.
ENABLED = False

# Maintainers: the Authenticode signer's identity, the certificate subject or its CN, the same one on each release.
# Not a certificate thumbprint. Those change with every short-lived signing certificate. Empty refuses every installer.
PUBLISHER = ''  # PLACEHOLDER

HOST = 'downloads.lastbook.org'
NOT_READY = 'This copy of Lastbook cannot update itself. Use the download page instead.'
MISMATCH = 'This installer does not match the published update. It was not opened.'
UNSIGNED = 'This installer is not signed for Lastbook. It was not opened.'
CANCELLED = 'The download was cancelled. Lastbook was not changed.'
# Well under a library pack, and above the installers published so far (about 105 MB).
MAX_INSTALLER = 1024 ** 3
# Countersignature OIDs: Authenticode's PKCS#7 countersignature, and the RFC 3161 one signtool /tr writes.
TIMESTAMP_OIDS = ('1.2.840.113549.1.9.6', '1.3.6.1.4.1.311.3.3.1')
THUMBPRINT = re.compile(r'^[0-9a-f]{40}$|^[0-9a-f]{64}$')
CN = re.compile(r'(?:^|,)\s*CN=("[^"]*"|[^,]*)', re.I)

WTD_UI_NONE = 2
WTD_REVOKE_NONE = 0
WTD_CHOICE_FILE = 1
WTD_STATEACTION_VERIFY = 1
WTD_STATEACTION_CLOSE = 2
WTD_CACHE_ONLY_URL_RETRIEVAL = 0x00001000   # no network from the signature check
# Not set: WTD_LIFETIME_SIGNING_FLAG (0x800) would accept an expired certificate that has no timestamp.


class Refused(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def installer_name(version):
    return f'Lastbook-{version}-Setup.exe'


def updates_dir():
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(local) / 'Lastbook' / 'updates'


def _norm(value):
    return re.sub(r'\s+', ' ', (value or '').strip()).casefold()


def _cn(subject):
    found = CN.search(subject or '')
    if not found:
        return ''
    value = found.group(1).strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return _norm(value)


def _thumbprint(value):
    compact = re.sub(r'\s+', '', _norm(value))
    return bool(THUMBPRINT.match(compact)) and re.fullmatch(r'[0-9a-f ]+', _norm(value)) is not None


def publisher_configured(value):
    """A subject or CN maintainers can keep across certificates. A thumbprint is not one."""
    return bool(_norm(value)) and not _thumbprint(value)


def publisher_matches(subject, publisher):
    """The signer's subject, or its CN, is the identity maintainers set. A thumbprint never matches."""
    want = _norm(publisher)
    if not publisher_configured(publisher):
        return False
    return _norm(subject) == want or _cn(subject) == want or _norm(subject) == _cn(publisher)


def button_ready():
    """About shows Update now only when all three are true. They are not, in this draft."""
    return bool(ENABLED) and sys.platform == 'win32' and publisher_configured(PUBLISHER)


def url_is_exact(url, version, allowed, product):
    """https://<allowed host>/Lastbook-<version>-Setup.exe and nothing else. The product also refuses another port."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != 'https' or parts.username or parts.password or parts.query or parts.fragment:
        return False
    if parts.hostname not in allowed or parts.path != '/' + installer_name(version):
        return False
    if product and (parts.port not in (None, 443) or parts.netloc != parts.hostname):
        return False
    return True


def parse_offer(doc, current, allowed, product, system=None):
    """The windows installer named by app-v1.json, or Refused. Reads url, size and sha256. The check in engine/update.py does not."""
    if not isinstance(doc, dict) or doc.get('version') != 1 or not isinstance(doc.get('windows'), dict):
        raise Refused('The update information on the download site could not be read. Try again later.')
    entry = doc['windows']
    version, url, size, sha = entry.get('version'), entry.get('url'), entry.get('size'), entry.get('sha256')
    if not update._ver(current or ''):
        raise Refused(NOT_READY)
    if not update._ver(version) or update._ver(version) <= update._ver(current):
        raise Refused('Lastbook is already this version.')
    if not url_is_exact(url, version, allowed, product):
        raise Refused('The update information did not name the Lastbook installer. It was not downloaded.')
    if type(size) is not int or size <= 0 or size > MAX_INSTALLER:
        raise Refused('The update information did not name the Lastbook installer. It was not downloaded.')
    if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', sha):
        raise Refused('The update information did not name the Lastbook installer. It was not downloaded.')
    need = update._ver(entry.get('min_os'))
    have = update._ver(system or '')
    if need and have and have < need:
        raise Refused(f'Version {version} needs Windows {entry["min_os"]} or later.')
    return {'version': version, 'url': url, 'size': size, 'sha256': sha.lower()}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def file_matches(path, size, sha):
    try:
        return path.is_file() and path.stat().st_size == size and _sha256(path) == sha
    except OSError:
        return False


def signature_accept(info, publisher):
    """WinVerifyTrust said the signature is good, a timestamp countersignature is present, and the signer is ours."""
    if not isinstance(info, dict) or info.get('ok') is not True or info.get('timestamped') is not True:
        return False
    return publisher_matches(info.get('subject') or '', publisher)


def _discard(dest):
    dest = Path(dest)
    for path in (dest, Path(str(dest) + '.part'), Path(str(dest) + '.part.json'), Path(str(dest) + '.part.json.tmp')):
        try:
            path.unlink()
        except OSError:
            pass


def launch_installer(path):
    """The published Setup.exe, with the same arguments a person gives it: none. Its window is the confirmation."""
    if sys.platform != 'win32':
        raise OSError('not windows')
    detached, new_group = 0x00000008, 0x00000200
    subprocess.Popen([str(path)], close_fds=True, creationflags=detached | new_group,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def verified_installer(current, folder, *, feed_url=None, allowed=None, context=None, product=None, system=None,
                       publisher=None, inspect=None, launch=None, quit=None, control=None, progress=None):
    """Download and check the feed's installer. Opens it only when every check passes, then asks the app to close.
    Tests pass allowed, inspect and launch. The product passes none of those."""
    product = allowed is None if product is None else product
    allowed = {HOST} if allowed is None else set(allowed)
    feed_url = feed_url or update.METADATA
    publisher = PUBLISHER if publisher is None else publisher
    inspect = inspect or windows_signature
    launch = launch or launch_installer
    control = control or download.Control()
    folder = Path(folder)
    data = download.fetch_small(feed_url, limit=update.MAX_BODY, allowed=allowed, context=context, timeout=15)
    if not data:
        raise Refused('Lastbook could not read the update information. Try again later.')
    try:
        doc = json.loads(data)
    except ValueError:
        raise Refused('The update information on the download site could not be read. Try again later.')
    if system is None and sys.platform == 'win32':
        system = update.os_version()
    offer = parse_offer(doc, current, allowed, product, system)
    dest = folder / installer_name(offer['version'])
    _discard(dest)
    try:
        try:
            download.Download(offer['url'], dest, offer['size'], offer['sha256'], control,
                              progress=progress or (lambda d, t, p: None), allowed=allowed, context=context).run()
            matched = file_matches(dest, offer['size'], offer['sha256'])
            if not matched or not signature_accept(inspect(dest), publisher):
                raise Refused(MISMATCH if not matched else UNSIGNED)
        except download.Stopped:
            raise Refused(CANCELLED)
        except download.BadChecksum:
            raise Refused(MISMATCH)
        except download.Failed as failure:
            raise Refused(failure.message)
    except BaseException:
        _discard(dest)
        raise
    try:
        launch(dest)
    except Exception:
        traceback.print_exc()
        _discard(dest)
        raise Refused('Lastbook could not open the installer. Use the download page instead.')
    if quit:
        quit()
    return dest


# ------------------------------------------------------------------------------------------------ Authenticode on Windows --

class _GUID(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16), ('Data3', ctypes.c_uint16), ('Data4', ctypes.c_ubyte * 8)]


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', ctypes.c_uint32), ('pbData', ctypes.c_void_p)]


class _Algorithm(ctypes.Structure):
    _fields_ = [('pszObjId', ctypes.c_char_p), ('Parameters', _Blob)]


class _SignerHead(ctypes.Structure):
    """Issuer and serial of CMSG_SIGNER_INFO. The rest of that struct is not read."""
    _fields_ = [('dwVersion', ctypes.c_uint32), ('Issuer', _Blob), ('SerialNumber', _Blob)]


class _Attribute(ctypes.Structure):
    _fields_ = [('pszObjId', ctypes.c_char_p), ('cValue', ctypes.c_uint32), ('rgValue', ctypes.c_void_p)]


class _Attributes(ctypes.Structure):
    _fields_ = [('cAttr', ctypes.c_uint32), ('rgAttr', ctypes.POINTER(_Attribute))]


class _FindInfo(ctypes.Structure):
    """The leading CERT_INFO members CertFindCertificateInStore reads for CERT_FIND_SUBJECT_CERT."""
    _fields_ = [('dwVersion', ctypes.c_uint32), ('SerialNumber', _Blob), ('SignatureAlgorithm', _Algorithm), ('Issuer', _Blob)]


class _WinTrustFile(ctypes.Structure):
    _fields_ = [('cbStruct', ctypes.c_uint32), ('pcwszFilePath', ctypes.c_wchar_p), ('hFile', ctypes.c_void_p),
                ('pgKnownSubject', ctypes.c_void_p)]


class _WinTrustData(ctypes.Structure):
    _fields_ = [('cbStruct', ctypes.c_uint32), ('pPolicyCallbackData', ctypes.c_void_p), ('pSIPClientData', ctypes.c_void_p),
                ('dwUIChoice', ctypes.c_uint32), ('fdwRevocationChecks', ctypes.c_uint32), ('dwUnionChoice', ctypes.c_uint32),
                ('pFile', ctypes.c_void_p), ('dwStateAction', ctypes.c_uint32), ('hWVTStateData', ctypes.c_void_p),
                ('pwszURLReference', ctypes.c_void_p), ('dwProvFlags', ctypes.c_uint32), ('dwUIContext', ctypes.c_uint32),
                ('pSignatureSettings', ctypes.c_void_p)]


_ACTION = _GUID(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))


def _msg_bytes(crypt, msg, param):
    size = ctypes.c_uint32(0)
    crypt.CryptMsgGetParam(msg, param, 0, None, ctypes.byref(size))
    if not size.value or size.value > 1 << 20:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if not crypt.CryptMsgGetParam(msg, param, 0, buf, ctypes.byref(size)):
        return None
    return buf


def _timestamped(crypt, msg):
    buf = _msg_bytes(crypt, msg, 10)   # CMSG_SIGNER_UNAUTH_ATTR_PARAM
    if buf is None:
        return False
    try:
        attrs = _Attributes.from_buffer(buf)
        count = min(attrs.cAttr, 32)
        for i in range(count):
            oid = attrs.rgAttr[i].pszObjId
            if oid and oid.decode('ascii', 'replace') in TIMESTAMP_OIDS:
                return True
    except (OSError, UnicodeError, ValueError):
        return False
    return False


def _subject(crypt, store, signer):
    head = _SignerHead.from_buffer(signer)
    find = _FindInfo()
    find.SerialNumber = head.SerialNumber
    find.Issuer = head.Issuer
    ctx = crypt.CertFindCertificateInStore(store, 0x00010001, 0, 0x000B0000, ctypes.byref(find), None)
    if not ctx:
        return ''
    try:
        kind = ctypes.c_uint32(3)   # CERT_X500_NAME_STR, with CERT_NAME_RDN_TYPE below
        buf = ctypes.create_unicode_buffer(2048)
        n = crypt.CertGetNameStringW(ctx, 2, 0, ctypes.byref(kind), buf, len(buf))
        return buf.value if n > 1 else ''
    finally:
        crypt.CertFreeCertificateContext(ctx)


def _trust(path):
    """0 when Windows accepts the signature. Cache-only: this call does not fetch revocation or a timestamp server."""
    wintrust = ctypes.WinDLL('wintrust', use_last_error=True)
    wintrust.WinVerifyTrust.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(_WinTrustData)]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    info = _WinTrustFile()
    info.cbStruct = ctypes.sizeof(info)
    info.pcwszFilePath = info.path = str(path)   # kept on the struct: a temporary wide string would not survive the call
    data = _WinTrustData()
    data.cbStruct = ctypes.sizeof(data)
    data.dwUIChoice = WTD_UI_NONE
    data.fdwRevocationChecks = WTD_REVOKE_NONE
    data.dwUnionChoice = WTD_CHOICE_FILE
    data.pFile = ctypes.cast(ctypes.pointer(info), ctypes.c_void_p)
    data.dwStateAction = WTD_STATEACTION_VERIFY
    data.dwProvFlags = WTD_CACHE_ONLY_URL_RETRIEVAL
    status = wintrust.WinVerifyTrust(None, ctypes.byref(_ACTION), ctypes.byref(data))
    data.dwStateAction = WTD_STATEACTION_CLOSE
    wintrust.WinVerifyTrust(None, ctypes.byref(_ACTION), ctypes.byref(data))
    return status


def _win32_signature(path):
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    crypt.CryptQueryObject.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                                       ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    crypt.CryptQueryObject.restype = ctypes.c_int
    crypt.CryptMsgGetParam.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    crypt.CryptMsgGetParam.restype = ctypes.c_int
    crypt.CertFindCertificateInStore.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    crypt.CertFindCertificateInStore.restype = ctypes.c_void_p
    crypt.CertGetNameStringW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    crypt.CertGetNameStringW.restype = ctypes.c_uint32
    crypt.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
    crypt.CertFreeCertificateContext.restype = ctypes.c_int
    store, msg = ctypes.c_void_p(), ctypes.c_void_p()
    enc = ctypes.c_uint32()
    content, fmt = ctypes.c_uint32(), ctypes.c_uint32()
    # CERT_QUERY_OBJECT_FILE, CERT_QUERY_CONTENT_FLAG_PKCS7_SIGNED_EMBED, CERT_QUERY_FORMAT_FLAG_BINARY
    if not crypt.CryptQueryObject(1, str(path), 1 << 10, 1 << 1, 0, ctypes.byref(enc), ctypes.byref(content), ctypes.byref(fmt),
                                  ctypes.byref(store), ctypes.byref(msg), None):
        return {'ok': False, 'timestamped': False, 'subject': ''}
    try:
        signer = _msg_bytes(crypt, msg, 6)   # CMSG_SIGNER_INFO_PARAM
        subject = _subject(crypt, store, signer) if signer is not None else ''
        return {'ok': _trust(path) == 0, 'timestamped': _timestamped(crypt, msg), 'subject': subject}
    finally:
        if msg.value:
            crypt.CryptMsgClose(msg)
        if store.value:
            crypt.CertCloseStore(store, 0)


def windows_signature(path):
    """{'ok', 'timestamped', 'subject'} from this Windows install, or a refusal everywhere else. No network."""
    if sys.platform != 'win32':
        return {'ok': False, 'timestamped': False, 'subject': ''}
    try:
        return _win32_signature(Path(path).resolve())
    except Exception:
        traceback.print_exc()
        return {'ok': False, 'timestamped': False, 'subject': ''}


class Native:
    """engine/update.py's NATIVE on Windows. ready() stays false while ENABLED is off, so the button is not offered."""

    def __init__(self, quit):
        self.quit = quit
        self.error = None
        self._lock = threading.Lock()
        self._busy = False

    def ready(self):
        return button_ready() and self.error is None

    def status(self):
        return {'ready': self.ready(), 'error': self.error}

    def begin(self):
        if not button_ready():
            return {'error': self.error or NOT_READY}
        with self._lock:
            if self._busy:
                return {'started': True}
            self._busy = True
            self.error = None
        threading.Thread(target=self._run, daemon=True, name='update-windows').start()
        return {'started': True}

    def _run(self):
        try:
            verified_installer(update.app_version(), updates_dir(), quit=self.quit)
        except Refused as refused:
            self.error = refused.message
        except Exception as exc:
            traceback.print_exc()
            self.error = f'The updater could not start ({type(exc).__name__}). Use the download page instead.'
        finally:
            with self._lock:
                self._busy = False


def configure(update_module, quit):
    """app/shell_windows.py, before the window is shown. Registers the updater. The button stays off until button_ready()."""
    update_module.NATIVE = Native(quit)
    return update_module.NATIVE
