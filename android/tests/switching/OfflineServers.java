package cn.family.voicediary;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLConnection;
import java.net.URLStreamHandler;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;

/** Intercept HTTP in-process. No listener, DNS lookup, device or real service. */
final class OfflineServers extends URLStreamHandler {
    static final String OLD = "http://192.168.88.77:18776";
    static final String NEW = "http://100.80.81.82:18776";
    static final String OLD_TOKEN = "mock-legacy-only-000000000000000000000000000";
    static final String NEW_TOKEN = "mock-target-only-111111111111111111111111111";
    static final String PIN = "01234567";
    final File ledger;
    int opens, pairs, checks, uploads, duplicates, failure;
    boolean unreachable, dropResponse, invalidToken, rejectStatus;
    String overrideAck, overrideStatus;
    Runnable whenPaired;
    final Map<Long, String> expectedModes = new HashMap<>();

    OfflineServers(File ledger) {
        this.ledger = ledger;
        URL.setURLStreamHandlerFactory(scheme ->
                "http".equals(scheme) || "https".equals(scheme) ? this : null);
    }

    static void check(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }

    File receipt(String host, long start) {
        return new File(ledger, (host.equals(OLD) ? "old-" : "new-") + start + ".wav");
    }

    @Override protected URLConnection openConnection(URL url, Proxy proxy) {
        return openConnection(url);
    }

    @Override protected URLConnection openConnection(URL url) {
        String host = url.getProtocol() + "://" + url.getAuthority();
        check(host.equals(OLD) || host.equals(NEW), "Unexpected server");
        opens++;
        return new MockConnection(url, host);
    }

    private final class MockConnection extends HttpURLConnection {
        final String host;
        final ByteArrayOutputStream sent = new ByteArrayOutputStream();
        byte[] response;
        MockConnection(URL url, String host) {
            super(url);
            this.host = host;
        }

        @Override public boolean usingProxy() { return false; }
        @Override public void disconnect() {}
        @Override public void connect() throws IOException {
            if (unreachable) throw new ConnectException("offline");
        }
        @Override public OutputStream getOutputStream() throws IOException {
            connect();
            return sent;
        }

        private int reply(int code, String body) {
            response = body.getBytes(StandardCharsets.UTF_8);
            return responseCode = code;
        }

        @Override public int getResponseCode() throws IOException {
            connect();
            if (response != null) return responseCode;
            String path = url.getPath();
            String authorization = getRequestProperty("Authorization");
            boolean pairing = path.equals("/api/device/pair");
            if (pairing || path.equals("/api/health")) {
                check(authorization == null, "Credential sent to an unauthenticated route");
            } else {
                String expected = "Bearer " + (host.equals(OLD) ? OLD_TOKEN : NEW_TOKEN);
                check(expected.equals(authorization), "Credential sent to the wrong server");
            }
            if (path.equals("/api/health")) return reply(200, "{\"status\":\"ok\"}");
            check("POST".equals(getRequestMethod()), "Expected POST");
            check("1".equals(getRequestProperty("X-Diary")), "Missing diary header");
            long length = fixedContentLengthLong < 0 ? fixedContentLength : fixedContentLengthLong;
            if (length >= 0) check(length == sent.size(), "Incorrect Content-Length");
            String body = new String(sent.toByteArray(), StandardCharsets.UTF_8);
            check(!body.contains(OLD_TOKEN) && !body.contains(NEW_TOKEN), "Credential in request body");
            if (pairing) {
                pairs++;
                check(host.equals(NEW), "Saved address unexpectedly re-paired");
                try {
                    JSONObject pair = new JSONObject(body);
                    check(pair.getString("name").contains("测试机"), "Device label not UTF-8");
                    if (!PIN.equals(pair.getString("code"))) return reply(401, "{}");
                } catch (Exception ex) {
                    throw new AssertionError("Invalid pairing request", ex);
                }
                if (whenPaired != null) whenPaired.run();
                String value = invalidToken ? "short" : NEW_TOKEN;
                return reply(200, "{\"token\":\"" + value + "\"}");
            }
            if (path.equals("/api/device/status")) {
                checks++;
                if (overrideStatus != null) return reply(200, overrideStatus);
                return rejectStatus ? reply(401, "{}") : reply(200, "{\"ok\":true}");
            }
            check(path.equals("/api/device/audio"), "Unexpected route");
            uploads++;
            if (failure != 0) {
                int status = failure;
                failure = 0;
                return reply(status, "{\"detail\":\"private-error-detail\"}");
            }
            if (overrideAck != null) return reply(200, overrideAck);
            // Mirror duplicate acknowledgement only for identical payloads, not
            // just an identical timestamp. Persist received samples across JVMs.
            String binary = new String(sent.toByteArray(), StandardCharsets.ISO_8859_1);
            String boundary = getRequestProperty("Content-Type").split("boundary=")[1];
            String time = field(binary, "started_ms");
            String actual = field(binary, "source") + "-" + field(binary, "kind");
            check(actual.equals(expectedModes.getOrDefault(Long.parseLong(time), "MIC-manual")),
                    "Capture mode or microphone source changed on upload");
            int first = binary.indexOf("RIFF");
            int end = binary.lastIndexOf("\r\n--" + boundary + "--");
            check(first >= 0 && end > first, "Bad WAV form part");
            byte[] payload = Arrays.copyOfRange(sent.toByteArray(), first, end);
            File pathOnDisk = receipt(host, Long.parseLong(time));
            boolean duplicate = pathOnDisk.exists();
            if (duplicate) {
                check(Arrays.equals(payload, Files.readAllBytes(pathOnDisk.toPath())), "Changed retry payload");
                duplicates++;
            } else {
                Files.write(pathOnDisk.toPath(), payload);
            }
            if (dropResponse) throw new SocketTimeoutException("Accepted; ACK lost");
            String id = String.format(java.util.Locale.ROOT, "%024x", Long.parseLong(time));
            return reply(200, "{\n  \"id\":\"" + id + "\",\n  \"accepted\":true,\n  \"duplicate\":" + duplicate + "\n}");
        }

        private String field(String body, String key) {
            String prefix = "name=\"" + key + "\"\r\n\r\n";
            int at = body.indexOf(prefix);
            check(at >= 0, "Missing multipart field " + key);
            int start = at + prefix.length();
            return body.substring(start, body.indexOf("\r\n", start));
        }

        @Override public long getContentLengthLong() { return response.length; }

        @Override public InputStream getInputStream() throws IOException {
            getResponseCode();
            return new ByteArrayInputStream(response);
        }
        @Override public InputStream getErrorStream() {
            return response == null ? null : new ByteArrayInputStream(response);
        }
    }
}
