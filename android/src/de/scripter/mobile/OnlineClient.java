package de.scripter.mobile;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.text.Normalizer;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONArray;
import org.json.JSONObject;

final class OnlineClient {
    private static final String DEFAULT_ORIGIN = "https://scripter.pwserver.ipv64.de";
    private static final String ALIAS = "scripter-online-session";
    private static final String UUID = "[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}";
    private static final String TOKEN = "[A-Za-z0-9_-]{43}";
    private static final Pattern PATH = Pattern.compile("/v1/(?:server|projects(?:/[a-z0-9./-]+)?|invites/(?:accept|inspect)|auth/(?:register|verify(?:/request)?|login|me|logout(?:/all)?|reset(?:/request)?|password|account-deletion))(?:\\?[a-zA-Z0-9_=&.-]+)?");
    private static final Pattern NAME = Pattern.compile("filename=\"([a-zA-Z0-9.-]+)\"");
    private static final long FILE_LIMIT = 80L * 1024 * 1024;
    private static final long JSON_LIMIT = 12L * 1024 * 1024;

    private final Context context;
    private final File preferences;
    private final File vault;
    private final ScheduledExecutorService deadlines = Executors.newSingleThreadScheduledExecutor();
    private JSONObject session;
    private boolean loaded;

    OnlineClient(Context context) {
        this.context = context;
        preferences = new File(context.getFilesDir(), "online-settings.json");
        vault = new File(context.getFilesDir(), "online-session.json");
    }

    private static String validatedOrigin(String value) throws Exception {
        URI uri;
        try { uri = URI.create(value); }
        catch (IllegalArgumentException error) { throw new IOException("invalid_origin"); }
        if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getRawUserInfo() != null ||
            !(uri.getRawPath().isEmpty() || "/".equals(uri.getRawPath())) ||
            uri.getRawQuery() != null || uri.getRawFragment() != null || uri.getPort() > 65535) throw new IOException("invalid_origin");
        return new URI("https", null, uri.getHost().toLowerCase(Locale.ROOT),
            uri.getPort() == 443 ? -1 : uri.getPort(), null, null, null).toASCIIString();
    }

    private String origin() throws Exception {
        return preferences.isFile() ? validatedOrigin(new JSONObject(ProjectFiles.read(preferences)).getString("origin")) : DEFAULT_ORIGIN;
    }

    private SecretKey key(boolean create) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) return (SecretKey) store.getKey(ALIAS, null);
        if (!create) throw new IOException("online_unavailable");
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private void saveSession(JSONObject value) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key(true));
        byte[] ciphertext = cipher.doFinal(value.toString().getBytes(StandardCharsets.UTF_8));
        ProjectFiles.write(vault, new JSONObject().put("iv", Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
            .put("data", Base64.encodeToString(ciphertext, Base64.NO_WRAP)).toString());
        session = value;
        loaded = true;
    }

    private JSONObject current() throws Exception {
        if (!loaded) {
            try {
                JSONObject encrypted = new JSONObject(ProjectFiles.read(vault));
                Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(Cipher.DECRYPT_MODE, key(false), new GCMParameterSpec(128,
                    Base64.decode(encrypted.getString("iv"), Base64.NO_WRAP)));
                JSONObject value = new JSONObject(new String(cipher.doFinal(
                    Base64.decode(encrypted.getString("data"), Base64.NO_WRAP)), StandardCharsets.UTF_8));
                if (origin().equals(value.getString("origin")) && value.getString("token").matches(TOKEN) &&
                    value.getString("id").matches(UUID) && value.getLong("expires") > System.currentTimeMillis() / 1000) {
                    session = value;
                    loaded = true;
                } else clear();
            } catch (FileNotFoundException ignored) {
                loaded = !vault.exists();
            } catch (Exception ignored) {
                // Retry a temporarily unavailable keystore on the next access.
            }
        }
        if (session != null && session.getLong("expires") <= System.currentTimeMillis() / 1000) clear();
        return session;
    }

    void close() {
        deadlines.shutdown();
    }

    private void clear() throws Exception {
        session = null;
        loaded = true;
        new android.util.AtomicFile(vault).delete();
        if (vault.exists()) throw new IOException("online_unavailable");
    }

    private JSONObject account(JSONObject value) throws Exception {
        return new JSONObject().put("id", value.getString("id")).put("name", value.getString("name"));
    }

    private HttpsURLConnection connect(String route, String method, JSONObject args) throws Exception {
        if (!PATH.matcher(route).matches() || Arrays.stream(route.split("\\?", 2)[0].split("/"))
            .anyMatch(part -> part.equals(".") || part.equals(".."))) throw new IOException("invalid_request");
        HttpsURLConnection connection = (HttpsURLConnection) URI.create(origin() + route).toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(12000);
        connection.setReadTimeout(20000);
        connection.setRequestMethod(method);
        connection.setRequestProperty("Accept", "application/json");
        JSONObject auth = current();
        if (auth != null) connection.setRequestProperty("Authorization", "Bearer " + auth.getString("token"));
        if (args.has("generation")) {
            String generation = args.getString("generation");
            if (!generation.matches(UUID)) throw new IOException("invalid_request");
            connection.setRequestProperty("X-Scripter-Generation", generation);
        }
        return connection;
    }

    private int responseCode(HttpsURLConnection connection, String route) throws Exception {
        int status = connection.getResponseCode();
        if (status >= 300 && status < 400) throw new IOException("online_unavailable");
        if (status == 401 && !route.equals("/v1/auth/login")) clear();
        return status;
    }

    private JSONObject result(HttpsURLConnection connection, String route) throws Exception {
        int status = responseCode(connection, route);
        Object payload = JSONObject.NULL;
        try (InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream()) {
            if (input != null) {
                String text = ProjectFiles.readText(input, JSON_LIMIT).trim();
                if (text.startsWith("{")) payload = new JSONObject(text);
                else if (text.startsWith("[")) payload = new org.json.JSONArray(text);
            }
        }
        return new JSONObject().put("status", status).put("data", payload);
    }

    private JSONObject json(String route, String method, JSONObject args) throws Exception {
        HttpsURLConnection connection = connect(route, method, args);
        ScheduledFuture<?> deadline = deadlines.schedule(connection::disconnect, 30, TimeUnit.SECONDS);
        try {
            if (args.has("body")) {
                byte[] bytes = args.getJSONObject("body").toString().getBytes(StandardCharsets.UTF_8);
                if (bytes.length > 6 * 1024 * 1024) throw new IOException("file_limit");
                connection.setDoOutput(true);
                connection.setFixedLengthStreamingMode(bytes.length);
                connection.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
            }
            return result(connection, route);
        } finally {
            deadline.cancel(false);
            connection.disconnect();
        }
    }

    private static JSONObject latestRelease() throws Exception {
        URI endpoint = URI.create("https://api.github.com/repos/MartialsArt82/Scripter/releases/latest");
        HttpsURLConnection connection = (HttpsURLConnection) endpoint.toURL().openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(5000);
        connection.setRequestProperty("Accept", "application/vnd.github+json");
        connection.setRequestProperty("User-Agent", "Scripter-Update");
        try {
            if (connection.getResponseCode() != 200) throw new IOException("update_unavailable");
            try (InputStream input = connection.getInputStream(); ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = input.read(buffer)) != -1) {
                    if (bytes.size() + count > 1024 * 1024) throw new IOException("update_unavailable");
                    bytes.write(buffer, 0, count);
                }
                JSONObject release = new JSONObject(new String(bytes.toByteArray(), StandardCharsets.UTF_8));
                JSONArray names = new JSONArray();
                JSONArray assets = release.getJSONArray("assets");
                for (int i = 0; i < assets.length(); i++) {
                    names.put(new JSONObject().put("name", assets.getJSONObject(i).getString("name")));
                }
                return new JSONObject().put("tag_name", release.getString("tag_name")).put("assets", names);
            }
        } finally {
            connection.disconnect();
        }
    }

    Object action(String operation, JSONObject args) throws Exception {
        switch (operation) {
            case "latestRelease": return latestRelease();
            case "status":
                JSONObject session = current();
                return new JSONObject().put("origin", origin()).put("durable", true)
                    .put("account", session == null ? JSONObject.NULL : account(session));
            case "configure":
                String next = validatedOrigin(args.getString("origin"));
                if (!origin().equals(next)) {
                    if (current() != null) throw new IOException("sign_out_first");
                    clear();
                    ProjectFiles.write(preferences, new JSONObject().put("origin", next).toString());
                }
                return next;
            case "login":
                if (current() != null) throw new IOException("sign_out_first");
                JSONObject login = json("/v1/auth/login", "POST", new JSONObject().put("body", new JSONObject()
                    .put("email", args.getString("email")).put("password", args.getString("password"))));
                if (login.getInt("status") == 200) {
                    JSONObject value = login.getJSONObject("data");
                    if (!value.getString("token").matches(TOKEN) || !value.getString("id").matches(UUID))
                        throw new IOException("invalid_response");
                    value.put("origin", origin());
                    saveSession(value);
                    login.put("data", account(value));
                }
                return login;
            case "logout":
                try {
                    if (current() != null) {
                        JSONObject logout = json("/v1/auth/logout" + (args.optBoolean("all") ? "/all" : ""), "POST", new JSONObject());
                        if (logout.getInt("status") >= 400 && logout.getInt("status") != 401) throw new IOException("online_unavailable");
                    }
                } finally { clear(); }
                return true;
            case "forget":
                clear();
                return true;
            case "password":
            case "deleteAccount":
                String accountRoute = "password".equals(operation) ? "/v1/auth/password" : "/v1/auth/account-deletion";
                JSONObject password = json(accountRoute, "POST", new JSONObject().put("body", args));
                if (password.getInt("status") == 200) clear();
                return password;
            case "request":
                String route = args.getString("route");
                String method = args.optString("method", "GET");
                // HttpURLConnection on Android supports PATCH in its platform implementation.
                if (!Arrays.asList("GET", "POST", "PUT", "PATCH", "DELETE").contains(method) ||
                    route.matches("/v1/auth/(?:login|logout(?:/all)?|password)(?:\\?.*)?") ||
                    (!"GET".equals(method) && route.matches("/v1/auth/account-deletion(?:\\?.*)?")))
                    throw new IOException("invalid_request");
                return json(route, method, args);
            default: throw new IOException("invalid_request");
        }
    }

    JSONObject upload(JSONObject args, InputStream input, String label) throws Exception {
        boolean scrpt = !args.has("project");
        String operation = args.optString("operation");
        String project = args.optString("project");
        String material = args.optString("material");
        if (scrpt ? !operation.matches(UUID) : !project.matches(UUID) || !material.matches(UUID)) throw new IOException("invalid_request");
        String route = scrpt ? "/v1/projects/import" : "/v1/projects/" + project + "/materials/" + material;
        if (!scrpt && args.has("revision")) {
            long revision = args.getLong("revision");
            if (revision < 1) throw new IOException("invalid_request");
            route += "?base_revision=" + revision;
        }
        HttpsURLConnection connection = connect(route, scrpt ? "POST" : "PUT", args);
        ScheduledFuture<?> deadline = deadlines.schedule(connection::disconnect, 120, TimeUnit.SECONDS);
        try {
            connection.setDoOutput(true);
            connection.setChunkedStreamingMode(65536);
            connection.setRequestProperty("Content-Type", "application/octet-stream");
            if (scrpt) connection.setRequestProperty("Idempotency-Key", operation);
            else {
                String filename = Normalizer.normalize(label, Normalizer.Form.NFKD).replaceAll("[^ -~]|[/\\\\]", "_");
                connection.setRequestProperty("X-Material-Name", filename.substring(Math.max(0, filename.length() - 200)));
            }
            try (OutputStream out = connection.getOutputStream()) {
                ProjectFiles.copy(input, out, scrpt ? FILE_LIMIT : 12L * 1024 * 1024);
            }
            return result(connection, route);
        } finally {
            deadline.cancel(false);
            connection.disconnect();
        }
    }

    static final class Download {
        final File file;
        final String name;
        final JSONObject response;
        Download(File file, String name, JSONObject response) { this.file = file; this.name = name; this.response = response; }
    }

    Download download(JSONObject args) throws Exception {
        String project = args.getString("project");
        String material = args.optString("material");
        if (!project.matches(UUID) || !material.isEmpty() && !material.matches(UUID)) throw new IOException("invalid_request");
        String route = "/v1/projects/" + project + (material.isEmpty() ? "/export.scrpt" : "/materials/" + material);
        HttpsURLConnection connection = connect(route, "GET", new JSONObject());
        ScheduledFuture<?> deadline = deadlines.schedule(connection::disconnect, 120, TimeUnit.SECONDS);
        try {
            if (responseCode(connection, route) != 200) return new Download(null, null, result(connection, route));
            File staged = File.createTempFile("online-", ".part", context.getCacheDir());
            try {
                try (InputStream from = connection.getInputStream(); OutputStream to = new FileOutputStream(staged)) {
                    ProjectFiles.copy(from, to, FILE_LIMIT);
                }
                String header = connection.getHeaderField("Content-Disposition");
                Matcher parsed = NAME.matcher(header == null ? "" : header);
                return new Download(staged, parsed.find() ? parsed.group(1) : material.isEmpty() ? project + ".scrpt" : material, null);
            } catch (Exception error) { staged.delete(); throw error; }
        } finally {
            deadline.cancel(false);
            connection.disconnect();
        }
    }
}
