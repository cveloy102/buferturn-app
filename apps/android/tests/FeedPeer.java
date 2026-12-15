package io.buferturn.app;

import static io.buferturn.app.Wire.*;

import java.awt.Color;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.imageio.ImageIO;

/** Disposable QA group only. Reads one-use or device credential on stdin, never argv. */
public final class FeedPeer {
    private static final String PREFIX = "BTQA-";
    private static final String FIRST = "BTQA-Omsk-start-151226";
    private static final String NEWEST = "BTQA-Omsk-latest-151226";
    private static final String PULSE = "BTQA-Omsk-poll-151226";
    private static final Pattern ENTRY = Pattern.compile("\\{\\s*\"id\"\\s*:\\s*\"([a-f0-9-]{36})\"\\s*,\\s*\"createdAt\"\\s*:\\s*(\\d+)\\s*,\\s*\"size\"\\s*:\\s*(\\d+)\\s*}");
    private static final int C1 = 0xff134d7d, C2 = 0xfff9b738;

    public static void main(String[] args) throws Exception {
        if (args.length < 2) throw new IllegalArgumentException("Expected command and isolated HTTPS origin");
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.US_ASCII));
        String secret = input.readLine();
        if (secret == null || secret.length() != 91) throw new IllegalArgumentException("Expected temporary credential on stdin");
        String base = Pair.normalizeAddress(args[1]);
        if ("prepare".equals(args[0])) {
            Enrollment enrollment = Enrollment.begin(base, secret);
            // Caller must capture this output into a protected local pipe; never a terminal or log.
            System.out.print(enrollment.deviceCode);
            return;
        }
        if ("activate".equals(args[0])) {
            String device = input.readLine();
            Enrollment enrollment = Enrollment.begin(base, secret).resume(device);
            Relay relay = new Relay(enrollment.device);
            relay.activate(enrollment);
            if (!list(relay).isEmpty()) throw new IllegalStateException("Expected a fresh isolated QA group");
            System.out.println("Synthetic test peer activated");
            return;
        }
        Relay relay = new Relay(new Pair(base, secret));
        switch (args[0]) {
            case "seed":
                if (!list(relay).isEmpty()) throw new IllegalStateException("Not a fresh QA group");
                relay.send(Payload.text(FIRST));
                Thread.sleep(25L);
                relay.send(png());
                Thread.sleep(25L);
                relay.send(Payload.text(NEWEST));
                assertExpected(relay, new String[]{NEWEST, "PNG", FIRST});
                System.out.println("Seed: exact newest text, PNG, initial text");
                break;
            case "pulse":
                if (list(relay).isEmpty()) throw new IllegalStateException("Unseeded QA group");
                relay.send(Payload.text(PULSE));
                System.out.println("Synthetic foreground poll record sent");
                break;
            case "verify":
                assertExpected(relay, java.util.Arrays.copyOfRange(args, 2, args.length));
                System.out.println("Verified exact per-record payloads and newest-first timestamps");
                break;
            default:
                throw new IllegalArgumentException("Unknown test command");
        }
    }

    private static List<Item> list(Relay relay) throws Exception {
        String data = new String(relay.snapshot(), StandardCharsets.UTF_8);
        if (!data.matches("(?s)\\{\\s*\"items\"\\s*:\\s*\\[.*]\\s*}"))
            throw new IllegalArgumentException("Unexpected QA relay response");
        Matcher matcher = ENTRY.matcher(data);
        List<Item> result = new ArrayList<>();
        int count = 0;
        while (matcher.find()) {
            result.add(new Item(matcher.group(1),Long.parseLong(matcher.group(2)),Integer.parseInt(matcher.group(3)),0));
            if (++count > COUNT) throw new IllegalStateException("Unexpected list length");
        }
        if (count == 0 && !data.matches("\\{\\s*\"items\"\\s*:\\s*\\[\\s*]\\s*}")) throw new IllegalStateException("Unparsed QA list");
        result.sort(Comparator.comparingLong((Item i) -> i.createdAt).reversed().thenComparing(i -> i.id));
        return result;
    }

    private static void assertExpected(Relay relay, String[] expected) throws Exception {
        List<Item> list = list(relay);
        if (list.size() != expected.length) throw new IllegalStateException("Unexpected synthetic count " + list.size());
        for (int i = 0; i < expected.length; i++) {
            Payload payload = relay.fetch(list.get(i));
            if ("PNG".equals(expected[i]) || "PHONE_PNG".equals(expected[i])) {
                final boolean phone = "PHONE_PNG".equals(expected[i]);
                final int width = phone ? 72 : 96, height = phone ? 48 : 64, tick = phone ? 12 : 16;
                BufferedImage decoded = ImageIO.read(new java.io.ByteArrayInputStream(payload.bytes));
                if (payload.kind != PNG || decoded == null || decoded.getWidth() != width || decoded.getHeight() != height)
                    throw new IllegalStateException("Unexpected PNG dimensions");
                for (int y = 0; y < height; y++)
                    for (int x = 0; x < width; x++)
                        if (decoded.getRGB(x,y) != (((x/tick+y/tick)%2 == 0) ? C1 : C2))
                            throw new IllegalStateException("Unexpected PNG pixel");
            } else {
                if (!expected[i].startsWith(PREFIX) || payload.kind != TEXT ||
                        !expected[i].equals(new String(payload.bytes, StandardCharsets.UTF_8)))
                    throw new IllegalStateException("Synthetic text difference " + i);
            }
        }
    }

    static Payload png() throws Exception {
        BufferedImage bitmap = new BufferedImage(96,64,BufferedImage.TYPE_INT_ARGB);
        for (int y = 0; y < 64; y++)
            for (int x = 0; x < 96; x++)
                bitmap.setRGB(x,y,((x/16+y/16)%2 == 0) ? C1 : C2);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        if (!ImageIO.write(bitmap,"PNG",out)) throw new IllegalStateException("PNG encoder missing");
        return new Payload(PNG,out.toByteArray());
    }
}
