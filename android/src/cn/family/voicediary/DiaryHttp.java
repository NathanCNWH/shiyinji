package cn.family.voicediary;

import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpRetryException;
import java.net.HttpURLConnection;
import java.net.NoRouteToHostException;
import java.net.Proxy;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** A single request to an already validated diary address. Queue ownership stays in Transport. */
final class DiaryHttp {
    private static final int MAX_REPLY = 16 * 1024;
    private static final long MAX_AUDIO = 40L * 1024 * 1024;

    private DiaryHttp() {}

    /** Only fixed, user-facing messages escape this layer, never a response body or credential. */
    static final class Failure extends IOException {
        private static final long serialVersionUID = 1L;
        final int status;
        final boolean localFile;

        Failure(int status, String message) {
            this(status, message, false);
        }

        private Failure(int status, String message, boolean localFile) {
            super(message);
            this.status = status;
            this.localFile = localFile;
        }
    }

    private static Failure localFile(String reason) {
        return new Failure(0, reason, true);
    }

    private enum Phase {
        CONNECT("连接超时，请检查服务器地址和网络", "无法连接日记服务，请检查网络和服务器地址"),
        SEND("发送超时，服务端尚未确认接收", "发送中断，服务端尚未确认接收"),
        REPLY("等待回执超时，无法确认是否收到", "回执读取中断，无法确认是否收到");

        final String timeout;
        final String error;
        Phase(String timeout, String error) {
            this.timeout = timeout;
            this.error = error;
        }
    }

    static JSONObject request(String base, String path, String key, JSONObject body, File file)
            throws Exception {
        boolean audio = "audio".equals(path);
        boolean pairing = "pair".equals(path);
        if ((!audio && !pairing && !"status".equals(path))
                || (audio ? file == null : body == null || file != null)) {
            throw new Failure(0, "请求参数不完整，请重新操作");
        }
        if (!pairing && (key == null || !key.matches("[A-Za-z0-9_-]{30,128}"))) {
            throw new Failure(0, "手机配对信息无效，请重新配对");
        }

        HttpURLConnection connection = null;
        Phase phase = Phase.CONNECT;
        int status = 0;
        try {
            Payload payload = new Payload(body, file);
            URL url = new URL(base + "/api/device/" + path);
            connection = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(10000);
            connection.setReadTimeout(60000);
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setRequestProperty("X-Diary", "1");
            connection.setRequestProperty("Accept-Encoding", "identity");
            if (!pairing) connection.setRequestProperty("Authorization", "Bearer " + key);
            connection.setRequestProperty("Content-Type", payload.type);
            connection.setFixedLengthStreamingMode(payload.length());
            connection.connect();

            phase = Phase.SEND;
            try (OutputStream output = new BufferedOutputStream(connection.getOutputStream())) {
                payload.send(output, file);
            }
            phase = Phase.REPLY;
            int code = connection.getResponseCode();
            if (code < 100) throw new Failure(0, "未收到有效的 HTTP 回执");
            status = code;
            if (code != HttpURLConnection.HTTP_OK) throw httpError(code, pairing);
            return readReply(connection, path, code);
        } catch (Failure failure) {
            throw failure;
        } catch (HttpRetryException e) {
            // Streaming mode cannot replay POST bodies. Do not follow an auth challenge or redirect.
            throw httpError(e.responseCode(), pairing);
        } catch (SocketTimeoutException e) {
            throw new Failure(status, phase.timeout);
        } catch (ConnectException e) {
            throw new Failure(status, "服务器拒绝连接，请检查日记服务是否运行、端口是否正确");
        } catch (NoRouteToHostException | UnknownHostException e) {
            throw new Failure(status, "服务器地址不可达，请检查家庭网络或 Tailscale");
        } catch (SecurityException e) {
            throw new Failure(status, "手机未允许访问日记服务，请检查网络权限");
        } catch (IOException | IllegalArgumentException e) {
            throw new Failure(status, phase.error);
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private static Failure httpError(int status, boolean pairing) {
        String reason;
        if (status == 401) reason = pairing ? "配对码不正确或已失效，请重新生成"
                : "设备授权已失效或被撤销，请重新配对";
        else if (status == 403) reason = "服务器拒绝本次操作，请核对访问权限";
        else if (status == 404) reason = "未找到日记接口，请核对服务器地址和版本";
        else if (status == 413) reason = "服务器拒收过大的录音片段";
        else if (status == 429) reason = "请求过于频繁，请稍后重试";
        else if (status >= 500) reason = "日记服务异常，请检查服务器";
        else if (status >= 400) reason = "服务器不接受请求，请核对参数和版本";
        else if (status >= 300) reason = "服务器要求跳转，已停止发送，请核对地址";
        else reason = "日记服务返回了意外的状态";
        return new Failure(status, reason + "（HTTP " + status + "）");
    }

    private static JSONObject readReply(HttpURLConnection connection, String path, int status)
            throws IOException {
        long declared = connection.getContentLengthLong();
        if (declared > MAX_REPLY) throw new Failure(status, "服务回执过大，请核对服务器地址");
        // Read the complete response, including line breaks, with an upper bound on memory.
        byte[] bytes = new byte[MAX_REPLY + 1];
        int count = 0;
        try (InputStream input = connection.getInputStream()) {
            int n;
            while ((n = input.read(bytes, count, bytes.length - count)) != -1) {
                count += n;
                if (count > MAX_REPLY) throw new Failure(status, "服务回执过大，请核对服务器地址");
            }
        }
        if (declared >= 0 && count != declared)
            throw new Failure(status, "回执不完整，无法确认是否收到");
        if (count == 0) throw new Failure(status, "服务返回空回执，无法确认是否收到");
        JSONObject reply;
        try {
            String json = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes, 0, count)).toString();
            JSONTokener reader = new JSONTokener(json);
            Object value = reader.nextValue();
            if (!(value instanceof JSONObject) || reader.nextClean() != 0) throw new JSONException("JSON");
            reply = (JSONObject) value;
        } catch (CharacterCodingException | JSONException e) {
            throw new Failure(status, "回执不是有效的 JSON 对象，请核对日记服务地址");
        }
        if ("audio".equals(path)) {
            Object id = reply.opt("id");
            if (!Boolean.TRUE.equals(reply.opt("accepted")) || !(id instanceof String)
                    || !((String) id).matches("[0-9a-fA-F]{24}"))
                throw new Failure(status, "录音回执无效，未确认接收");
        } else if ("pair".equals(path)) {
            Object token = reply.opt("token");
            if (!(token instanceof String) || !((String) token).matches("[A-Za-z0-9_-]{30,128}"))
                throw new Failure(status, "配对回执无效，未取得有效的设备凭据");
        } else if (!Boolean.TRUE.equals(reply.opt("ok"))) {
            throw new Failure(status, "状态上报回执无效");
        }
        return reply;
    }

    /** Only the MIME envelope is assembled in memory, never the whole WAV. */
    private static final class Payload {
        final String type;
        final byte[] prefix;
        final byte[] suffix;
        final long fileLength;

        Payload(JSONObject body, File file) throws Failure {
            if (file == null) {
                type = "application/json; charset=utf-8";
                prefix = body.toString().getBytes(StandardCharsets.UTF_8);
                suffix = new byte[0];
                fileLength = 0;
                return;
            }
            if (!file.isFile() || !file.canRead()) throw localFile("手机待传文件不存在或不可读");
            fileLength = file.length();
            if (fileLength == 0) throw localFile("手机待传文件为空");
            if (fileLength > MAX_AUDIO) throw localFile("手机待传文件超过 40 MB，无法整段上传");
            String[] tags = file.getName().split("-", 4);
            if (tags.length != 4 || !tags[0].matches("[0-9]+")
                    || !tags[1].matches("[A-Z_]+") || !tags[2].matches("[a-z]+"))
                throw localFile("手机待传文件缺少有效的录音信息");
            String boundary = "diary" + UUID.randomUUID();
            type = "multipart/form-data; boundary=" + boundary;
            StringBuilder form = new StringBuilder();
            String[] names = {"started_ms", "source", "kind"};
            for (int i = 0; i < names.length; i++) {
                form.append("--").append(boundary)
                    .append("\r\nContent-Disposition: form-data; name=\"").append(names[i])
                    .append("\"\r\n\r\n").append(tags[i]).append("\r\n");
            }
            form.append("--").append(boundary)
                .append("\r\nContent-Disposition: form-data; name=\"file\"; filename=\"capture.wav\"")
                .append("\r\nContent-Type: audio/wav\r\n\r\n");
            prefix = form.toString().getBytes(StandardCharsets.US_ASCII);
            suffix = ("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.US_ASCII);
        }

        long length() {
            return prefix.length + fileLength + suffix.length;
        }

        void send(OutputStream output, File file) throws IOException {
            output.write(prefix);
            if (file != null) {
                try (InputStream input = new FileInputStream(file)) {
                    byte[] block = new byte[65536];
                    long total = 0;
                    while (true) {
                        int n;
                        try {
                            n = input.read(block);
                        } catch (IOException e) {
                            throw localFile("读取手机待传录音失败，请检查存储空间");
                        }
                        if (n < 0) break;
                        total += n;
                        if (total > fileLength) throw localFile("发送期间手机待传文件发生变化");
                        output.write(block, 0, n);
                    }
                    if (total != fileLength) throw localFile("手机待传文件不完整");
                } catch (java.io.FileNotFoundException | SecurityException e) {
                    throw localFile("无法打开手机待传录音，请检查文件权限");
                }
            }
            output.write(suffix);
        }
    }
}
