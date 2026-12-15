package io.buferturn.app;

import static io.buferturn.app.Wire.*;
import static java.nio.charset.StandardCharsets.UTF_8;

import java.io.*;
import java.net.*;
import java.nio.file.Files;
import java.util.*;
import java.util.regex.*;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;

public final class Check {
    interface Step { void run() throws Exception; }
    static void ensure(boolean ok) {
        if (!ok) throw new AssertionError();
    }
    static void rejects(Step test) {
        try { test.run(); } catch (Exception expected) { return; }
        throw new AssertionError("Expected refusal");
    }

    public static void main(String[] args) throws Exception {
        Scanner input = new Scanner(System.in);
        // Keep the published v1 cipher suite test while ensuring v1 codes
        // are never accepted as device credentials or onboarding input.
        String legacy = input.nextLine();
        ensure(legacy.startsWith("ct1."));
        String part = legacy.substring(4);
        String independent = Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[32]);
        String code = "dt2." + part + "." + independent;
        rejects(() -> new Pair("https://example.invalid","dt2." + part + "." + part));
        rejects(() -> Enrollment.begin("https://example.invalid","ct2." + part + "." + part));
        rejects(() -> new Pair("https://example.invalid",legacy));
        rejects(() -> Payload.text(legacy));
        rejects(() -> Payload.text("  ct2.partial"));
        rejects(() -> Payload.text("dt2.partial"));
        Pair pair = new Pair("https://example.invalid/sync/", code);
        ensure(pair.base.equals("https://example.invalid/sync"));
        Pair authVector = new Pair(pair.base,"dt2." + independent + "." + part);
        ensure(authVector.token.equals(input.nextLine()));
        ensure(HexFormat.of().formatHex(pair.key.getEncoded()).equals(input.nextLine()));
        if ("v2".equals(input.nextLine())) {
            Enrollment enrollment = Enrollment.begin(pair.base,input.nextLine());
            ensure(enrollment.inviteToken.equals(input.nextLine()));
            ensure(enrollment.retryDigest.equals(input.nextLine()));
            Pair active = enrollment.resume(input.nextLine()).device;
            ensure(active.token.equals(input.nextLine()));
            ensure(active.digest.equals(input.nextLine()));
            ensure(HexFormat.of().formatHex(active.key.getEncoded()).equals(input.nextLine()));
            System.out.println("OK: shared invitation and device v2 vectors");
        }
        for (String invalid : List.of("http://x", "https://x#f", "https://x?q", "https://u@x",
                "https://x:0", "https://x:", "https://x:65536", "https://x/" + code, "https://x/..", "https://x/a/../b", "https://x/%2e%2e")) {
            rejects(() -> new Pair(invalid,code));
        }
        ensure(new Pair("https://[::1]:8443/prefix",code).base.equals("https://[::1]:8443/prefix"));
        ensure(hasCode("Не отправлять: " + code + "\n"));
        rejects(() -> Payload.text("секрет: " + code));
        rejects(() -> Payload.text("unpaired surrogate\uD800"));
        ensure(new String(Payload.text("Тест ☕\n📋").bytes,UTF_8).equals("Тест ☕\n📋"));
        rejects(() -> new Pair(pair.base,code + "="));
        rejects(() -> new Pair(pair.base,"ct1.invalid"));
        rejects(() -> new Pair(pair.base,code.substring(0,46) + "9"));
        rejects(() -> new Payload(TEXT,new byte[]{(byte)0xff}));
        rejects(() -> new Payload(PNG,new byte[55]));
        rejects(() -> new Payload(TEXT,new byte[]{65,0,66}));
        rejects(() -> new Payload(3,new byte[]{1}));
        rejects(() -> new Payload(TEXT,new byte[MAX+1]));
        rejects(() -> new Payload(TEXT,new byte[0]));
        rejects(() -> read(new ByteArrayInputStream(new byte[8]),7));
        ArrayList<Payload> vectors = new ArrayList<>();
        while (input.hasNextLine()) {
            String id = input.nextLine();
            int kind = Integer.parseInt(input.nextLine());
            byte[] data = Base64.getDecoder().decode(input.nextLine());
            byte[] blob = Base64.getDecoder().decode(input.nextLine());
            ensure(blob.length == Integer.parseInt(input.nextLine()));
            Payload payload = pair.decrypt(id,blob);
            ensure(payload.kind == kind && Arrays.equals(payload.bytes,data));
            vectors.add(payload);
            if (kind == PNG) {
                byte[] invalid = data.clone();
                java.nio.ByteBuffer.wrap(invalid).putInt(16, 30000);
                java.util.zip.CRC32 crc = new java.util.zip.CRC32();
                crc.update(invalid,12,17);
                java.nio.ByteBuffer.wrap(invalid).putInt(29,(int)crc.getValue());
                rejects(() -> new Payload(PNG,invalid));
            }
            byte[] encrypted = pair.encrypt(id,payload);
            ensure(!Arrays.equals(encrypted,pair.encrypt(id,payload)));
            ensure(Arrays.equals(data,pair.decrypt(id,encrypted).bytes));
            rejects(() -> pair.decrypt(UUID.randomUUID().toString(),blob));
            rejects(() -> pair.decrypt("../../etc",blob));
            blob[blob.length-1] ^= 1;
            rejects(() -> pair.decrypt(id,blob));
        }
        ensure(vectors.size() >= 2 && vectors.get(0).kind == TEXT && vectors.get(1).kind == PNG);
        System.out.println("OK: wire vectors, AES-GCM authentication, strict IDs, URL and size checks");
        testVault(new File(args[0],"vault"),vectors,code);
        testEnrollment(new File(args[0],"enrollment"),part,vectors.get(0));
        testHttp(pair,vectors.get(0));
        testMessages(code);
        if (System.getenv("BUFERTEST_URL") != null) testRelay(vectors);
    }

    static void testVault(File dir, List<Payload> payloads, String code) throws Exception {
        KeyGenerator kg = KeyGenerator.getInstance("AES");
        kg.init(256);
        SecretKey key = kg.generateKey();
        Vault v = new Vault(dir,key);
        long now = 1760000000000L;
        v.pair("https://example.invalid",code);
        ensure(v.config() != null);
        ensure(!new String(Files.readAllBytes(new File(dir,"pair.bin").toPath()),UTF_8).contains(code));
        // Simulate process death before atomic rename and a stale corrupt clip.
        Files.writeString(new File(dir,"pending.bin").toPath(),"unfinished");
        Files.writeString(new File(dir,"damaged.clip").toPath(),"damaged");
        ensure(new Vault(dir,key).list(now).isEmpty());
        ensure(!new File(dir,"pending.bin").exists() && !new File(dir,"damaged.clip").exists());
        ensure(v.config().base.equals("https://example.invalid"));
        v.add(payloads.get(0),now);
        v.add(payloads.get(1),now);
        Files.writeString(new File(dir,"pending.bin").toPath(),"interrupted");
        v.clear();
        ensure(!new File(dir,"pending.bin").exists());
        ensure(new Vault(dir,key).list(now).isEmpty());
        ensure(new Vault(dir,key).config().base.equals("https://example.invalid"));
        v.disconnect();
        ensure(v.config() == null);
        Item a = v.add(payloads.get(0),now);
        Vault fresh = new Vault(dir,key);
        ensure(Arrays.equals(payloads.get(0).bytes, fresh.get(a,now).bytes));
        rejects(() -> new Vault(dir,kg.generateKey()).get(a,now));
        for (int i=1;i<=53;i++) v.add(payloads.get(i%2),now+i);
        ensure(v.list(now+53).size()==COUNT && v.list(now+53).get(0).createdAt == now+53);
        rejects(() -> v.get(a,now+53));
        ensure(v.list(now+TTL+53).isEmpty());
        byte[] large = new byte[MAX];
        java.util.Arrays.fill(large,(byte)65);
        for (int i=0;i<5;i++) v.add(new Payload(TEXT,large),now+i);
        // 5 MiB plus 29 bytes of encryption overhead doesn't fit five times.
        ensure(v.list(now+5).size()==4);
        Item first = v.list(now+5).get(0);
        v.remove(first);
        rejects(() -> v.get(first,now+5));
        ensure(v.list(now+TTL+10).isEmpty());
        System.out.println("OK: encrypted local vault, pairing, restart, deletion, count, TTL, encrypted quota");
    }

    static void testEnrollment(File dir,String part,Payload sample) throws Exception {
        String base = "https://example.invalid/prefix";
        String invitation = "ct2." + part + "." +
                Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[32]);
        Enrollment first = Enrollment.begin(base,invitation);
        Enrollment second = Enrollment.begin(base,invitation);
        ensure(!first.device.token.equals(second.device.token));
        ensure(first.device.key.equals(second.device.key));
        ensure(first.device.digest.matches("[0-9a-f]{64}"));
        ensure(first.inviteToken.length() == 43 && !first.device.token.equals(first.inviteToken));
        rejects(() -> Enrollment.begin(base,first.deviceCode));
        rejects(() -> Enrollment.begin(base,"ct1." + part));
        rejects(() -> Enrollment.begin(base,invitation + "="));
        rejects(() -> Enrollment.begin(base,invitation.substring(0,90) + "9"));
        rejects(() -> new Pair(base,invitation));
        rejects(() -> Payload.text("Don't sync: " + invitation));
        rejects(() -> new Payload(TEXT,first.deviceCode.getBytes(UTF_8)));
        KeyGenerator kg = KeyGenerator.getInstance("AES");
        kg.init(256);
        SecretKey key = kg.generateKey();
        Vault vault = new Vault(dir,key);
        Files.writeString(new File(dir,"join.bin").toPath(),"interrupted");
        vault.stage(first);
        byte[] staging = Files.readAllBytes(new File(dir,"join.bin").toPath());
        ensure(!new String(staging,UTF_8).contains(first.deviceCode));
        Enrollment restored = new Vault(dir,key).stage(second);
        ensure(restored.device.digest.equals(first.device.digest)); // lost reply / process death
        Fake[] calls = new Fake[1];
        for (int status : new int[]{201,204}) {
            new Relay(restored.device,url -> calls[0] = new Fake(url,status,null)).activate(restored);
            Fake put = calls[0];
            ensure(put.getURL().toString().equals(base + "/v1/device"));
            ensure(put.getRequestProperty("Authorization").equals("Bearer " + first.inviteToken));
            ensure(put.getRequestProperty("Content-Type").equals("application/octet-stream"));
            ensure(put.body.toString(UTF_8).equals(first.device.digest) && put.body.size() == 64);
            ensure(!put.getInstanceFollowRedirects() && !put.getUseCaches());
        }
        rejects(() -> new Relay(second.device,u -> new Fake(u,401,null)).activate(second));
        vault.pair(base,restored.deviceCode);
        ensure(!new File(dir,"join.bin").exists() && vault.config().digest.equals(first.device.digest));
        Item prior = vault.add(sample,1);
        vault.setPaused(true);
        ensure(new Vault(dir,key).paused());
        rejects(() -> vault.add(sample,2));
        rejects(() -> vault.stage(second));
        ensure(Arrays.equals(vault.get(prior,3).bytes,sample.bytes));
        vault.clear();
        ensure(vault.list(4).isEmpty() && vault.paused());
        vault.setPaused(false);
        ensure(!new Vault(dir,key).paused());
        vault.add(sample,5);
        vault.disconnect();
        ensure(vault.config() == null && vault.list(6).size() == 1);
        System.out.println("OK: one-time invites, device identity, encrypted retry, auth scoping, pause/restart/clear/resume");
    }

    static void testMessages(String secret) {
        for (int code : new int[]{302,401,403,404,409,413,429,503,599}) {
            String human = Feedback.error(new Relay.Status(code),"fallback");
            ensure(!human.equals("fallback") && !human.contains(secret));
        }
        for (Exception failure : List.of(new javax.net.ssl.SSLException(secret),new UnknownHostException(secret),
                new SocketTimeoutException(secret),new javax.crypto.AEADBadTagException(secret),new IOException(secret))) {
            ensure(!Feedback.error(failure,"fallback").contains(secret));
        }
        System.out.println("OK: offline, TLS, changed record, authorization and server error messages redact secrets");
    }

    static final class Fake extends HttpURLConnection {
        final ByteArrayOutputStream body = new ByteArrayOutputStream();
        int response;
        byte[] answer;
        Fake(URL url, int status, byte[] result) {
            super(url); response=status; answer=result;
        }
        public void connect() {}
        public boolean usingProxy() {return false;}
        public void disconnect() {}
        public OutputStream getOutputStream() {return body;}
        public int getResponseCode(){return response;}
        public long getContentLengthLong(){return -1;}
        public InputStream getInputStream(){return new ByteArrayInputStream(answer);}
    }

    static void testHttp(Pair p, Payload txt) throws Exception {
        Fake[] calls = new Fake[1];
        Relay r = new Relay(p,url -> calls[0] = new Fake(url,201,null));
        r.send(txt);
        Fake call = calls[0];
        ensure(!call.getInstanceFollowRedirects() && !call.getUseCaches());
        ensure(call.getRequestMethod().equals("PUT"));
        ensure(call.getRequestProperty("Authorization").equals("Bearer " + p.token));
        ensure(call.getURL().toString().startsWith(p.base + "/v1/clips/"));
        String id = call.getURL().getPath().replaceFirst(".*/","");
        ensure(Arrays.equals(p.decrypt(id,call.body.toByteArray()).bytes,txt.bytes));
        for (int status : new int[]{301,302,307,308,401,403,500}) {
            rejects(() -> new Relay(p,u -> new Fake(u,status,new byte[0])).snapshot());
        }
        rejects(() -> new Relay(p,u -> new Fake(u,200,new byte[32769])).snapshot());
        Item gone = new Item(id,System.currentTimeMillis(),txt.bytes.length + OVERHEAD,0);
        int[] reads = {0};
        Relay stale = new Relay(p,u -> {
            reads[0]++;
            return new Fake(u,404,new byte[0]);
        });
        rejects(() -> stale.fetch(gone));
        ensure(reads[0] == 1); // no retry, automatic paste or upload after deletion
        rejects(() -> new Relay(p,u -> new Fake(u,200,new byte[gone.size-1])).fetch(gone));
        rejects(() -> new Relay(p,u -> new Fake(u,200,new byte[gone.size+1])).fetch(gone));
        rejects(() -> new Relay(p,u -> new Fake(u,409,null)).send(txt));
        System.out.println("OK: synthetic transport, no redirects, snapshot cap, only ciphertext on upload");
    }

    static void testRelay(List<Payload> payloads) throws Exception {
        String address = System.getenv("BUFERTEST_URL");
        URI uri = URI.create(address);
        ensure(Set.of("127.0.0.1","localhost","[::1]").contains(uri.getHost()));
        Pair pair = new Pair(address,System.getenv("BUFERTEST_CODE"));
        Relay relay = new Relay(pair);
        String invite = System.getenv("BUFERTEST_INVITE");
        if (invite != null && !invite.isEmpty()) {
            Enrollment join = Enrollment.begin(address,invite);
            Relay device = new Relay(join.device);
            device.activate(join);
            device.activate(join);
            device.snapshot();
            Enrollment reuse = Enrollment.begin(address,invite);
            try {
                new Relay(reuse.device).activate(reuse);
                throw new AssertionError("Invite reused by another device");
            } catch (Relay.Status expected) { ensure(expected.code == 401); }
            ensure(!join.device.token.equals(pair.token));
            ensure(join.device.key.equals(pair.key));
            System.out.println("OK: new device joined over HTTPS, identical retry accepted, invite reuse rejected");
        }
        // Test harness only, snapshots from the ephemeral Python relay. Android uses JsonReader.
        Pattern uuid = Pattern.compile("[a-f0-9-]{36}");
        if ("1".equals(System.getenv("BUFERTEST_BRIDGE"))) {
            Matcher ids = uuid.matcher(new String(relay.snapshot(),UTF_8));
            Set<Integer> matched = new HashSet<>();
            int count = 0;
            while (ids.find()) {
                count++;
                for (Payload expected : payloads) {
                    Item item = new Item(ids.group(),System.currentTimeMillis(),expected.bytes.length + OVERHEAD,0);
                    Payload got;
                    try { got = relay.fetch(item); } catch (IOException wrongLength) { continue; }
                    if (got.kind == expected.kind && Arrays.equals(got.bytes,expected.bytes))
                        matched.add(got.kind);
                }
            }
            ensure(count == 2 && matched.equals(Set.of(TEXT,PNG)));
            for (Payload value : payloads) relay.send(value);
            ensure(uuid.matcher(new String(relay.snapshot(),UTF_8)).results().count() == 4);
            System.out.println("OK: Linux -> Android decrypted text and PNG; uploaded both for Linux");
            return;
        }
        for (Payload value : payloads) {
            String before = new String(relay.snapshot(),UTF_8);
            relay.send(value);
            String after = new String(relay.snapshot(),UTF_8);
            Matcher m = uuid.matcher(after);
            while (m.find() && before.contains(m.group())) { }
            String id = m.group();
            ensure(!before.contains(id));
            Item item = new Item(id,System.currentTimeMillis(),value.bytes.length+OVERHEAD,0);
            Payload got = relay.fetch(item);
            ensure(got.kind == value.kind && Arrays.equals(got.bytes,value.bytes));
            relay.remove(item);
            ensure(!new String(relay.snapshot(),UTF_8).contains(id));
        }
        System.out.println("OK: loopback HTTPS PUT/list/GET/decrypt/DELETE for text and PNG");
    }
}
