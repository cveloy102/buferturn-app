package io.buferturn.app;

import static java.nio.charset.StandardCharsets.US_ASCII;
import static java.nio.charset.StandardCharsets.UTF_8;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** v1 binary protocol. Does not depend on Android; exercised by the JVM smoke test. */
final class Wire {
    static final int TEXT = 1, PNG = 2, MAX = 5 * 1024 * 1024, OVERHEAD = 29;
    static final int COUNT = 50, QUOTA = 25 * 1024 * 1024;
    static final long TTL = 7L * 24 * 60 * 60 * 1000;
    private static final Pattern ID = Pattern.compile("[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}");
    private static final Pattern CODE = Pattern.compile("(?:ct1|ct2|dt2)\\.[A-Za-z0-9_-]{43}");

    static boolean hasCode(CharSequence value) {
        if (value == null) return false;
        int offset = 0;
        while (offset < value.length() && Character.isWhitespace(value.charAt(offset))) offset++;
        if (offset + 4 <= value.length()) {
            String prefix = value.subSequence(offset,offset+4).toString();
            if ("ct1.".equals(prefix) || "ct2.".equals(prefix) || "dt2.".equals(prefix)) return true;
        }
        return CODE.matcher(value).find();
    }
    private static final byte[] PNG_MAGIC = {(byte)137,80,78,71,13,10,26,10};
    static String id(String value) {
        if (value == null || !ID.matcher(value).matches()) throw new IllegalArgumentException("Invalid id");
        return value;
    }

    static final class Item {
        final String id;
        final long createdAt;
        final int size, kind;
        Item(String id, long createdAt, int size, int kind) {
            this.id = id(id);
            if (createdAt < 1 || createdAt > 253402300799999L || size <= OVERHEAD || size > MAX + OVERHEAD)
                throw new IllegalArgumentException();
            this.createdAt = createdAt;
            this.size = size;
            this.kind = kind; // 0 for remote metadata. The server doesn't see the type.
        }
    }

    static final class Payload {
        final int kind;
        final byte[] bytes;
        Payload(int kind, byte[] bytes) throws IOException {
            if (bytes.length == 0 || bytes.length > MAX) throw new IOException("Invalid payload size");
            if (kind == TEXT) {
                for (byte b : bytes) if (b == 0) throw new IOException("NUL in text");
                if (hasCode(UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes))))
                    throw new IOException("Protected item"); // strict UTF-8 and no credentials, including imports
            } else if (kind == PNG) {
                if (bytes.length < 33 || !Arrays.equals(Arrays.copyOf(bytes,8), PNG_MAGIC))
                    throw new IOException("Not PNG");
                ByteBuffer png = ByteBuffer.wrap(bytes);
                int width = png.getInt(16), height = png.getInt(20);
                if (png.getInt(8) != 13 || png.getInt(12) != 0x49484452 ||
                        width <= 0 || height <= 0 || width > 8192 || height > 8192 ||
                        (long) width * height > 12_500_000) throw new IOException("Invalid dimensions");
                boolean pixels = false, end = false;
                for (int p = 8; p <= bytes.length - 12;) {
                    int length = png.getInt(p), type = png.getInt(p + 4);
                    if (length < 0 || length > bytes.length - p - 12 || type == 0x6163544c)
                        throw new IOException("Invalid PNG chunk or animation");
                    java.util.zip.CRC32 crc = new java.util.zip.CRC32();
                    crc.update(bytes,p + 4,length + 4);
                    if ((int)crc.getValue() != png.getInt(p + length + 8)) throw new IOException("Bad CRC");
                    p += length + 12;
                    if (type == 0x49444154) pixels = true;
                    if (type == 0x49454e44) {
                        end = length == 0 && p == bytes.length;
                        break;
                    }
                }
                if (!pixels || !end) throw new IOException("Incomplete PNG");
            } else throw new IOException("Unsupported type");
            this.kind = kind;
            this.bytes = bytes;
        }
        byte[] encode() {
            byte[] out = new byte[bytes.length + 1];
            out[0] = (byte) kind;
            System.arraycopy(bytes, 0, out, 1, bytes.length);
            return out;
        }
        static Payload text(String value) throws IOException {
            if (value == null || value.length() > MAX || hasCode(value)) throw new IOException();
            // The one-shot String.getBytes overload silently replaces unpaired UTF-16 surrogates.
            ByteBuffer encoded = UTF_8.newEncoder().encode(java.nio.CharBuffer.wrap(value));
            if (encoded.remaining() > MAX) throw new IOException("Text too long");
            byte[] data = new byte[encoded.remaining()];
            encoded.get(data);
            return new Payload(TEXT,data);
        }
        static Payload parse(byte[] value) throws IOException {
            if (value.length < 2) throw new IOException();
            return new Payload(value[0], Arrays.copyOfRange(value, 1, value.length));
        }
    }

    static final class Pair {
        final String base, token, digest;
        final SecretKey key;
        static String normalizeAddress(String address) {
            if (address == null || address.length() > 1024 || hasCode(address))
                throw new IllegalArgumentException();
            URI uri = URI.create(address);
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null || uri.getRawAuthority().endsWith(":") ||
                uri.getRawUserInfo() != null || uri.getRawFragment() != null || uri.getRawQuery() != null ||
                uri.getPort() == 0 || uri.getPort() > 65535 ||
                !uri.getRawPath().matches("(/[A-Za-z0-9._~-]+)*/?") || uri.getRawPath().matches(".*/[.]{1,2}(/.*)?"))
                throw new IllegalArgumentException();
            return address.replaceFirst("/$", "");
        }
        Pair(String address, String deviceCode) throws Exception {
            this.base = normalizeAddress(address);
            String[] parts = segments(deviceCode,"dt2");
            token = base64(derive("clipturn/auth/v1:",parts[1]));
            digest = fingerprint(token);
            key = new SecretKeySpec(derive("clipturn/enc/v1:",parts[0]),"AES");
        }
        private static String[] segments(String code, String expected) {
            if (code == null || code.length() != 91 || !code.startsWith(expected + ".") ||
                    code.charAt(47) != '.') throw new IllegalArgumentException();
            String seed = code.substring(4,47), proof = code.substring(48);
            if (seed.equals(proof)) throw new IllegalArgumentException("Expected independent secrets");
            return new String[]{seed,proof};
        }
        private static byte[] derive(String prefix, String part) throws Exception {
            byte[] raw = Base64.getUrlDecoder().decode(part);
            try {
                if (raw.length != 32 || !base64(raw).equals(part)) throw new IllegalArgumentException();
                MessageDigest hash = MessageDigest.getInstance("SHA-256");
                hash.update(prefix.getBytes(US_ASCII));
                return hash.digest(raw);
            } finally { Arrays.fill(raw,(byte)0); }
        }
        private static String fingerprint(String bearer) throws Exception {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(bearer.getBytes(US_ASCII));
            StringBuilder hex = new StringBuilder(64);
            for (byte b : digest) {
                hex.append(Character.forDigit((b & 255) >>> 4,16));
                hex.append(Character.forDigit(b & 15,16));
            }
            return hex.toString();
        }
        private static String base64(byte[] data) {
            return Base64.getUrlEncoder().withoutPadding().encodeToString(data);
        }
        byte[] encrypt(String id, Payload value) throws Exception {
            return seal(key, "clipturn/v1/" + id(id), value.encode());
        }
        Payload decrypt(String id, byte[] data) throws Exception {
            if (data.length > MAX + OVERHEAD) throw new IOException();
            return Payload.parse(open(key, "clipturn/v1/" + id(id), data));
        }
    }

    /** Separate the shared encryption secret E, one-use invitation I and
     * independent on-device credential D. Only I-derived bearer and the D
     * fingerprint may enter the enrollment HTTP request. */
    static final class Enrollment {
        final Pair device;
        final String deviceCode, inviteToken, retryDigest;

        static Enrollment begin(String address, String invitation) throws Exception {
            String[] parts = Pair.segments(invitation,"ct2");
            byte[] random = new byte[32];
            new SecureRandom().nextBytes(random);
            try {
                String deviceCode = "dt2." + parts[0] + "." + Pair.base64(random);
                String inviteToken = Pair.base64(Pair.derive("clipturn/pair/v2:",parts[1]));
                return new Enrollment(address,deviceCode,inviteToken);
            } finally { Arrays.fill(random,(byte)0); }
        }

        private Enrollment(String address,String deviceCode,String inviteToken) throws Exception {
            this.device = new Pair(address,deviceCode);
            this.deviceCode = deviceCode;
            this.inviteToken = inviteToken;
            this.retryDigest = Pair.fingerprint(inviteToken);
        }

        Enrollment resume(String saved) throws Exception {
            if (!saved.startsWith(deviceCode.substring(0,48))) throw new IOException("Group key changed");
            return new Enrollment(device.base,saved,inviteToken);
        }
    }

    // Let the provider generate a fresh GCM nonce (required by Android Keystore).
    static byte[] seal(SecretKey key, String aad, byte[] plaintext) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        byte[] iv = cipher.getIV();
        if (iv.length != 12) throw new IOException("Bad IV length");
        cipher.updateAAD(aad.getBytes(US_ASCII));
        byte[] body = cipher.doFinal(plaintext);
        return ByteBuffer.allocate(iv.length + body.length).put(iv).put(body).array();
    }

    static byte[] open(SecretKey key, String aad, byte[] data) throws Exception {
        if (data.length < 29) throw new IOException();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Arrays.copyOf(data,12)));
        cipher.updateAAD(aad.getBytes(US_ASCII));
        return cipher.doFinal(data,12,data.length - 12);
    }

    static byte[] read(InputStream input, int limit) throws IOException {
        if (input == null || limit <= 0 || limit > MAX + OVERHEAD) throw new IOException();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        int n;
        while ((n = input.read(buffer)) != -1) {
            if (n > limit - out.size()) throw new IOException("Too large");
            out.write(buffer,0,n);
        }
        return out.toByteArray();
    }
}
