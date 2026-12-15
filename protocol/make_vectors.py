"""Generate v1 *public test data* only. Never use these fixed keys/nonces for real clips."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def b64(data):
    return base64.b64encode(data).decode('ascii')


def url(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def sha(data):
    return hashlib.sha256(data).digest()


def png_chunk(tag, body):
    return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))


def vectors():
    raw = bytes(range(32))
    key = sha(b'clipturn/enc/v1:' + raw)
    token = url(sha(b'clipturn/auth/v1:' + raw))
    result = {
        'pairingCode': 'ct1.' + url(raw),
        'token': token,
        'authDigestHex': sha(token.encode('ascii')).hex(),
        'encryptionKeyHex': key.hex(),
        'items': [],
    }
    png = (b'\x89PNG\r\n\x1a\n'
           + png_chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 6, 0, 0, 0))
           + png_chunk(b'IDAT', zlib.compress(bytes([0, 135, 101, 240, 255])))
           + png_chunk(b'IEND', b''))
    for i, (kind, media, payload) in enumerate((
        (1, 'text/plain', 'Буфер ↔ BuferTURN 🟣\n'.encode('utf-8')),
        (2, 'image/png', png),
    )):
        item_id = f'00112233-4455-4677-8899-aabbccddee0{i}'
        nonce = bytes(range(12 * i, 12 * i + 12))
        aad = ('clipturn/v1/' + item_id).encode('ascii')
        sealed = nonce + AESGCM(key).encrypt(nonce, bytes([kind]) + payload, aad)
        result['items'].append({
            'id': item_id, 'kind': kind, 'mime': media,
            'payloadBase64': b64(payload), 'nonceHex': nonce.hex(),
            'envelopeBase64': b64(sealed), 'size': len(sealed),
        })
    return result


if __name__ == '__main__':
    Path(__file__).with_name('vectors.json').write_text(
        json.dumps(vectors(), indent=2) + '\n', encoding='utf-8')
