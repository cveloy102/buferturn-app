package io.buferturn.app;

import static io.buferturn.app.Wire.*;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.UUID;

/** No redirects, retries, disk cache, cookies or credentials in URLs. */
final class Relay {
    interface Connector { HttpURLConnection connect(URL url) throws IOException; }
    private final Pair pair;
    private final Connector connector;

    Relay(Pair config) {
        this(config, url -> (HttpURLConnection) url.openConnection());
    }
    Relay(Pair config, Connector connector) {
        this.pair = config;
        this.connector = connector;
    }

    void activate(Enrollment enrollment) throws Exception {
        if (enrollment.device != pair) throw new IllegalArgumentException();
        request("PUT","/v1/device",pair.digest.getBytes(java.nio.charset.StandardCharsets.US_ASCII),
                0,enrollment.inviteToken);
    }
    byte[] snapshot() throws Exception {
        return request("GET", "", null, 32768);
    }
    Payload fetch(Item item) throws Exception {
        byte[] body = request("GET", "/" + id(item.id), null, item.size);
        if (body.length != item.size) throw new IOException("Incomplete item");
        return pair.decrypt(item.id, body);
    }
    void send(Payload value) throws Exception {
        String id = UUID.randomUUID().toString();
        request("PUT", "/" + id, pair.encrypt(id,value), 0);
    }
    void remove(Item item) throws Exception {
        request("DELETE", "/" + id(item.id), null, 0);
    }

    static final class Status extends IOException {
        final int code;
        Status(int code) { this.code = code; }
    }

    private byte[] request(String method, String path, byte[] payload, int limit) throws Exception {
        return request(method,"/v1/clips" + path,payload,limit,pair.token);
    }
    private byte[] request(String method,String path,byte[] payload,int limit,String bearer) throws Exception {
        HttpURLConnection conn = connector.connect(java.net.URI.create(pair.base + path).toURL());
        try {
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(10000);
            conn.setReadTimeout(20000);
            conn.setRequestMethod(method);
            conn.setRequestProperty("Authorization", "Bearer " + bearer);
            conn.setRequestProperty("Accept-Encoding", "identity");
            conn.setRequestProperty("Cache-Control", "no-store");
            if (payload != null) {
                conn.setDoOutput(true);
                conn.setFixedLengthStreamingMode(payload.length);
                conn.setRequestProperty("Content-Type","application/octet-stream");
                try (OutputStream out = conn.getOutputStream()) { out.write(payload); }
            }
            int code = conn.getResponseCode();
            if (limit == 0) {
                if (code != 204 && !(code == 201 && "PUT".equals(method))) throw new Status(code);
                return null;
            }
            if (code != 200) throw new Status(code);
            if (conn.getContentLengthLong() > limit) throw new IOException("Too large");
            try (InputStream input = conn.getInputStream()) {
                return read(input,limit);
            }
        } finally {
            conn.disconnect();
        }
    }
}
